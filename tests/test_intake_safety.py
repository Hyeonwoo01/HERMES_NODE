"""The extractor must leave a field empty rather than propose a value the note does not support.

Each case below was a wrong proposal, or a phrase close to one that must keep working. The evaluation set in
evals/ is scored separately (test_llm_intake.py); these notes are deliberately not part of it.
"""

import pytest

from synapse_h.handoff import sbar
from synapse_h.intake import RED_FLAG_LABELS, RuleBasedExtractor, build_case
from synapse_h.note_context import CURRENT, HISTORY, NEGATED, UNCLEAR, find_keyword, keyword_context

EX = RuleBasedExtractor()
KO = " 혈압 120/80, 맥박 80, 산소포화도 97%. Pre-KTAS 3. 발생 40분 전."
EN = " BP 120/80, HR 80, SpO2 97%. Pre-KTAS 3. Onset 40 min ago."
SEIZURE, INTUBATED, ANTICOAG, PREGNANT = "경련", "기관삽관 상태", "항응고제 복용", "임신"


def value(note, name):
    """What the form is pre-filled with as an accepted proposal (None when the clinician must fill it in)."""
    f = EX.extract(note).fields[name]
    return f.value if f.status == "extracted" else None


# ---- red flags -------------------------------------------------------------

@pytest.mark.parametrize("note,flags", [
    ("경련 없음, 항응고제 복용 안 함, 삽관 불필요.", []),
    ("경련은 관찰되지 않았고 항응고제는 현재 복용 중이 아님. 삽관하지 않음.", []),
    ("29세 여성, 임신 아님.", []),
    ("29세 여성, 임신 가능성 없음, 임신반응검사 음성.", []),
    ("No seizure, not on warfarin, not intubated.", []),
    ("No fever, seizure, or vomiting.", []),
    ("Denies pregnancy. Seizure-free. Intubated: no. 항응고제: 없음.", []),
    ("fever(+) 경련(-) 항응고제(-)", []),
    ("위경련으로 진통제 투여, 근육 경련 호소.", []),
    ("삽관 준비 중.", []),
    ("항응고제나 항혈소판제 복용 없음.", []), ("항응고제 안 드심.", []), ("삽관: N / 항응고제: N", []),
    ("경련은 없었지만 의식저하 있음.", []), ("경련 등 특이 증상 없음.", []), ("항응고제 복용 중인 것은 아님.", []),
    ("No witnessed seizure activity.", []), ("Patient is not on any anticoagulants.", []),
    # present: must never be dropped because a negation stands nearby
    ("경련 후 의식 없음.", [SEIZURE]),
    ("경련 멈추지 않음.", [SEIZURE]),
    ("경련, 의식 없음.", [SEIZURE]),
    ("경련(+) 구토(-)", [SEIZURE]),
    ("항응고제 복용 중, 부작용 없음.", [ANTICOAG]),
    ("임신 35주, 출혈 없음.", [PREGNANT]),
    ("임신 배제할 수 없음.", [PREGNANT]),
    ("No hemorrhage on CT but intubated.", [INTUBATED]),
    ("No pulse after seizure.", [SEIZURE]),
    ("이전 병원에서 삽관 후 전원.", [INTUBATED]),
    ("임신 중 특이 소견 없음.", [PREGNANT]), ("임신부 동반 증상 없음.", [PREGNANT]),
    ("항응고제 복용 중 증상 없음.", [ANTICOAG]), ("삽관 상태 반응 없음.", [INTUBATED]),
])
def test_red_flags_follow_negation(note, flags):
    assert EX.extract(note).red_flags == flags


