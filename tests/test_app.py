"""Both apps run end to end in Streamlit's test harness: every page opens, and what the clinician does reaches the
handoff, the audit log and the other pages."""

import re
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import pytest
import streamlit as st
from streamlit import config
from streamlit.testing.v1 import AppTest

import common
from layout import MENU
from synapse_h.auth import hash_password
from synapse_h.data import SCENARIOS
from synapse_h.fhir import case_bundle
from synapse_h.intake import FIELD_LABELS, RuleBasedExtractor
from synapse_h.models import KST
from synapse_h.optimizer import Weights, rank_destinations

ROOT = Path(__file__).resolve().parents[1]
WEB, MOBILE = ROOT / "app" / "streamlit_app.py", ROOT / "application_mobile.py"
VIEWS = sorted(p.name for p in (ROOT / "app" / "views").glob("*.py"))
CHECK_PAGES = {file: name for links in MENU.values() for file, name in links}
NOTE = ("72세 남성, 갑자기 안면마비와 편마비. 경련 없음, 항응고제 복용 안 함. 혈압 160/90, 맥박 92, "
        "산소포화도 96%, 호흡수 18, GCS 13. Pre-KTAS 2. 발생 43분 전.")


@pytest.fixture(autouse=True)
def fresh_server():
    """Accounts and the audit store are shared by every session of a running server; start each test without them."""
    st.cache_resource.clear()
    yield
    st.cache_resource.clear()


def start(app, **secrets) -> AppTest:
    at = AppTest.from_file(str(app), default_timeout=60)
    for key, value in secrets.items():
        at.secrets[key] = value
    return ok(at.run())


def ok(at: AppTest) -> AppTest:
    assert not at.exception, at.exception[0].message
    return at


def open_page(at: AppTest, view: str) -> AppTest:
    return ok(at.switch_page(f"views/{view}").run())


def press(at: AppTest, label: str) -> AppTest:
    return ok(next(b for b in at.button if label in b.label).click().run())


def labels(at: AppTest) -> str:
    return " / ".join(b.label for b in at.button)


def text(at: AppTest) -> str:
    return "\n".join(e.value for kind in (at.markdown, at.info, at.warning, at.error, at.success, at.caption, at.code)
                     for e in kind)


def title(at: AppTest) -> str:
    """The page's own title, without the tags inside it."""
    found = next(m for e in at.markdown if (m := re.search(r'<h1 class="t-title[^>]*>(.*?)</h1>', e.value)))
    return re.sub(r"<br>", " ", found[1]).replace('<span class="keep">', "").replace("</span>", "")


def field(widgets, name: str):
    """The mobile form's input for one field; the label may go on with where the value came from."""
    return next(w for w in widgets if w.label.split(" · ")[0] == FIELD_LABELS[name])


def web_case(at: AppTest, note: str = "", red_flags: list[str] | None = None) -> AppTest:
    """Capture and confirm one case; ends on the ranked list."""
    if at.session_state["orch"]["stage"] != "capture":
        press(at, "새 케이스")
    if note:
        at.text_area[0].set_value(note)
    press(at, "구조화 추출")
    if red_flags is not None:
        at.pills(key="red_flags").set_value(red_flags)
    next(c for c in at.checkbox if "대조해 확인" in c.label).check()
    press(at, "확인 및 매칭")
    assert at.session_state["orch"]["stage"] == "decide", text(at)
    return at


def read_note(at: AppTest, note: str = NOTE) -> AppTest:
    """Put a note in on the user page; ends on the form with what was read."""
    at.text_area[0].set_value(note)
    return press(at, "메모 읽기")


def to_calls(at: AppTest, note: str = NOTE) -> AppTest:
    """Read a note on the user page and confirm it; ends on the call list."""
    press(read_note(at, note), "확인했습니다")
    assert at.session_state["flow"]["stage"] == "calls", text(at)
    return at


def input_of(at: AppTest, name: str):
    """The user page's input for one field."""
    key = f"{name}_{at.session_state['flow']['draft']}"
    return next(w for w in [*at.number_input, *at.selectbox] if w.key == key)


