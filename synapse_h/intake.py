"""Transfer Intake: schema-constrained extraction with evidence spans.

The extractor *proposes* fields; deterministic validators check range and
presence; a clinician confirms before anything reaches the ranking engine.
Where the note does not give one clear value (a range, two different values,
somebody else's age, a negated finding), the field stays empty with the reason.
The default extractor is rule-based so the demo runs offline. The optional
LLM extractor (``llm_intake.LLMExtractor``) returns the same schema and is
checked against the note and this extractor before anything is shown.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from .capabilities import PATHWAYS, PEDIATRIC_AGE_LIMIT
from .models import CaseRecord, ExtractedField
from .note_context import CURRENT, HISTORY, NEGATED, UNCLEAR, find_keyword, keyword_context, snippet

REQUIRED_FIELDS = ("age", "sex", "pathway", "ktas", "onset_min", "sbp", "hr", "spo2")
OPTIONAL_FIELDS = ("dbp", "rr", "gcs")

FIELD_LABELS = {
    "age": "나이",
    "sex": "성별",
    "pathway": "임상 경로(필요 역량)",
    "ktas": "Pre-KTAS",
    "onset_min": "발병/최종정상 후 경과(분)",
    "sbp": "수축기 혈압 (mmHg)",
    "dbp": "이완기 혈압 (mmHg)",
    "hr": "맥박 (/min)",
    "spo2": "산소포화도 (%)",
    "rr": "호흡수 (/min)",
    "gcs": "GCS",
}

# Plausibility ranges. Values outside are treated as unit/transcription errors.
RANGES: dict[str, tuple[float, float]] = {
    "age": (0, 110),
    "ktas": (1, 5),
    "onset_min": (0, 24 * 60),
    "sbp": (50, 260),
    "dbp": (20, 160),
    "hr": (25, 220),
    "spo2": (50, 100),
    "rr": (4, 60),
    "gcs": (3, 15),
}

INTUBATED = "기관삽관 상태"
RED_FLAGS = {  # keyword (a trailing * allows any English ending) -> label shown to the clinician
    "intubated": INTUBATED,
    "삽관": INTUBATED,
    "anticoagul*": "항응고제 복용",
    "warfarin": "항응고제 복용",
    "항응고": "항응고제 복용",
    "와파린": "항응고제 복용",
    "inhalation injury": "흡입 손상",
    "흡입 손상": "흡입 손상",
    "흡입손상": "흡입 손상",
    "pregnan*": "임신",
    "임신": "임신",
    "seizure": "경련",
    "경련": "경련",
}
RED_FLAG_LABELS = sorted(set(RED_FLAGS.values()))
# "삽관 준비 중" is not an intubated patient yet.
_NOT_YET_AFTER = re.compile(r"\S{0,2}\s*(?:필요|준비|예정|고려|거부|대기|불가|금지)")
_NOT_YET_BEFORE = re.compile(r"\b(?:to|will|may|should|must)\s+be\s*$")
_DONE_AFTER = re.compile(r"[^.;\n]*(?:시행|완료|성공|하였|했)")  # "삽관 필요하여 시행함"

# Digits are read to the end, so "HR 1200" is out of range instead of 120.
_VALUE = r"\s*[:=]?\s*(\d+(?:\.\d+)?)"
_VITALS = {name: re.compile(label + _VALUE, re.IGNORECASE) for name, label in {
    "hr": r"(?:\bHR|\bPR|pulse|맥박|심박수?)",
    "spo2": r"(?:SpO2|SaO2|O2\s*sat|산소포화도)",
    "rr": r"(?:\bRR|호흡수)",
    "gcs": r"GCS",
    "ktas": r"(?:pre-?\s*ktas|ktas)\s*(?:level\s*)?",
}.items()}
_BP = re.compile(r"(?:\bBP|혈압)\s*[:=]?\s*(\d+)\s*/\s*(\d+)", re.IGNORECASE)
_SPO2_FRACTION = re.compile(r"(?:SpO2|SaO2|O2\s*sat|산소포화도)\s*[:=]?\s*(0?\.\d{1,3})(?!\d)", re.IGNORECASE)
_DASH = r"[-–~∼〜]"
# "2-3", "88% → 96%", "3에서 2로": two numbers for one field. Within a line, or the dash is a list bullet.
_SECOND_VALUE = re.compile(rf"[ \t]*%?[ \t]*(?:{_DASH}|->|→|에서|to\b)[ \t]*\d+(?:\s*/\s*\d+)?")
_GCS_PARTS = re.compile(r"\s*[+/]\s*(?!15\b)\d")  # "4/5/6", "3+4+5"; "13/15" is a total

_AGE = [
    re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:yo\b|y/o|yr\b(?!\s*(?:history|hx|h/o|ago))|years?\s*old|"
               r"세(?!\s?(?:대|트|미만|이하|이상)))", re.IGNORECASE),
    re.compile(r"\b[MF]\s*/\s*(\d+)\b", re.IGNORECASE),
]
_RANGE_BEFORE = re.compile(rf"\d+[ \t]*{_DASH}[ \t]*$")
_KO_WORD = r"(?:(?<![가-힣])|(?<=[세대령인]))"  # "72세여성", not "참여자" or "강남성모병원"
_SEX = [
    ("female", re.compile(rf"\b(?:female|woman)\b|{_KO_WORD}(?:여성(?!\s?(?:병원|센터|호르|의학))|여자)|(?<![가-힣])여\s*\)",
                          re.IGNORECASE)),
    ("male", re.compile(rf"\b(?:male|man)\b|{_KO_WORD}(?:남성(?!모|심|형|호르)|남자)|(?<![가-힣])남\s*\)", re.IGNORECASE)),
]
# 남아 (boy) also means "remains", and a newborn is not the patient: these count only next to an age.
_AGE_UNIT = r"(?:세|개월|yo|y/o|years?\s*old|months?\s*old)"
_CHILD_SEX = [(sex, re.compile(rf"(?<={unit})\s*[(,]?\s*(?:{word})(?!\s*있|서)", re.IGNORECASE))
              for sex, word in (("female", r"girl\b|여아"), ("male", r"boy\b|남아"))
              for unit in ("세", "개월", "yo", "y/o", "old")]
_CHILD_SEX += [(sex, re.compile(rf"(?:{word})(?=\s*[(,]?\s*(?:생후\s*)?\d+\s*{_AGE_UNIT})", re.IGNORECASE))
               for sex, word in (("female", r"\bgirl|여아"), ("male", r"\bboy|남아"))]

# People other than the patient whose age or sex may stand in the note.
_RELATION = (r"(?:보호자|배우자|남편|아내|부인|딸|아들|어머니|아버지|모친|부친|며느리|사위|손자|손녀|동생|누나|언니|오빠|형제|자매|"
             r"친구|지인|동료|이웃|목격자|신고자|간병인|요양보호사|동승자|구급대원|"
             r"\b(?:daughter|son|wife|husband|mother|father|brother|sister|friend|neighbou?r|bystander|witness|"
             r"caregiver|guardian|companion|partner|spouse|caller|paramedic|nurse)\b)")
# "보호자(배우자, 70세)", "35세 딸", "35세 여성 보호자"; always within one line.
_OTHER_BEFORE = re.compile(_RELATION + r"(?:은|는|이|가)?[ \t]*[(:,]?[ \t]*$", re.IGNORECASE)
_OTHER_AFTER = re.compile(r"[ \t]*(?:" + _RELATION + r"|형(?=[과이은의도 \t.,)]|$))", re.IGNORECASE)  # "3세 형과", not "A형"
_OTHER_AFTER_SEX = re.compile(r"[ \t]*(?:여성|남성|여자|남자|female|male|woman|man)[ \t]*" + _RELATION, re.IGNORECASE)
_BY_SOMEONE = re.compile(r"\b(?:by|with)\s+(?:an?|the|his|her|their)\s+(?:\w+\s+)?$", re.IGNORECASE)
_PATIENT_BEFORE = re.compile(r"(?:환자|\bpt\.?|\bpatient)[ \t]*(?:는|은|:|,|\(|is\s+an?|is)?[ \t]*$", re.IGNORECASE)

_DURATION = re.compile(  # "2시간 30분", "1시간 반", "1.5 h", "1h30m", "45 min"
    r"(?P<h>\d+(?:\.\d+)?)\s*(?:h(?:ours?|rs?)?(?![a-z])|시간)"
    r"(?:[ \t]*(?P<half>반)|[ \t]*(?:and[ \t]+)?(?P<hm>\d{1,2})\s*(?:m(?:in(?:ute)?s?)?(?![a-z])|분))?"
    r"|(?P<m>\d+)\s*(?:min(?:ute)?s?(?![a-z])|분)", re.IGNORECASE)
_ONSET = re.compile(r"(?:onset|lkw|last\s+known\s+well|발생|발병|최종\s*정상)[ \t]*[:=]?[ \t]*(?=\d)",
                    re.IGNORECASE)
# "5분간 지속", "3시간 이내", "20 min prior to arrival" are not the time that has passed until now.
_NOT_ELAPSED = re.compile(r"\s*(?:간|만에|동안|지속|이내|이상|미만|넘|prior\s+to|before|after|post\b|following|into\b)",
                          re.IGNORECASE)
UNWITNESSED_ONSET = ("unknown onset", "onset unknown", "lkw unknown", "unwitnessed", "wake-up", "woke up with",
                     "발병 시각 불명", "발병 시간 불명", "발생 시각 불명")
VAGUE_ONSET = ("this morning", "yesterday", "last night", "시간 모름", "모름", "불명", "아침부터", "어제", "새벽")


def durations(note: str, span: tuple[int, int]) -> list[int]:
    """Minutes for every duration in the note that the span touches (a quote "1시간" of "1시간 20분" gives 80)."""
    return [_minutes(m) for m in _DURATION.finditer(note) if m.start() < span[1] and span[0] < m.end()]


def has_range(text: str) -> bool:
    return re.search(rf"\d\s*(?:{_DASH}|->|→)\s*\d", text) is not None


def _minutes(m: re.Match) -> int:
    if m["m"]:
        return int(m["m"])
    return round(float(m["h"]) * 60) + (30 if m["half"] else int(m["hm"] or 0))


@dataclass
class IntakeResult:
    note: str
    fields: dict[str, ExtractedField]
    red_flags: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # context the clinician should see (negation, history, conflict)
    source: str = "rule"  # which extractor produced the proposals

    @property
    def missing(self) -> list[str]:
        return [k for k in REQUIRED_FIELDS if self.fields[k].status == "missing"]

    @property
    def invalid(self) -> list[str]:
        return [k for k, f in self.fields.items() if f.status == "invalid"]

    @property
    def can_proceed(self) -> bool:
        return not self.missing and not self.invalid

    @property
    def to_check(self) -> list[tuple[str, str]]:
        """(field, why it was left) for everything the clinician has to fill or correct, plus optional values
        the note mentions without giving one clear value."""
        unclear = [k for k in OPTIONAL_FIELDS if self.fields[k].status == "missing" and self.fields[k].evidence]
        return [(FIELD_LABELS[k], self.fields[k].message or "원문에서 찾지 못함")
                for k in [*self.missing, *self.invalid, *unclear]]


class Extractor(Protocol):
    def extract(self, note: str) -> IntakeResult: ...


def _validate(name: str, value: float) -> tuple[str, str]:
    lo, hi = RANGES.get(name, (float("-inf"), float("inf")))
    if lo <= value <= hi:
        return "extracted", ""
    return "invalid", f"허용 범위 {lo:g}–{hi:g} 밖 — 수동 확인 필요"


Mention = tuple[object, tuple[int, int], str]  # value, span in the note, why it cannot be used ("" if it can)


def _blank(name: str, note: str = "", span: tuple[int, int] | None = None, message: str = "") -> ExtractedField:
    """Left for the clinician. A span marks what the note does say, when it is not one clear value."""
    return ExtractedField(name, None, "missing", 0.0, note[span[0]:span[1]] if span else "", span, message)


def _settle(name: str, note: str, mentions: list[Mention], confidence: float = 0.95, message: str = "") -> ExtractedField:
    """Propose a value only when every mention in the note is usable and says the same thing."""
    if not mentions:
        return _blank(name)
    for _, span, problem in mentions:
        if problem:
            return _blank(name, note, span, problem)
    if len({value for value, _, _ in mentions}) > 1:
        quotes = ", ".join(dict.fromkeys(note[a:b].strip() for _, (a, b), _ in mentions))
        return _blank(name, note, mentions[0][1], f"서로 다른 값이 적혀 있음({quotes}) — 어느 값인지 확인해 입력")
    value, (a, b), _ = mentions[0]
    status, error = _validate(name, value) if isinstance(value, int) else ("extracted", "")
    return ExtractedField(name, value, status, confidence, note[a:b], (a, b), error or message)


def _number(text: str) -> tuple[int, str]:
    return (int(text), "") if "." not in text else (0, "소수로 적힘 — 값과 단위를 확인해 입력")


class RuleBasedExtractor:
    """Deterministic stand-in for an approved clinical-language model."""

    def extract(self, note: str) -> IntakeResult:
        low = note.lower()
        notes: list[str] = []
        fields = {name: _settle(name, note, self._vital(name, note, pat)) for name, pat in _VITALS.items()}
        fields.update(self._blood_pressure(note))
        frac = _SPO2_FRACTION.search(note)
        if frac and fields["spo2"].status == "missing":
            fields["spo2"] = ExtractedField("spo2", None, "invalid", 0.0, frac.group(0), frac.span(),
                                            "비율(예: 0.96)로 적힌 것으로 보임 — % 값으로 확인 필요")
        fields["age"] = self._age(note)
        fields["onset_min"] = self._onset(note)
        fields["sex"] = self._sex(note, fields["age"])
        fields["pathway"] = self._pathway(low, note, fields["age"], notes)
        red = self._red_flags(low, note, notes)
        if fields["sex"].value == "male" and (fields["pathway"].value == "obstetric" or "임신" in red):
            msg = "남성으로 읽혔는데 임신·분만 표현이 있음 — 성별과 누구에 대한 내용인지 확인"
            notes.append(msg)
            fields["sex"] = _blank("sex", note, fields["sex"].span, msg)
        return IntakeResult(note=note, fields=fields, red_flags=red, notes=list(dict.fromkeys(notes)))

    @staticmethod
    def _vital(name: str, note: str, pattern: re.Pattern) -> list[Mention]:
        out: list[Mention] = []
        for m in pattern.finditer(note):
            if name == "hr" and re.match(r"\s*ms", note[m.end():], re.IGNORECASE):  # PR interval, not pulse rate
                continue
            value, problem = _number(m.group(1))
            end = m.end()
            second = _SECOND_VALUE.match(note, end)
            if second:
                end, problem = second.end(), "범위나 변화한 값으로 적힘 — 현재 값을 확인해 입력"
            elif name == "gcs" and _GCS_PARTS.match(note, end):
                problem = "E·V·M 세부 점수로 보임 — 합계를 확인해 입력"
            out.append((value, (m.start(), end), problem))
        return out

    @staticmethod
    def _blood_pressure(note: str) -> dict[str, ExtractedField]:
        readings = []
        for m in _BP.finditer(note):
            second = _SECOND_VALUE.match(note, m.end())
            readings.append(((int(m.group(1)), int(m.group(2))), (m.start(), second.end() if second else m.end()),
                             "범위나 변화한 값으로 적힘 — 현재 값을 확인해 입력" if second else ""))
        if len({value for value, _, _ in readings}) > 1:  # keep both numbers from the same reading
            quotes = ", ".join(dict.fromkeys(note[a:b] for _, (a, b), _ in readings))
            msg = f"혈압이 여러 번 적혀 있음({quotes}) — 현재 값을 확인해 입력"
            return {name: _blank(name, note, readings[0][1], msg) for name in ("sbp", "dbp")}
        return {name: _settle(name, note, [(value[i], span, problem) for value, span, problem in readings])
                for i, name in enumerate(("sbp", "dbp"))}

    @staticmethod
    def _age(note: str) -> ExtractedField:
        found = [m for pat in _AGE for m in pat.finditer(note)]
        own = [m for m in found if not (_OTHER_BEFORE.search(note, 0, m.start()) or _OTHER_AFTER.match(note, m.end()))]
        own = [m for m in own if _PATIENT_BEFORE.search(note, 0, m.start())] or own
        if len({m.group(1) for m in own}) > 1:
            own = [m for m in own if not _OTHER_AFTER_SEX.match(note, m.end())] or own
        if found and not own:
            return _blank("age", note, found[0].span(), "보호자 등 다른 사람의 나이로 보임 — 환자 나이를 확인해 입력")
        mentions: list[Mention] = []
        for m in own:
            value, problem = _number(m.group(1))
            before = _RANGE_BEFORE.search(note, 0, m.start())
            mentions.append((value, (before.start() if before else m.start(), m.end()),
                             "범위로 적힘 — 나이를 확인해 입력" if before else problem))
        return _settle("age", note, mentions)

    @staticmethod
    def _sex(note: str, age: ExtractedField) -> ExtractedField:
        found = [(sex, m.span(), "") for sex, pat in _SEX + _CHILD_SEX for m in pat.finditer(note)]
        found.sort(key=lambda x: x[1])
        own = [x for x in found if not (_OTHER_BEFORE.search(note, 0, x[1][0]) or _BY_SOMEONE.search(note, 0, x[1][0]))]

        def beside_age(x: Mention) -> bool:  # "72세 남성", "72yo male", "여성, 44세"
            start, end = x[1]
            if age.span is None:
                return False
            if end <= age.span[0]:
                return re.fullmatch(r"[ \t(/,:·-]*", note[end:age.span[0]]) is not None
            gap = note[age.span[1]:start]
            return (re.fullmatch(r"[ \t(/,:·-]*(?:old)?[ \t,]*", gap, re.IGNORECASE) is not None
                    and not ("," in gap and _OTHER_AFTER.match(note, end)))

        own = [x for x in own if beside_age(x)] or [x for x in own if not _OTHER_AFTER.match(note, x[1][1])]
        if found and not own:
            return _blank("sex", note, found[0][1], "보호자 등 다른 사람의 성별로 보임 — 환자 성별을 확인해 선택")
        return _settle("sex", note, own)

    @staticmethod
    def _onset(note: str) -> ExtractedField:
        low = note.lower()
        mentions: list[Mention] = []
        for key in _ONSET.finditer(note):
            m = _DURATION.match(note, key.end())
            if m:
                other = _NOT_ELAPSED.match(note, m.end())
                mentions.append((_minutes(m), (key.start(), other.end() if other else m.end()),
                                 "지금까지 지난 시간이 아닐 수 있음(지속 시간·범위·다른 시점 기준) — 마지막 정상 시각을 확인해 입력"
                                 if other else ""))
        vague = next((c for c in UNWITNESSED_ONSET + (() if mentions else VAGUE_ONSET) if c in low), None)
        if vague:
            pos = low.find(vague)
            return _blank("onset_min", note, (pos, pos + len(vague)),
                          f"발병 시각이 불명확함('{vague}') — 마지막 정상 시각(LKW)을 확인해 입력")
        if not mentions:
            return _blank("onset_min", message="절대 시각(LKW) 확인 필요")
        # Relative times are ambiguous: confidence stays below auto-accept level.
        return _settle("onset_min", note, mentions, 0.8, "상대 시간 — 절대 시각 확인 필요")

    @staticmethod
    def _pathway(low: str, note: str, age_field: ExtractedField, notes: list[str]) -> ExtractedField:
        age = age_field.value if age_field.status == "extracted" else None
        scored = []  # (hits, key, first_span)
        for key, p in PATHWAYS.items():
            if key == "pediatric" and age is not None and age >= PEDIATRIC_AGE_LIMIT:
                continue
            hits, first = 0, None
            for kw in p.keywords:
                current = False
                for span in find_keyword(low, kw):
                    ctx = keyword_context(low, *span)
                    if ctx == CURRENT:
                        current, first = True, min(first or span, span)
                    else:
                        why = {NEGATED: "부정 표현으로 판단해", HISTORY: "과거력·가족력으로 판단해",
                               UNCLEAR: "부정이나 과거력일 수 있어"}[ctx]
                        notes.append(f"{why} 경로 근거에서 제외: '{snippet(note, *span)}' ({p.label})")
                hits += current
            if hits:
                scored.append((hits, key, first))
        scored.sort(key=lambda x: -x[0])
        best_hits, best, best_span = scored[0] if scored else (0, None, None)

        if age is not None and age < PEDIATRIC_AGE_LIMIT and best in (None, "trauma", "pediatric"):
            span = best_span or (0, 0)
            return ExtractedField("pathway", "pediatric", "extracted", 0.85,
                                  note[span[0]:span[1]], span, f"{age}세 → 소아 경로 규칙 적용")
        if best is None:
            return _blank("pathway", message="임상 경로를 특정할 근거 없음 — 임상의 선택 필요")
        if len(scored) > 1:
            second_hits, second, second_span = scored[1]
            if second_hits == best_hits or second_hits >= 2:
                msg = (f"경로 근거가 충돌함 ({PATHWAYS[best].label} {best_hits}개 vs "
                       f"{PATHWAYS[second].label} {second_hits}개) — 의료진이 직접 선택")
                notes.append(msg)
                return _blank("pathway", note, best_span, msg)
            notes.append(f"다른 경로의 근거도 있음: '{snippet(note, *second_span)}' ({PATHWAYS[second].label}) — 확인 필요")
        conf = min(0.95, 0.6 + 0.1 * best_hits)
        return ExtractedField("pathway", best, "extracted", conf,
                              note[best_span[0]:best_span[1]], best_span,
                              f"근거 키워드 {best_hits}개")

    @staticmethod
    def _red_flags(low: str, note: str, notes: list[str]) -> list[str]:
        """Flags the note supports. Only a clear negation removes one; anything doubtful stays on with a question."""
        seen: dict[str, dict[str, str]] = {}  # label -> context -> quote
        for key, label in RED_FLAGS.items():
            for span in find_keyword(low, key):
                ctx = keyword_context(low, *span)
                if label == INTUBATED and ctx == CURRENT and (
                        _NOT_YET_AFTER.match(low, span[1]) or _NOT_YET_BEFORE.search(low, 0, span[0])):
                    ctx = UNCLEAR if _DONE_AFTER.match(low, span[1]) else "not yet"
                seen.setdefault(label, {}).setdefault(ctx, snippet(note, *span))
        flags = []
        for label, quotes in seen.items():
            off = quotes.get(NEGATED) or quotes.get("not yet")
            doubtful = quotes.get(UNCLEAR) or quotes.get(HISTORY)
            if CURRENT not in quotes and not doubtful:
                why = "부정 표현으로 판단해" if NEGATED in quotes else "아직 시행 전으로 보여"
                notes.append(f"{why} 위험 신호에서 제외: '{off}' ({label})")
                continue
            flags.append(label)
            if CURRENT not in quotes:
                notes.append(f"위험 신호 '{label}': '{doubtful}'이(가) 부정이나 과거력일 수 있음 — 현재 상태인지 확인 필요")
            elif off:
                notes.append(f"위험 신호 '{label}': 있다는 표현과 없다는 표현('{off}')이 함께 있음 — 확인 필요")
        return sorted(flags)


def build_case(case_id: str, origin_id: str, values: dict, note: str = "", red_flags: list[str] | None = None,
               confirmed_by: str = "", confirmed_at: datetime | None = None) -> CaseRecord:
    """Create a CaseRecord from clinician-confirmed values; re-validates every field."""
    for name in REQUIRED_FIELDS:
        if values.get(name) in (None, ""):
            raise ValueError(f"필수 항목 누락: {FIELD_LABELS[name]}")
    for name, (lo, hi) in RANGES.items():
        v = values.get(name)
        if v is not None and not (lo <= v <= hi):
            raise ValueError(f"{FIELD_LABELS[name]} 값 {v}이(가) 허용 범위 {lo:g}–{hi:g} 밖입니다")
    if values["pathway"] not in PATHWAYS:
        raise ValueError(f"알 수 없는 임상 경로: {values['pathway']}")
    return CaseRecord(
        case_id=case_id,
        origin_id=origin_id,
        age=int(values["age"]),
        sex=values["sex"],
        pathway=values["pathway"],
        ktas=int(values["ktas"]),
        onset_min=float(values["onset_min"]),
        sbp=int(values["sbp"]),
        hr=int(values["hr"]),
        spo2=int(values["spo2"]),
        dbp=None if values.get("dbp") is None else int(values["dbp"]),
        rr=None if values.get("rr") is None else int(values["rr"]),
        gcs=None if values.get("gcs") is None else int(values["gcs"]),
        red_flags=list(red_flags or []),
        note=note,
        confirmed_by=confirmed_by,
        confirmed_at=confirmed_at,
    )