@pytest.mark.parametrize("note,flag", [
    ("과거력: 심방세동, 항응고제 복용.", ANTICOAG),       # past history or current medication
    ("경련 과거력 있음.", SEIZURE),
    ("임신 여부 확인 안 됨.", PREGNANT),
    ("항응고제 중단 3일째.", ANTICOAG),
    ("경련, 구토 없음.", SEIZURE),                       # "seizure; no vomiting" or "neither"
    ("No hemorrhage, intubated, GCS 7.", INTUBATED),
    ("임신 검사 안 함.", PREGNANT), ("Pregnancy test not done.", PREGNANT), ("Not sure if she is pregnant.", PREGNANT),
    ("내원 후 재경련 없음.", SEIZURE), ("No further seizures after lorazepam.", SEIZURE),  # there was a first one
    ("이송 중 경련 없었으나 도착 후 발생함.", SEIZURE), ("Patient without prior seizures had seizure today.", SEIZURE),
    ("항응고제 안 드신 지 3일.", ANTICOAG), ("No longer on warfarin.", ANTICOAG),
    ("No allergies warfarin 5mg daily.", ANTICOAG),       # missing punctuation
    ("삽관 필요하여 시행함.", INTUBATED), ("LOC Y, seizure N", SEIZURE),
    ("경련은 없었던 것 같음.", SEIZURE), ("항응고제 복용 안 하는지 확인 필요.", ANTICOAG),  # the writer is not sure
])
def test_ambiguous_red_flags_stay_on_and_ask(note, flag):
    r = EX.extract(note)
    assert r.red_flags == [flag]
    assert any(flag in n and "확인" in n for n in r.notes)


def test_excluded_red_flags_are_explained():
    r = EX.extract("경련 없음, 항응고제 복용 안 함.")
    assert any("위험 신호" in n and "경련 없음" in n for n in r.notes)
    r = EX.extract("도착 시 경련 없음. 이송 중 경련 발생.")
    assert r.red_flags == [SEIZURE]
    assert any("함께" in n for n in r.notes)


def test_handoff_carries_the_red_flags_the_clinician_confirmed():
    note = "72세 남성, 안면마비, 편마비. 경련 없음, 항응고제 복용 안 함, 삽관 불필요." + KO
    r = EX.extract(note)
    values = {k: f.value for k, f in r.fields.items()}
    text = sbar(build_case("T-1", "O1", values, note, r.red_flags), "의뢰 병원")
    assert "주의" not in text and "경련" not in text
    text = sbar(build_case("T-2", "O1", values, note, [ANTICOAG]), "의뢰 병원")  # added by the clinician
    assert "주의: 항응고제 복용" in text
    assert {SEIZURE, INTUBATED, ANTICOAG, PREGNANT} <= set(RED_FLAG_LABELS)


# ---- pathway ---------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "55yo male, vitals stable, headache.", "48yo male, non-traumatic back pain.",
    "48yo male, atraumatic knee swelling.", "50yo male, heat stroke, temp 41.",
    "45yo female, heartburn after meals.", "60yo male, burning sensation on urination.",
    "62yo male, NSTEMI, troponin elevated.", "50yo male, sharp stabbing pain in the back.",
    "55yo male, cirrhosis Child-Pugh C, confusion.", "72yo male, childhood asthma, dyspnea.",
    "60세 남성, 환자상태 안정적, 두통.", "60세 남성, 30분만에 의식 회복.", "60세 여성, 30 분만에 의식 회복.",
    "60세 남성, 보호자와 화상통화 후 내원, 복통.", "60세 남성, 보호자 전화상 동의, 복통.",
    "60세 남성, 혈압 추락 우려, 복통.", "60세 남성, 영양수액 투여 중 어지럼.",
    "72세 남성, 소아마비 후유증, 어지럼.", "60세 남성, 두통. 뇌졸중 의심되지 않음.",
    "60세 남성, 두통, 뇌졸중은 아닌 것으로 판단.", "60세 남성, 두통. 뇌졸중 가족력.",
    "72세 남성, 과거력: 고혈압, 뇌졸중. 어지럼으로 내원.", "72yo male, PMH: HTN, DM, stroke. Dizzy.",
    "72세 남성, 10년 전 뇌졸중. 어지럼.", "72yo male, stroke 5 years ago, dizzy today.",
    "60yo female, dizzy. No facial droop, arm weakness, aphasia.",
])
def test_pathway_is_not_proposed_without_current_evidence(text):
    assert value(text + (KO if "세" in text else EN), "pathway") is None


@pytest.mark.parametrize("text,pathway", [
    ("A 72 year old male with facial droop and aphasia.", "stroke"),
    ("72세 남성, 뇌졸중 배제할 수 없음, 편마비.", "stroke"),
    ("60yo male, stroke not ruled out, slurred speech.", "stroke"),
    ("26yo male, stabbed in the chest.", "trauma"),
    ("40세 남성, 흉부자상.", "trauma"),
    ("60세 남성, 5m 높이에서 추락.", "trauma"),
    ("60yo female, multiple burns to face.", "burn"),
    ("50세 여성, 전신화상.", "burn"),
    ("33세 여성, 임신 38주, 분만 임박.", "obstetric"),
    ("55yo male, massive GI bleeding.", "gi_bleed"),
    ("58세 남성, 현병력: 흉통 2시간.", "stemi"),
    ("58세 남성, 흉통, 호전 없음.", "stemi"),
    ("고혈압 과거력 있는 58세 남성, 흉통.", "stemi"),
    ("60yo female, chest pain. No facial droop, arm weakness, or aphasia.", "stemi"),
    ("60yo female, chest pain. No facial droop, arm weakness, aphasia.", "stemi"),
])
def test_pathway_with_current_evidence_is_still_proposed(text, pathway):
    assert value(text + (KO if "세" in text else EN), "pathway") == pathway