def refuse(at: AppTest, reason: str = "가용 병상 없음") -> AppTest:
    press(at, "이 병원에 전화하기")
    next(p for p in at.pills if "거절했다면" in p.label).set_value(reason)
    return press(ok(at.run()), "거절했습니다")


def login(at: AppTest, username: str, password: str) -> AppTest:
    at.text_input[0].set_value(username)
    at.text_input[1].set_value(password)
    return press(at, "로그인")


@pytest.mark.parametrize("view", VIEWS)
def test_every_page_opens(view):
    at = open_page(start(WEB), view)
    if view in CHECK_PAGES and view != "check.py":  # the check home is titled with its answer
        assert title(at) == CHECK_PAGES[view]
    assert 'href="./' not in text(at)  # a plain link reloads the app and drops the patient in progress


def test_every_page_but_the_nurses_is_in_the_check_menu():
    assert sorted([*CHECK_PAGES, "transfer.py"]) == VIEWS


# ---------------------------------------------------------------------------
# User page
# ---------------------------------------------------------------------------
def test_the_app_opens_on_the_nurses_page_without_a_side_menu():
    at = start(WEB)
    assert "어느 병원에 먼저 전화할지" in title(at) and "시연용입니다" in text(at)
    assert len(at.sidebar) == 0
    assert len(open_page(at, "check.py").sidebar) > 0


def test_user_page_from_note_to_accepted_transfer():
    at = read_note(start(WEB))
    flags = next(p for p in at.pills if "위험 신호" in p.label)
    assert flags.value == [] and "경련 없음" in text(at)  # denied in the note, and the reason is on the screen
    flags.set_value(["경련"])
    press(at, "확인했습니다")
    assert title(at).endswith("부터 전화해 보세요")
    press(at, "이 병원에 전화하기")
    assert "주의: 경련" in at.code[0].value and "GCS 13" in at.code[0].value
    press(at, "받기로 했습니다")
    assert title(at).endswith("환자를 받기로 했습니다") and "수용 병원:" in at.code[0].value
    case = at.session_state["flow"]["case"]
    assert [e["event"] for e in at.session_state["audit"].events] == ["case_opened", "recommendation", "select",
                                                                      "contact_outcome"]
    assert case.case_id in str(open_page(at, "command.py").dataframe[-1].value)
    press(open_page(at, "transfer.py"), "새 환자 시작")
    assert at.text_area[0].value == "" and "case" not in at.session_state["flow"]
    assert to_calls(at).session_state["flow"]["case"].case_id != case.case_id


def test_user_page_offers_the_next_hospital_after_a_refusal():
    at = to_calls(start(WEB))
    first = title(at).removesuffix("부터 전화해 보세요")
    press(at, "이 병원에 전화하기")
    assert next(b for b in at.button if "거절했습니다" in b.label).disabled  # until a reason is chosen
    press(at, "전화하지 않고 목록으로")
    assert not at.session_state["flow"]["log"]
    refuse(at)
    assert title(at).startswith("다음은 ") and first not in title(at)
    assert "거절, 가용 병상 없음" in text(at)
    while "이 병원에 전화하기" in labels(at):
        refuse(at)
    assert title(at) == "지금 조건으로 받을 수 있는 병원이 없습니다" and "상황실 지정 요청 자료" in labels(at)


def test_user_page_asks_why_when_another_hospital_is_called_first():
    at = to_calls(start(WEB))
    press(at, "여기에 먼저 전화")
    call = next(b.key for b in at.button if (b.key or "").startswith("go_"))
    assert at.button(key=call).disabled  # until a reason is chosen
    next(p for p in at.pills if "먼저 전화하는 이유" in p.label).set_value("임상적 판단")
    ok(at.run())
    ok(at.button(key=call).click().run())
    choice = at.session_state["audit"].events[-1]
    assert (choice["event"], choice["recommended_rank"], choice["override_reason"]) == ("override", 2, "임상적 판단")


