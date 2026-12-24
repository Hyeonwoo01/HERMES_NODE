"""Is a keyword in a referral note a current finding of this patient?

A small rule set in the spirit of NegEx (Chapman et al. 2001) and ConText (Harkema et al. 2009), written for
transfer notes that mix English and Korean. English puts the negation first and may spread it over a list
("no A, B or C"); Korean puts it last ("A 및 B 없음"); a past-history heading covers the rest of its sentence.

Wording that can be read both ways ("A, B 없음") is reported as ``UNCLEAR``: callers ask the clinician
instead of guessing.
"""

from __future__ import annotations

import re

CURRENT, NEGATED, HISTORY, UNCLEAR = "current", "negated", "history", "unclear"


def _re(*parts: str) -> re.Pattern:
    return re.compile("".join(parts))


# ---- finding a keyword as a word of its own -------------------------------

# Phrases that contain a keyword by accident: "환자상태" has 자상 (stab wound), "30분만에" has 분만 (delivery).
_LOOKALIKE = _re("|".join([
    r"환자상[태황]", r"보호자상담",
    r"\d\s*분만", r"[몇수]\s?분만에",
    r"[전대]화상", r"화상\s?(?:통화|회의|진료|연결|전화|상담|협진|자문)",
    r"(?:혈압|맥박|포화도|혈색소|수치)[이가은는]?\s*추락",
    r"영양수액", r"양수[기리역]", r"등산모임", r"소아마비", r"[비미]임신", r"주임신경", r"미삽관",
    r"위경련", r"(?:근육?|종아리)\s?경련",
    r"heat\s?stroke", r"stroke\s+volume", r"burning", r"stabbing\s+(?:\w+\s+)?(?:pain|sensation)",
    r"child-?\s?pugh",
]))
_INFLECTION = r"(?:s|es|ed|ing|bed|bing|tic|ren)?"


def find_keyword(low: str, keyword: str) -> list[tuple[int, int]]:
    """Spans of ``keyword`` in the lowercased note.

    English keywords match whole words with common endings ("stab" finds "stabbed", not "stable"); a trailing
    ``*`` allows any ending. Look-alike phrases are skipped.
    """
    stem = re.escape(keyword.rstrip("*"))
    if keyword.isascii():
        ending = r"[a-z]*" if keyword.endswith("*") else _INFLECTION
        stem = rf"(?<![a-z]){stem}{ending}(?![a-z])"
    decoys = [m.span() for m in _LOOKALIKE.finditer(low)]
    return [m.span() for m in re.finditer(stem, low)
            if not any(a < m.end() and m.start() < b for a, b in decoys)]


# ---- negation --------------------------------------------------------------

# What may stand between a Korean keyword and its negation: "항응고[제를] [복용]하고 있지 [않음]". Any other word
# ends the search, so "경련 후 의식 없음" and "임신 중 특이 소견 없음" are not read as "no seizure" and "not pregnant".
_PARTICLE = r"(?:은|는|이|가|도|을|를|의|상)?"
_ENDING = r"(?:성|제제|제|부(?=\S?\s?아[니님닌])|약물|약|한|된|하지|되지|되어\s?있지|하고\s?있지)?"
_BRIDGE = (r"(?:\s*(?:증상|소견|양상|징후|증거|상태|여부|가능성|의심|반응(?=\s?(?:검사|음성|\())|검사|테스트|과거력|기왕력|"
           r"병력|복용력|복용|투약|투여|처방|사용|시행|발생|발작|동반(?!\s?(?:증상|소견|질환|손상))|호소|관찰|필요|받은|적|"
           r"중(?=이?\s?아[니님닌]|이지|인\s?것)|것으로|결과|현재|전혀|등(?:\s?특이)?|같은|모두|전부|다(?=\s)|"
           r"보이지|나타나지|있지|먹지|드시지)(?:하지|하시지|되지|이지|인\s?것|하고\s?있지|한|하는|된|되는)?"
           + _PARTICLE + r"){0,4}")
_KO_LEAD = "^" + _ENDING + _PARTICLE + _BRIDGE
_NONE = r"없(?!애|다가|어(?:지|졌|짐|진))"  # not "없어짐" (it was there and went away)
_KO_NOT = (r"\s*[:=]?\s*(?:" + _NONE + r"|않|아님|아니(?!면|라면|냐)|아닌(?!지|가)|"
           r"안\s?(?:함|하|한|해|했|됨|되|된|돼|됐|보|먹(?!\S?\s?지)|드(?:시|심|셔|셨|신(?!\s?지)))|"
           r"못\s?(?:함|하|한|해|했)|불필요|미(?:복용|시행|투여|사용|발생)|음성|부인(?=$|[\s.,)함하했])|"
           # "배제할 수 없음", "배제 위해 CT": still suspected
           r"배제(?!를?\s?(?:할|못|불가|안|어려|필요|위|목적|되지|하지|하기))|"
           r"\(\s?-\s?\)|(?:무|x(?!\s?\d))(?=$|[\s,.)/]))")