def test_minor_evidence_for_another_pathway_is_shown():
    r = EX.extract("55yo male, car crash, chest pain, ST elevation." + EN)
    assert r.fields["pathway"].value == "stemi"
    assert any("중증 외상" in n for n in r.notes)


# ---- numbers ---------------------------------------------------------------

@pytest.mark.parametrize("text,name", [
    ("RR 180", "rr"), ("GCS 155", "gcs"), ("Pre-KTAS 22", "ktas"), ("HR 1200", "hr"), ("SpO2 1000", "spo2"),
    ("BP 1200/80", "sbp"), ("BP 120/800", "dbp"),
])
def test_overlong_numbers_are_out_of_range_not_truncated(text, name):
    f = EX.extract(f"60yo male. {text}.").fields[name]
    assert f.status == "invalid" and f.evidence in text


@pytest.mark.parametrize("text,name", [
    ("Pre-KTAS 2-3", "ktas"), ("Pre-KTAS 2~3", "ktas"), ("KTAS 3에서 2로 상향", "ktas"), ("KTAS 3 → 2", "ktas"),
    ("HR 110-120", "hr"), ("맥박 110~120", "hr"), ("SpO2 88-92%", "spo2"), ("SpO2 88% → 96%", "spo2"),
    ("RR 18-20", "rr"), ("GCS 15→13", "gcs"), ("GCS 4/5/6", "gcs"), ("GCS 3+4+5", "gcs"),
    ("혈압 80/50 → 120/80", "sbp"), ("PR 180 ms", "hr"), ("SpO2 97.5%", "spo2"),
    ("초기 혈압 80/50, 수액 후 혈압 120/80", "sbp"), ("HR 60, 악화 후 HR 130", "hr"),
])
def test_ranges_and_changing_values_are_left_to_the_clinician(text, name):
    f = EX.extract(f"60yo male. {text}.").fields[name]
    assert f.value is None and f.status != "extracted"


@pytest.mark.parametrize("text,name,expected", [
    ("GCS 13/15", "gcs", 13), ("HR 92/min", "hr", 92), ("SpO2 96% on RA", "spo2", 96), ("Pre-KTAS: 2", "ktas", 2),
    ("HR 92 - regular", "hr", 92), ("BP 120/80. HR 88. BP 120/80", "sbp", 120),
])
def test_ordinary_numbers_are_still_read(text, name, expected):
    assert value(f"60yo male. {text}.", name) == expected


@pytest.mark.parametrize("text,minutes", [
    ("발병 2시간 30분 전", 150), ("발병 2시간30분 전", 150), ("발병 1시간 반 전", 90), ("발병 1.5시간 전", 90),
    ("Onset 1 hour 30 min ago", 90), ("Onset 1h30m ago", 90), ("LKW 2 hours and 15 minutes ago", 135),
    ("Onset 2 h", 120), ("최종정상 35분 전", 35), ("발병 90분 전", 90),
    # a duration, a bound, another reference point, or two different times: ask
    ("경련 발생 5분간 지속", None), ("발병 3시간 이내", None), ("발병 2~3시간 전", None),
    ("Onset 20 min prior to arrival", None), ("Onset 30 min after surgery", None),
    ("Onset 30 min ago, LKW 5 hours ago", None), ("unwitnessed, onset 30 min ago", None),
])
def test_onset_time(text, minutes):
    assert value(f"72yo male, facial droop. {text}.", "onset_min") == minutes


# ---- whose age, whose sex --------------------------------------------------