def test_user_page_without_a_hospital_leads_to_medical_control_and_back():
    at = to_calls(start(WEB), next(s["note"] for s in SCENARIOS if s["id"] == "burn"))
    assert title(at) == "지금 조건으로 받을 수 있는 병원이 없습니다" and "이 병원에 전화하기" not in labels(at)
    press(at, "의료지도에 연락하기")
    assert title(at) == "의료지도에 연락해 주세요"
    assert '<li class="now" aria-current=step>전화 순서' in text(at)  # nothing is settled yet
    assert [t["status"] for t in at.session_state["transfers"]] == ["에스컬레이션"]
    press(at, "전화 순서로 돌아가기")
    press(at, "의료지도에 연락하기")
    assert len(at.session_state["transfers"]) == 1  # one line per patient on the regional board
    assert open_page(at, "command.py")


def test_user_page_does_not_go_on_with_values_missing():
    at = read_note(start(WEB), "72세 남성, 갑자기 안면마비와 편마비. 혈압 160/90. Pre-KTAS 2. 발생 43분 전.")
    assert "2개는 직접 채워야 합니다" in title(at)
    assert "입력 필요" in input_of(at, "hr").label and "입력 필요" in input_of(at, "spo2").label
    press(at, "확인했습니다")
    assert at.session_state["flow"]["stage"] == "check" and "필수 항목 누락: 맥박" in text(at)
    input_of(at, "hr").set_value(92)
    input_of(at, "spo2").set_value(96)
    assert title(press(at, "확인했습니다")).endswith("부터 전화해 보세요")


def test_user_page_without_a_note():
    at = press(start(WEB), "메모 읽기")
    assert at.session_state["flow"]["stage"] == "note" and "메모를 넣거나" in text(at)
    press(at, "메모 없이 직접 입력")
    for name, value in {"pathway": "stroke", "ktas": 2, "age": 72, "sex": "male", "onset_min": 43, "sbp": 160,
                        "hr": 92, "spo2": 96}.items():
        input_of(at, name).set_value(value)
    assert title(press(at, "확인했습니다")).endswith("부터 전화해 보세요")


def test_user_page_keeps_the_note_and_the_example_origin_on_the_way_back():
    at = start(WEB)
    at.pills(key="example").set_value("trauma")
    ok(at.run())
    example = next(s for s in SCENARIOS if s["id"] == "trauma")
    assert at.text_area[0].value == example["note"] and at.selectbox[0].value == example["origin"]
    press(press(at, "메모 읽기"), "처음으로")
    assert at.text_area[0].value == example["note"] and at.selectbox[0].value == example["origin"]
    at.text_area[0].set_value("72세 남성, 아직 쓰는 중")
    open_page(open_page(ok(at.run()), "check.py"), "transfer.py")  # a look at the check area
    assert at.text_area[0].value == "72세 남성, 아직 쓰는 중" and at.selectbox[0].value == example["origin"]


def test_the_next_patient_leaves_from_the_same_hospital():
    at = start(WEB)
    at.selectbox[0].set_value("O3")
    press(press(to_calls(ok(at.run())), "닫고 새로 시작"), "메모 읽기")
    assert at.text_area[0].value == "" and at.selectbox[0].value == "O3"


def test_correcting_a_value_keeps_the_same_case_and_its_calls():
    at = refuse(to_calls(start(WEB)))
    case = at.session_state["flow"]["case"]
    case.confirmed_at -= timedelta(minutes=20)
    press(ok(at.run()), "환자 정보 고치기")
    assert (input_of(at, "age").value, input_of(at, "gcs").value) == (72, 13)
    assert input_of(at, "onset_min").value == 63  # the 20 minutes on the phone count
    input_of(at, "gcs").set_value(9)
    press(at, "확인했습니다")
    fixed = at.session_state["flow"]["case"]
    assert (fixed.case_id, fixed.gcs, round(fixed.minutes_since_onset())) == (case.case_id, 9, 63)
    assert title(at).startswith("다음은 ") and "거절, 가용 병상 없음" in text(at)
    assert at.session_state["audit"].metrics()["cases"] == 1


def test_experiment_settings_do_not_reach_the_user_page():
    at = start(WEB)
    at.session_state["weights"], at.session_state["mode"] = Weights(1, 0, 0, 0, 0), "shadow"
    at.session_state["clock"] = time(3, 0)
    to_calls(at)
    case, network = at.session_state["flow"]["case"], at.session_state["network"]
    origin = at.session_state["origins"][case.origin_id]
    best = rank_destinations(case, network, origin, Weights(), datetime.now(KST).hour).options[0].hospital
    nearest = rank_destinations(case, network, origin, Weights(1, 0, 0, 0, 0), 3).options[0].hospital
    assert best.id != nearest.id and title(at) == f"{best.name}부터 전화해 보세요"