_KO_NEGATED = _re(_KO_LEAD, _KO_NOT)
_KO_ASSERTED = _re("^", _PARTICLE, r"\s*(?:의심|의증|추정|진단|확진|발생|지속|동반|있|\d)")
_KO_UNSURE = _re(_KO_LEAD, r"\s*(?:확인\s?(?:안|못|불가|필요|되지|중)|미확인|모름|모르|불명|불확실|낮|희박|적음|중단|끊|"
                 r"목격\s?(?:되지|안|못)|없어|안\s?(?:먹|드)|아닐|아닌[지가])")
# A denial the writer is not sure of, seen from the end of the denial: "없[는 것 같음]", "없[는지 확인 필요]", "없[음?]".
_HEDGED = _re(r"(?:[았었했]|하|되|된|될|일|인)?(?:음|던|은|는|을|어)?(?:지|다고|다는)?(?:으로|로)?\s?"
              r"(?:것|거|걸|게)?(?:으로|로|이|은)?\s{0,3}\(?\s{0,3}"
              r"(?:\?|(?<=[것거게])\s?같|듯|추정|추측|보(?:임|이|여|입|기\s?(?:어|힘))|생각|단정|장담|불확실|불명확|불분명|모름|"
              r"모르(?!핀)|확실(?:하지|치)|확인\s?(?:필요|안|못|불가|중(?!환)|요))")
# "임신 검사 안 함" says nothing about pregnancy; "경련 없었으나 도착 후 발생" ends with a seizure.
_KO_UNTESTED = _re("^", _PARTICLE, r"(?:\s*(?:여부|가능성|반응))*\s*(?:검사|테스트)\S?\s*(?:시행\S{0,2}\s*)?(?:안|않|못|미시행|없)")
_KO_LATER = _re(_KO_LEAD, r"\s*(?:없|않)\S{0,3}?(?:으나|지만|는데|다가|\s?하나)\s*(?:(?:\d+\s?(?:분|시간|일)|도착|이송|내원|입원|"
                r"병원|응급실|이후|후|전|중|부터|현재|금일|오늘|방금|갑자기|다시|새로|에서|에|보호자|가족|목격자|진술|상|는|은|이|가)"
                r"\s*){0,7}(?:발생|시작|생기|생겨|생김|생겼|나타|재발|있)")
# "A 및 B 없음" denies both; "A, B 없음" may mean "A, and no B". The same goes for a shared "과거력".
_ITEM = r"[^\s,./\d]{1,8}(?:\s(?!모두|전부|다\s)[^\s,./\d]{1,6})?"
_JOIN = r"(?:,|/|·|및|이나|나|과|와|또는|혹은)"
_KO_LIST = _re("^", _ENDING, _PARTICLE, r"\s*", _JOIN, r"\s*(?P<items>", _ITEM, r"(?:\s*", _JOIN, r"\s*", _ITEM, r"){0,4}?)",
               r"\s*(?P<all>모두|전부|다)?\s*(?P<cue>(?:(?:과거력|기왕력|병력|가족력)\S?\s*)?"
               r"(?:", _NONE, r"|음성|부인(?=$|[\s.,)함하했]))|과거력|기왕력|병력|가족력)")
# "의식 없음" is a finding of its own, "흉통, 호전 없음" is about the pain, and "경련과 의식저하 있음, 구토 없음"
# asserts the first two.
_NOT_A_DENIED_LIST = _re(r"(?:의식|반응|맥박|맥|호흡|반사|박동|태동|소변|감각|호전|변화|회복|감소|차도)[이가은는도]?$|"
                         r"있|발생|지속|호소|의심|동반|악화|양성|상승|함께|같이|더불어|관련|후")

_EN_NOT = _re(r"\b(?:no|not|denies|denied|denying|without|w/o|never|neg(?:ative)?\s+for|free\s+of|absence\s+of|absent|"
              r"ruled\s+out)\b(?!\s+(?:only|improvement|change|relief|response)\b)")
_EN_NOT_AFTER = _re("^", _ENDING, r"(?:\s+(?:is|was|were|are|has|have|been|test(?:ing)?|activity|symptoms?|signs?|use|therapy))*"
                    r"(?:\s*[:=]\s*(?:no|none|nil|n(?!/[a-z]\b))\b|\s*[:=]?\s*(?:\(\s?-\s?\)|-free\b|negative\b|neg\b|absent\b|"
                    r"denied\b|excluded\b|ruled\s+out\b|"
                    r"not\s+(?:seen|present|noted|suspected|reported|found|observed|needed|required|indicated)\b))")