@pytest.mark.parametrize("text,age,sex", [
    ("보호자 35세 딸 동반. 환자 72세.", 72, None),
    ("35세 딸이 신고한 72세 남성.", 72, "male"),
    ("72세 남성, 아들(45세)이 신고.", 72, "male"),
    ("72세 남성 보호자 동반.", 72, "male"),
    ("58세 남성, 여자 보호자 동반.", 58, "male"),
    ("58yo male brought by a woman bystander.", 58, "male"),
    ("26yo female assaulted by a man.", 26, "female"),
    ("환자 72세, 여자친구가 신고.", 72, None),
    ("34세 산모, 남아 분만 후 출혈.", 34, None),
    ("30yo delivered a healthy boy.", 30, None),
    ("60세, 통증이 남아 있음.", 60, None),
    ("60세, 강남성모병원에서 전원 문의.", 60, None),
    ("60세, 임상시험 참여자.", 60, None),
    ("60세, 천안(충남)에서 전원.", 60, None),
    ("72세, 50세 때 수술.", None, None),              # two ages, nothing says which is the patient's
    ("보호자 35세 딸 동반.", None, None),
    ("11개월, 3세 형과 함께 내원한 남아.", None, None), ("A형 35세 남성.", 35, "male"),
    ("70-75세 남성.", None, "male"),
    ("1.5세 남아.", None, "male"),
    ("72yo male with 10 yr history of HTN.", 72, "male"),
    ("남성 58세.", 58, "male"), ("Female, 44yo.", 44, "female"), ("72세(남).", 72, "male"),
    ("11개월 남아.", None, "male"), ("9yo girl.", 9, "female"),
])
def test_age_and_sex_belong_to_the_patient(text, age, sex):
    assert (value(text, "age"), value(text, "sex")) == (age, sex)


def test_pregnancy_in_a_male_patient_is_asked():
    r = EX.extract("남성, 임신 35주, 양수 흐름." + KO)
    assert r.fields["sex"].value is None and not r.can_proceed
    assert any("임신" in n and "성별" in n for n in r.notes)


# ---- context rules on their own --------------------------------------------

@pytest.mark.parametrize("text,kw,context", [
    ("뇌졸중 배제됨", "뇌졸중", NEGATED), ("뇌졸중 배제 못함", "뇌졸중", CURRENT),
    ("흉통 및 호흡곤란 없음", "흉통", NEGATED), ("흉통, 호흡곤란 모두 없음", "흉통", NEGATED),
    ("흉통, 호흡곤란 없음", "흉통", UNCLEAR), ("흉통, 맥박 없음", "흉통", CURRENT),
    ("흉통 호소하지 않음", "흉통", NEGATED), ("흉통 변화 없음", "흉통", CURRENT),
    ("과거력 없음, 흉통", "흉통", CURRENT), ("과거력: 협심증, 흉통", "흉통", HISTORY),
    ("기저질환 고혈압, 1시간 전부터 흉통", "흉통", CURRENT), ("2개월 전부터 흉통", "흉통", CURRENT),
    ("no chest pain", "chest pain", NEGATED), ("no change in chest pain", "chest pain", CURRENT),
    ("chest pain denied", "chest pain", NEGATED), ("hx of htn, chest pain", "chest pain", UNCLEAR),
    ("prior to arrival had chest pain", "chest pain", CURRENT), ("prior chest pain", "chest pain", HISTORY),
    ("father had stroke", "stroke", HISTORY), ("old stroke", "stroke", HISTORY),
    # a denial the writer is not sure of
    ("경련은 없었던 것 같음", "경련", UNCLEAR), ("경련 없는 듯", "경련", UNCLEAR), ("경련 없는지 확인 필요", "경련", UNCLEAR),
    ("경련 없다고 단정하기 어려움", "경련", UNCLEAR), ("경련 없는 것으로 보임", "경련", UNCLEAR), ("경련 없음?", "경련", UNCLEAR),
    ("경련 및 구토 없는 것 같음", "경련", UNCLEAR), ("임신 아닐 수도 있음", "임신", UNCLEAR),
    ("항응고제 복용 안 하는 것 같음", "항응고제", UNCLEAR), ("probably no seizure", "seizure", UNCLEAR),
    ("no seizure?", "seizure", UNCLEAR), ("likely stroke, no seizure", "seizure", NEGATED),
    ("경련 없었다고 함", "경련", NEGATED), ("경련 없음, 뇌졸중 추정", "경련", NEGATED), ("경련 없음 확인됨", "경련", NEGATED),
])
def test_keyword_context(text, kw, context):
    (start, end), = find_keyword(text, kw)
    assert keyword_context(text, start, end) == context