def test_settings_take_every_change_and_survive_the_user_page():
    at = open_page(start(WEB), "allocation.py")
    for mode, travel in (("shadow", 1.5), ("visible", 0.5), ("shadow", 1.8)):  # one change right after another
        at.radio[0].set_value(mode)
        next(s for s in at.slider if s.label == "이동 시간").set_value(travel)
        ok(at.run())
        assert (at.session_state["mode"], at.session_state["weights"].travel) == (mode, travel)
    open_page(open_page(at, "transfer.py"), "allocation.py")
    assert at.radio[0].value == "shadow" and "바꾼 중요도" in text(at)
    press(at, "기본값으로")
    assert at.session_state["weights"] == Weights() and "기본 중요도" in text(at)


def test_usability_code_from_the_settings_marks_the_patients_that_follow():
    at = open_page(start(WEB), "check.py")
    for code in ("P02", "P03"):
        next(t for t in at.text_input if "참여자 코드" in t.label).set_value(code)
        ok(at.run())
    next(t for t in at.text_input if "시나리오" in t.label).set_value("2")
    to_calls(open_page(ok(at.run()), "transfer.py"))
    opened = at.session_state["audit"].events[0]
    assert (opened["study_participant"], opened["study_scenario"]) == ("P03", "2")


def test_switching_the_hospital_list_starts_the_user_page_over():
    at = press(to_calls(start(WEB)), "이 병원에 전화하기")  # a call in progress to a hospital on the old list
    press(open_page(at, "live_data.py"), "샘플 응답으로")
    press(at, "이 병원 목록으로")
    open_page(at, "transfer.py")
    assert at.session_state["flow"]["stage"] == "note"
    to_calls(at)
    assert at.session_state["flow"]["case"].origin_id in at.session_state["origins"]
    at.session_state["network_loaded_at"] -= timedelta(minutes=30)
    assert "불러온 지 30분" in text(ok(at.run()))


# ---------------------------------------------------------------------------
# Check area
# ---------------------------------------------------------------------------
def states(at: AppTest) -> list[str]:
    return [m[1] for e in at.markdown if (m := re.search(r'class="t-state \w+">(.+?)<', e.value))]


def test_check_home_says_what_works():
    at = open_page(start(WEB), "check.py")
    assert title(at) == "잘 작동합니다. 1개만 살펴보세요"  # two hospitals in the synthetic region report late
    assert states(at) == ["정상", "정상", "살펴보기", "정상", "꺼짐", "꺼짐", "정상"]
    for h in at.session_state["network"]:
        h.feed_age_min = 1
    assert title(press(at, "다시 점검")) == "모두 잘 작동합니다"
    for h in at.session_state["network"]:  # most real hospitals do not report these beds: a candidate, confirmed by phone
        h.capabilities, h.unverified = h.capabilities - {"neuro_ICU"}, frozenset({"neuro_ICU"})
    assert title(press(at, "다시 점검")) == "모두 잘 작동합니다"


def test_check_home_reports_what_is_broken(monkeypatch):
    def crash(*args, **kwargs):
        raise RuntimeError("no simulation today")
    monkeypatch.setattr("synapse_h.twin.simulate", crash)
    monkeypatch.setattr("synapse_h.optimizer.eligibility", lambda *args, **kwargs: None)  # lets every hospital in
    at = open_page(start(WEB), "check.py")
    assert title(at) == "고장 난 곳이 2개 있습니다"
    assert "조건에 맞지 않는 병원을 추천함" in text(at) and "실행하다 멈춤 (RuntimeError)" in text(at)
    assert "no simulation today" not in text(at)  # the details stay in the log


# ---------------------------------------------------------------------------
# Detail pages
# ---------------------------------------------------------------------------

