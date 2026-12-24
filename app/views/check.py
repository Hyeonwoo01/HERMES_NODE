"""점검 홈 — is everything working right now? Opening the page runs the real code on the built-in examples."""

import json
import logging
from pathlib import Path

import streamlit as st

from common import esc, llm_extractor, now_kst
from layout import title
from synapse_h.capabilities import required_capabilities
from synapse_h.fhir import case_bundle, kr_core_bundle, schema_issues, validate_bundle
from synapse_h.intake import RuleBasedExtractor
from synapse_h.intake_eval import load_notes, score
from synapse_h.optimizer import rank_destinations
from synapse_h.readiness import STALE_THRESHOLD_MIN
from synapse_h.twin import TwinParams, simulate

ss = st.session_state
SAVED_TWIN = Path(__file__).resolve().parents[2] / "results" / "twin_baseline.json"
STATES = {"ok": "정상", "warn": "살펴보기", "bad": "고장", "off": "꺼짐"}
SOURCES = {"synthetic": "가상 지역", "sample": "공공데이터 형식의 가상 응답", "live": "공공데이터 실시간"}


def rank_examples():
    """The example patients of the multi-patient page on the hospital list in use, which may have other origins."""
    elsewhere = next(iter(ss.origins.values()))
    return [rank_destinations(c, ss.network, ss.origins.get(c.origin_id, elsewhere)) for c in ss.concurrent]


# Each check returns (state, what it found).
def reading():
    s = score(RuleBasedExtractor(), load_notes())
    return ("bad" if s["unsafe"] else "ok",
            f"예시 메모 {s['notes']}건을 읽어 틀린 값 {s['unsafe']}개, 비워 둔 값 {s['missed']}개")


def ranking():
    recs = rank_examples()
    unfit = [o.hospital.name for r in recs for o in r.options if o.hospital.beds_available < 1
             or required_capabilities(r.case.pathway, r.case.age) - o.hospital.capabilities - o.hospital.unverified]
    if unfit:
        return "bad", f"조건에 맞지 않는 병원을 추천함: {', '.join(sorted(set(unfit)))}"
    found = sum(bool(r.options) for r in recs)
    return "ok" if found == len(recs) else "warn", f"예시 환자 {len(recs)}명 가운데 {found}명에게 병원을 찾음"


def hospitals():
    old = sum(h.feed_age_min > STALE_THRESHOLD_MIN for h in ss.network)
    return ("warn" if old else "ok",
            f"{SOURCES[ss.data_source]}, 병원 {len(ss.network)}곳. "
            + (f"{old}곳은 정보가 {STALE_THRESHOLD_MIN:.0f}분 넘게 지나 낮춰 계산함" if old else "모두 최신"))


def documents():
    problems, made = [], 0
    for r in rank_examples():
        h = r.options[0].hospital if r.options else None
        r5, kr = case_bundle(r.case, h), kr_core_bundle(r.case, h)
        problems += validate_bundle(r5) + schema_issues(r5) + validate_bundle(kr)
        made += 2
    return "bad" if problems else "ok", f"예시 문서 {made}건을 만들어 점검, 오류 {len(problems)}개"


def records():
    n, store = len(ss.audit.events), ss.audit.store
    if store is None:
        return "off", f"기록 {n}건. 공개 데모라서 이 브라우저를 닫으면 사라짐"
    problems = store.verify()
    return ("bad", f"기록 파일이 훼손됨: {problems[0]}") if problems else ("ok", f"기록 {n}건, 고친 흔적 없음")


def llm():
    return ("off", "키가 없어 규칙 방식만 사용") if llm_extractor() is None else ("ok", "키가 있어 선택해서 쓸 수 있음")


def twin():
    simulate(TwinParams(n_episodes=500))
    saved = json.loads(SAVED_TWIN.read_text(encoding="utf-8"))["replicates"]
    gain = sum(r["first_accept"] for r in saved) / len(saved) * 100
    return "ok", f"환자 500명으로 돌려 봄. 저장된 결과는 첫 통화 수용 {gain:+.1f}%p"


def run(check):
    try:
        return check()
    except Exception as e:  # a crash is what this page is here to show
        logging.getLogger(__name__).exception("self-check %s failed", check.__name__)
        return "bad", f"실행하다 멈춤 ({type(e).__name__}). 자세한 내용은 앱 로그에 있음"


CHECKS = [
    ("메모 읽기", reading, "orchestrator.py", "추천 과정 보기"),
    ("병원 추천", ranking, "allocation.py", "여러 환자 배정 보기"),
    ("병원 정보", hospitals, "live_data.py", "병원 목록 보기"),
    ("표준 문서 (FHIR)", documents, "orchestrator.py", "추천 과정 보기"),
    ("기록 저장", records, "audit.py", "감사 기록 보기"),
    ("LLM 읽기", llm, "orchestrator.py", "추천 과정 보기"),
    ("시뮬레이션", twin, "twin.py", "시뮬레이션 보기"),
]
results = [run(check) for _, check, _, _ in CHECKS]
bad, warn = (sum(state == s for state, _ in results) for s in ("bad", "warn"))
title(f"고장 난 곳이 {bad}개 있습니다" if bad else f"잘 작동합니다. {warn}개만 살펴보세요" if warn else "모두 잘 작동합니다")
for i, ((name, _, page, link), (state, found)) in enumerate(zip(CHECKS, results)):
    with st.container(key=f"check{i}"):
        c = st.columns([2.1, 1.3, 5.6, 2.4], vertical_alignment="center")
        c[0].markdown(f"**{name}**")
        c[1].markdown(f'<span class="t-state {state}">{STATES[state]}</span>', unsafe_allow_html=True)
        c[2].markdown(f"<p>{esc(found)}</p>", unsafe_allow_html=True)
        c[3].page_link(f"views/{page}", label=link)
with st.container(horizontal=True, vertical_alignment="center"):
    st.button("다시 점검")
    st.caption(f"{now_kst():%H:%M}에 점검한 결과입니다", width="content")