_EN_UNSURE_AFTER = _re(r"^(?:\s+(?:is|was))?\s+unlikely\b|"
                       r"^(?:\s+status\s*[:=]?|\s*[:=])\s*(?:unknown|unclear|uncertain|not\s+known|n/a)\b|"
                       r"^(?:\s+test(?:ing)?)?\s+not\s+(?:done|performed|checked|tested|confirmed)\b|"
                       r"^\s+n(?=\s*(?:$|[,;)]))|"  # "LOC Y, seizure N"
                       # "chest pain, dyspnea: denied"
                       r"^(?:,\s*[a-z -]{1,30}?){1,4}\s*[:-]?\s*(?:denied|negative|absent|not\s+(?:seen|present|noted|reported))\b")
# Words that end the reach of an earlier "no": "no pulse after car crash", "no hemorrhage but intubated".
_EN_STOP = _re(r"\b(?:but|however|although|though|except|after|following|since|due\s+to|because|despite|until|when|"
               r"while|then|developed|found)\b|이후|후\b")
# What may stand between "no" and the keyword in a clear negation. Any other word leaves a question: "no allergies
# warfarin 5 mg", "not sure if she is pregnant", "no further seizures" (there was one).
_EN_MODIFIERS = _re(r"(?:[\s/-]|\b(?:an?|the|any|his|her|of|for|on|in|to|be|been|being|had|has|have|having|is|was|were|are|taking|"
                    r"takes?|using|yet|current(?:ly)?|presently|known|witnessed|reported|recent|new|prior|previous|past|active|acute|"
                    r"obvious|clear|apparent|clinical|definite|overt|significant|suspected|focal|generali[sz]ed|tonic|clonic|"
                    r"left|right|sided|bilateral|unilateral|severe|mild|signs?|symptoms?|evidence|history|hx|suspicion|concern|"
                    r"indication|need|use|episodes?)\b)*")
_AGAIN = _re(r"(?:(?<!현)재|추가(?:적인|로)?\s?|더\s?이상(?:의|은)?\s?|또(?:\s?다른)?\s?)$")  # "재경련 없음": there was a first one
_EN_UP_TO = _re(r"^(?:\s+activity)?\s+(?:since|until)\b")  # "no seizure until this morning"
_SPREADS = _re(r"^(?:no|den\w+|without|w/o|neg\w*\s+for|free\s+of|absence\s+of)$")  # "no A, B"; but not "not A, B"
_EN_ASSERTED = _re(r"\b(?:suspected|possible|probable|new|has|had|have|with|shows?|needs?|found|ongoing|is|was|are|on|"
                   r"takes?|taking)\b")
_EN_HEDGED = _re(r"\b(?:probably|likely|possibly|maybe|perhaps|presumably|apparently)\s+$")  # "probably no seizure"
# The rest of "no A, B, or C" seen from A or B; a new "no"/"denies" starts a statement of its own.
_EN_OR_LIST_AFTER = _re(r"^(?:,(?!\s*(?:no|not|denies|denied|without)\b)[a-z\s-]{1,30}){0,4}?,?\s*\b(?:or|nor)\s+[a-z]")

# ---- past history, family history ------------------------------------------

_YEARS_AGO = r"\d+\s?(?:년|개월|달)\s?전(?!부터)"
_NOW = _re(r"\b(?:now|currently|today|present(?:s|ed|ing)|complain(?:s|ing)?|c/o|acute|sudden(?:ly)?)\b|"
           r"현재|금일|오늘|이번|내원|호소|갑자기|갑작|급성|\d\s?(?:분|시간)\s?전|\d\s?(?:min|h|hr|hrs|hours?)\s+ago")
_NOTHING = r"(?!\s*\S{0,2}\s*(?:특이\S{0,3}\s*)?(?:사항\S?\s*|소견\S?\s*)?(?:있|없|none|unremarkable|negative|\(-\)|무\b))"
_HISTORY_HEADING = _re(r"(?:\bpmhx?\b|\b(?:past|medical|family)\s+(?:medical\s+)?h(?:istory|x)\b|\bfhx?\b|\bhistory(?=:)|"
                       r"과거력|기왕력|(?<!현)병력|가족력|기저\s?질환)", _NOTHING)
_HISTORY_LIST = _re(r"\b(?:history\s+of|hx(?:\s+of)?|h/o)\b")
_HISTORY_BEFORE = _re(r"\bprevious(?!\s+(?:hospital|facility|er|ed)\b)\b|\bprior\b(?!\s+to)|"
                      r"(?<!s )(?<!r )(?<!r-)\bold(?=\s*$)|과거(?!력)|이전(?!\s?(?:병원|의료기관|기관|부터))|예전|작년|재작년|",
                      _YEARS_AGO, r"|(?:19|20)\d\d\s?년(?!\s?\d{1,2}월\s?\d{1,2}일)")