def test_web_handoff_carries_what_the_clinician_confirmed():
    at = open_page(start(WEB), "orchestrator.py")
    at.text_area[0].set_value(NOTE)
    press(at, "구조화 추출")
    assert at.pills(key="red_flags").value == []  # both were denied in the note
    assert "경련 없음" in text(at) and "항응고제 복용 안 함" in text(at)  # and the reason is on the screen
    at.pills(key="red_flags").set_value(["임신", "경련"])
    next(c for c in at.checkbox if "대조해 확인" in c.label).check()
    press(at, "확인 및 매칭")
    press(at, "SELECT")
    assert "주의: 임신, 경련" in at.code[0].value or "주의: 경련, 임신" in at.code[0].value
    press(at, "수용 (Accepted)")
    case = at.session_state["orch"]["case"]
    condition = next(e["resource"] for e in case_bundle(case)["entry"] if e["resource"]["resourceType"] == "Condition")
    assert "경련" in condition["note"][0]["text"]
    assert open_page(at, "command.py") and case.case_id in str(at.dataframe[-1].value)


def test_onset_moves_on_while_calls_are_made():
    at = web_case(open_page(start(WEB), "orchestrator.py"))
    case = at.session_state["orch"]["case"]
    case.confirmed_at -= timedelta(minutes=60)
    ok(at.run())
    assert "onset 103 min ago" in text(at)
    press(at, "SELECT")
    assert "발병/최종정상 후 103분" in at.code[0].value


def test_running_out_of_hospitals_is_reported_as_refusals():
    at = web_case(open_page(start(WEB), "orchestrator.py"))
    while any(b.label == "SELECT" for b in at.button):
        press(at, "SELECT")
        press(at, "거절 (Refused)")
    assert "수용을 거절해 지역에 남은 후보가 없음" in text(at)
    assert "갖춘 병원이 지역 네트워크에 없" not in text(at)
    press(at, "상황실 지정 요청 자료")
    assert "적합 병원이 모두 거절함" in at.code[0].value


def test_command_page_after_switching_the_hospital_list():
    at = open_page(start(WEB), "live_data.py")
    press(at, "샘플 응답으로")
    press(at, "이 병원 목록으로")
    web_case(open_page(at, "orchestrator.py"))
    press(at, "SELECT")
    press(at, "수용 (Accepted)")
    press(open_page(at, "live_data.py"), "합성 네트워크로 되돌리기")
    open_page(at, "command.py")
    assert at.session_state["transfers"] == []


def test_a_loaded_list_expires_while_the_page_stays_open():
    at = open_page(start(WEB), "live_data.py")
    press(at, "샘플 응답으로")
    press(at, "이 병원 목록으로")
    web_case(open_page(at, "orchestrator.py"))
    assert "SELECT" in labels(at)
    past = timedelta(minutes=61)
    for h in at.session_state["network"]:
        h.updated_at = (datetime.fromisoformat(h.updated_at) - past).isoformat() if h.updated_at else ""
    at.session_state["network_loaded_at"] = datetime.now(timezone.utc) - past
    ok(at.run())
    assert "SELECT" not in labels(at) and "불러온 지 61분" in text(at)
    assert [e["event"] for e in at.session_state["audit"].events].count("recommendation") == 2  # the change is logged


def test_mobile_shows_every_value_it_hands_over():
    at = start(MOBILE)
    at.text_area[0].set_value(NOTE.replace("GCS 13", "GCS 15→13"))
    press(at, "정보 추출")
    inputs = {name: field(at.number_input, name) for name in ("dbp", "rr", "gcs")}
    assert (inputs["dbp"].value, inputs["rr"].value, inputs["gcs"].value) == (90, 18, None)
    assert "GCS: 범위나 변화한 값" in text(at)  # why it is empty
    inputs["gcs"].set_value(13)
    flags = next(p for p in at.pills if "위험 신호" in p.label)
    assert flags.value == []
    flags.set_value(["항응고제 복용"])
    press(at, "원문과 맞습니다")
    press(at, "선택 · 통화 결과 기록")
    assert "주의: 항응고제 복용" in at.code[0].value and "GCS 13" in at.code[0].value
    press(at, "수용했어요")
    assert at.session_state["m"]["outcome"] == "accepted"


