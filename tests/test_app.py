"""Both apps run end to end in Streamlit's test harness: every page opens, and what the clinician does reaches the
handoff, the audit log and the other pages."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from synapse_h.auth import hash_password
from synapse_h.fhir import case_bundle
from synapse_h.intake import FIELD_LABELS

ROOT = Path(__file__).resolve().parents[1]
WEB, MOBILE = ROOT / "app" / "streamlit_app.py", ROOT / "application_mobile.py"
VIEWS = sorted(p.name for p in (ROOT / "app" / "views").glob("*.py"))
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


def login(at: AppTest, username: str, password: str) -> AppTest:
    at.text_input[0].set_value(username)
    at.text_input[1].set_value(password)
    return press(at, "로그인")


@pytest.mark.parametrize("view", VIEWS)
def test_every_page_opens(view):
    open_page(start(WEB), view)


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