_HISTORY_AFTER = _re("^", _ENDING, _PARTICLE, r"\s*\(?\s*(?:과거력|기왕력|(?<!현)병력|가족력|history\b|hx\b|", _YEARS_AGO,
                     r"|(?:19|20)\d\d\s?(?:년|[),.]|$)|\d+\s+(?:years?|yrs?|months?)\s+ago|in\s+(?:19|20)\d\d)")
_RELATIVE_BEFORE = _re(r"(?:아버지|어머니|부친|모친|\b(?:father|mother|brother|sister|parents?))\S{0,2}"
                       r"(?:\s+(?:had|has|with))?\s*$")

_SENTENCE_END = _re(r"[;\n]|\.(?!\d)")


def _sentence(low: str, start: int, end: int) -> tuple[str, str]:
    """Text of the keyword's sentence before and after it."""
    left = max((m.end() for m in _SENTENCE_END.finditer(low, 0, start)), default=0)
    right = _SENTENCE_END.search(low, end)
    return low[left:start], low[end:right.start() if right else len(low)]


def _last(pattern: re.Pattern, text: str) -> re.Match | None:
    return max(pattern.finditer(text), key=lambda m: m.start(), default=None)


def _negation(before: str, after: str) -> str | None:
    if _KO_UNTESTED.match(after) or _KO_LATER.match(after):
        return UNCLEAR
    m = _KO_NEGATED.match(after) or _EN_NOT_AFTER.match(after)
    if m or re.search(r"\bnon[- ]$", before):
        return UNCLEAR if _AGAIN.search(before) or _HEDGED.match(after, m.end() if m else 0) else NEGATED
    if _KO_UNSURE.match(after) or _EN_UNSURE_AFTER.match(after):
        return UNCLEAR
    m = _KO_LIST.match(after)
    if m and not _NOT_A_DENIED_LIST.search(m["items"]):
        if (re.search("[,/]", m[0]) and not m["all"]) or _HEDGED.match(after, m.end()):
            return UNCLEAR
        return HISTORY if m["cue"].endswith("력") else NEGATED
    cue = _last(_EN_NOT, before)
    if cue is None:
        return None
    gap = before[cue.end():]
    if _EN_STOP.search(gap):
        return None
    if _EN_UP_TO.match(after):
        return UNCLEAR
    clear = (_EN_MODIFIERS.fullmatch(re.split(r",|\b(?:or|nor)\b", gap)[-1])
             and not _EN_HEDGED.search(before, 0, cue.start()) and not re.match(r"\s*\?", after))
    if "," not in gap:
        return NEGATED if clear else UNCLEAR
    # Past a comma the "no" reaches only through a plain list: "no fever, vomiting or seizure".
    if not _SPREADS.match(cue[0]) or not re.fullmatch(r"[a-z\s,/-]*", gap):
        return None
    if clear and (re.search(r"\b(?:or|nor)\b[^,]*$", gap) or _EN_OR_LIST_AFTER.match(after)):
        return NEGATED
    return None if _EN_ASSERTED.search(gap.rsplit(",", 1)[1]) or _KO_ASSERTED.match(after) else UNCLEAR


def _history(before: str, after: str) -> str | None:
    if _HISTORY_AFTER.match(after) or _RELATIVE_BEFORE.search(before):
        return HISTORY
    cue = _last(_HISTORY_HEADING, before)
    if cue and not _NOW.search(before, cue.end()):
        return HISTORY
    cue = _last(_HISTORY_LIST, before)
    if cue and not _NOW.search(before, cue.end()):
        return UNCLEAR if "," in before[cue.end():] else HISTORY
    cue = _last(_HISTORY_BEFORE, before)
    if cue and "," not in before[cue.end():] and not _NOW.search(before, cue.end()):
        return HISTORY
    return None


def keyword_context(low: str, start: int, end: int) -> str:
    """CURRENT, NEGATED, HISTORY (past or family history) or UNCLEAR for the keyword at low[start:end]."""
    before, after = _sentence(low, start, end)
    if re.match(r"\S{0,3}\s?\(\s?\+\s?\)", after):  # "경련(+)"
        return CURRENT
    return _negation(before, after) or _history(before, after) or CURRENT


def snippet(note: str, start: int, end: int, limit: int = 40) -> str:
    """The phrase around a keyword, short enough to quote in a message to the clinician."""
    left = max((note.rfind(c, 0, start) for c in ".,;\n"), default=-1) + 1
    rights = [i for i in (note.find(c, end) for c in ".,;\n") if i >= 0]
    left, right = max(left, end - limit), min(min(rights, default=len(note)), start + limit)
    return note[left:right].strip()