def test_mobile_form_without_a_note():
    at = start(MOBILE)
    for name, value in {"age": 72, "onset_min": 43, "sbp": 160, "hr": 92, "spo2": 96}.items():
        field(at.number_input, name).set_value(value)
    for name, value in {"sex": "male", "pathway": "stroke", "ktas": 2}.items():
        field(at.selectbox, name).set_value(value)
    next(p for p in at.pills if "위험 신호" in p.label).set_value(["경련"])
    press(at, "입력 확인")
    press(at, "선택 · 통화 결과 기록")
    assert "주의: 경련" in at.code[0].value


def test_mobile_says_why_medical_control_is_called():
    at = start(MOBILE)
    at.text_area[0].set_value(NOTE)
    press(at, "정보 추출")
    press(at, "원문과 맞습니다")
    press(at, "의료지도")  # by choice: there are hospitals on the list
    assert "사유: 사용자 판단" in text(at) and at.session_state["m"]["outcome"] == "escalated"


ACCOUNTS = {"users": {
    name: {"name": name, "role": name, "password_hash": hash_password("pw-123456", iterations=1000)}
    for name in ("viewer", "coordinator", "supervisor")}}


def test_viewer_can_look_but_not_decide():
    mobile = login(start(MOBILE, auth=ACCOUNTS), "viewer", "pw-123456")
    assert "입력 확인" not in labels(mobile)  # the form without a note
    mobile.text_area[0].set_value(NOTE)
    press(mobile, "정보 추출")
    assert "원문과 맞습니다" not in labels(mobile) and "조회 전용" in text(mobile)
    web = open_page(login(start(WEB, auth=ACCOUNTS), "viewer", "pw-123456"), "orchestrator.py")
    press(web, "구조화 추출")
    assert "확인 및 매칭" not in labels(web) and "조회 전용" in text(web)
    read_note(open_page(web, "transfer.py"))
    assert "병원 찾기" not in labels(web) and "조회 전용" in text(web)
    press(web, "viewer 로그아웃")
    assert "로그인" in labels(web) and web.session_state["current_user"] is None


def test_user_page_blocks_each_step_by_role():
    at = to_calls(login(start(WEB, auth=ACCOUNTS), "coordinator", "pw-123456"))
    coordinator = at.session_state["current_user"]
    viewer = type(coordinator)("viewer", "viewer", "viewer")
    at.session_state["current_user"] = viewer
    ok(at.run())
    assert not re.search("전화|의료지도|고치기", labels(at)) and "조회 전용" in text(at)
    at.session_state["current_user"] = coordinator
    press(ok(at.run()), "이 병원에 전화하기")
    assert at.session_state["audit"].events[-1]["user"] == "coordinator"
    at.session_state["current_user"] = viewer
    ok(at.run())
    assert "받기로 했습니다" not in labels(at) and "거절했습니다" not in labels(at)


def test_mobile_blocks_each_step_by_role():
    """The screens past confirmation check permissions themselves, whoever opened the case."""
    at = login(start(MOBILE, auth=ACCOUNTS), "coordinator", "pw-123456")
    at.text_area[0].set_value(NOTE)
    press(at, "정보 추출")
    press(at, "원문과 맞습니다")
    coordinator = at.session_state["current_user"]
    viewer = type(coordinator)("viewer", "viewer", "viewer")
    at.session_state["current_user"] = viewer
    ok(at.run())
    assert "통화 결과 기록" not in labels(at) and "의료지도" not in labels(at)
    at.session_state["current_user"] = coordinator
    press(ok(at.run()), "선택 · 통화 결과 기록")
    assert at.session_state["m_audit"].events[-1]["user"] == "coordinator"
    at.session_state["current_user"] = viewer
    ok(at.run())
    assert "수용했어요" not in labels(at) and "거절했어요" not in labels(at)


@pytest.mark.parametrize("app", [WEB, MOBILE])
def test_signing_out_leaves_no_patient_for_the_next_person(app):
    at = login(start(app, auth=ACCOUNTS), "coordinator", "pw-123456")
    at.text_area[0].set_value(NOTE)
    press(at, "메모 읽기" if app == WEB else "정보 추출")
    audit = at.session_state["audit"]
    press(at, "coordinator 로그아웃")
    login(at, "viewer", "pw-123456")
    assert at.text_area[0].value == "" and "안면마비" not in text(at)
    assert at.session_state["audit"] is audit
    assert [(e["event"], e["user"]) for e in audit.events] == [
        ("login", "coordinator"), ("logout", "coordinator"), ("login", "viewer")]


@pytest.mark.parametrize("app", [WEB, MOBILE])
def test_a_settings_file_with_a_typo_stops_the_app(app, tmp_path):
    """Read as "no accounts", it would open the app to everyone, as a supervisor."""
    path = tmp_path / "secrets.toml"
    path.write_text('[auth.users.nurse]\nrole = "coordinator', encoding="utf-8")  # the quote is never closed
    usual = config.get_option("secrets.files")
    config.set_option("secrets.files", [str(path)])
    try:
        at = AppTest.from_file(str(app), default_timeout=60).run()
    finally:
        config.set_option("secrets.files", usual)
    assert at.exception and not at.text_area and not at.button


@pytest.mark.parametrize("role, locked", [("viewer", True), ("coordinator", True), ("supervisor", False)])
def test_only_a_supervisor_changes_hospital_values(role, locked):
    at = open_page(login(start(WEB, auth=ACCOUNTS), role, "pw-123456"), "command.py")
    assert [b.disabled for b in at.button if re.search("시간 경과|피드 갱신|네트워크 초기화", b.label)] == [locked] * 3
    assert ("감독자만 바꿀 수" in text(at)) == locked
    open_page(at, "allocation.py")
    assert next(b for b in at.button if "목록 저장" in b.label).disabled == locked


@pytest.mark.parametrize("app, view, button", [(WEB, "transfer.py", "메모 읽기"), (WEB, "orchestrator.py", "구조화 추출"),
                                               (MOBILE, None, "정보 추출")])
@pytest.mark.parametrize("note, why", [(NOTE * 40, "4,000자까지"),
                                       (NOTE + " 성명: 홍길동, 900101-1234567", "주민등록번호 형식, 이름 항목")])
def test_a_note_too_long_or_with_personal_data_is_not_read(app, view, button, note, why):
    at = start(app)
    if view:
        open_page(at, view)
    at.text_area[0].set_value(note)
    press(at, button)
    assert why in text(at) and at.text_area[0].value == note  # still there to be corrected


def test_the_multi_patient_page_takes_a_limited_number():
    at = start(WEB)
    at.session_state["concurrent"] = at.session_state["concurrent"] * 7
    assert "30명까지" in text(open_page(at, "allocation.py"))


def test_llm_calls_stop_at_the_daily_limit(monkeypatch):
    class FakeLLM(RuleBasedExtractor):
        def extract(self, note):
            read = super().extract(note)
            read.source = "LLM"
            return read

    monkeypatch.setattr(common, "llm_extractor", FakeLLM)
    monkeypatch.setattr(common, "secrets", lambda: {"LLM_DAILY_LIMIT": 2})
    reads = [common.extract(NOTE, True) for _ in range(3)]
    assert [r.source for r in reads] == ["LLM", "LLM", "rule"] and "LLM 횟수" in reads[2].notes[0]
    assert common.extract(NOTE, False).source == "rule"


@pytest.mark.parametrize("app", [WEB, MOBILE])
def test_a_new_session_does_not_continue_another_patients_case(app, tmp_path):
    db = str(tmp_path / "audit.db")

    def refuse_once():
        at = start(app, AUDIT_DB_PATH=db)
        if app == WEB:
            web_case(open_page(at, "orchestrator.py"))
            press(at, "SELECT")
            press(at, "거절 (Refused)")
            return at.session_state["orch"]["case"].case_id, at.session_state["audit"]
        at.text_area[0].set_value(NOTE)
        press(at, "정보 추출")
        press(at, "원문과 맞습니다")
        press(at, "선택 · 통화 결과 기록")
        at.pills(key="refusal").set_value("가용 병상 없음")
        press(ok(at.run()), "거절했어요")
        return at.session_state["m"]["case"].case_id, at.session_state["m_audit"]

    first, _ = refuse_once()
    second, audit = refuse_once()
    assert first != second
    assert {t.case_id: len(t.contacts) for t in audit.traces()} == {first: 1, second: 1}
    audit.store.close()
