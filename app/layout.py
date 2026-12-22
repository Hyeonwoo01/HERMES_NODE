"""Frame of the web app: one page for the transfer nurse, and a check area behind a quiet link.

The user page has no side menu. Everything that shows whether the program works (the check list, the ranking in
detail, hospital data, records, the simulation) sits in the check area with its own menu and the experiment settings.
"""

from __future__ import annotations

import streamlit as st

from common import (CLAY, DUST, GRID, INK, INK2, MUTED, SIGNAL, STATUS, WHITE, auth_enabled, can, current_user,
                    demo_warning, esc)
from synapse_h.auth import ROLE_LABELS
from synapse_h.optimizer import Weights

STEPS = ["환자 정보", "내용 확인", "전화 순서", "전원 확정"]
MENU = {
    "상태": [("check.py", "점검 홈")],
    "추천": [("orchestrator.py", "추천 과정 자세히"), ("allocation.py", "여러 환자 배정"), ("command.py", "지역 상황판")],
    "데이터와 기록": [("live_data.py", "병원 목록 (공공데이터)"), ("audit.py", "감사 기록")],
    "자료": [("twin.py", "시뮬레이션"), ("business.py", "사업 모델"), ("home.py", "프로젝트 소개")],
}
MODES = {"visible": "추천을 바로 보여 주기", "shadow": "병원을 먼저 고른 뒤 보여 주기 (Shadow)"}
WEIGHTS = {"travel": "이동 시간", "confirm": "승인 대기 시간", "rejection": "거절 위험", "load": "병원 혼잡도",
           "uncertainty": "데이터 불확실성"}


def notice() -> str:
    return f'<p class="t-notice" role="note">{esc(demo_warning())}</p>'


def sign_out(label: str, **kw) -> None:
    ss = st.session_state
    if st.button(label, **kw):
        ss.audit.system_event("logout", user=ss.current_user.username)
        ss.current_user = None
        st.rerun()


# ---------------------------------------------------------------------------
# User page
# ---------------------------------------------------------------------------
def user_header(step: int) -> None:
    """Name, the way to the check area, the demo notice, and where the nurse is in the task."""
    # Streamlit keeps an emptied sidebar open after leaving the check area.
    st.html('<style>[data-testid="stSidebar"], [data-testid="stExpandSidebarButton"] {display:none}</style>')
    with st.container(horizontal=True, vertical_alignment="center", key="top"):
        st.markdown('<span class="t-brand">SYNAPSE-H</span>', unsafe_allow_html=True, width="stretch")
        if auth_enabled():
            sign_out(f"{current_user().display_name} 로그아웃", type="tertiary")
        st.page_link("views/check.py", label="점검 화면")
    st.markdown(notice(), unsafe_allow_html=True)
    st.markdown('<ol class="t-steps">' + "".join(
        f'<li class="{"done" if i < step else "now" if i == step else ""}"'
        f'{" aria-current=step" if i == step else ""}>{name}</li>'
        for i, name in enumerate(STEPS)) + "</ol>", unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Check area
# ---------------------------------------------------------------------------
def check_area() -> None:
    """Side menu with the experiment settings. A phone folds the menu away, so it also gets two links on top."""
    with st.sidebar:
        st.page_link("views/transfer.py", label="환자 전원 화면으로")
        for group, links in MENU.items():
            st.markdown(f'<p class="t-group">{group}</p>', unsafe_allow_html=True)
            for page, name in links:
                st.page_link(f"views/{page}", label=name)
        st.markdown('<p class="t-group">설정</p>', unsafe_allow_html=True)
        with st.expander("실험 설정 바꾸기"):
            settings()
        if auth_enabled():
            u = current_user()
            st.markdown(f'<p class="t-group">{esc(u.display_name)} ({ROLE_LABELS.get(u.role, u.role)})</p>',
                        unsafe_allow_html=True)
            sign_out("로그아웃", width="stretch")
    with st.container(horizontal=True, key="phone_menu"):
        st.page_link("views/transfer.py", label="환자 전원 화면으로")
        st.page_link("views/check.py", label="점검 홈")


def title(text: str, uses_settings: bool = False) -> None:
    """Title of a check page, worded like its menu entry, with the demo notice."""
    st.markdown(f'<h1 class="t-title small">{esc(text)}</h1>{notice()}', unsafe_allow_html=True)
    if uses_settings:
        ss = st.session_state
        weights = "기본" if ss.weights == Weights() else "바꾼"
        st.caption(f"{ss.clock:%H:%M} 기준, {weights} 중요도로 계산합니다. 메뉴의 '실험 설정 바꾸기'에서 바꿀 수 있습니다.")


def default_weights() -> None:
    ss = st.session_state
    ss.weights, ss.weights_draft = Weights(), ss.get("weights_draft", 0) + 1  # new keys, or the sliders stay put


def settings() -> None:
    """Settings for experiments on the check pages. The user page ranks with the defaults at the current time.

    A widget forgets its value on a page that does not show it, so each value is kept apart and handed back as the
    default. The keys matter: without one, a new default makes a new widget and every second change is lost."""
    ss = st.session_state
    locked = not can("change_settings")
    st.caption("보여 주는 때, 시각, 중요도는 점검 화면에만 적용됩니다. 환자 전원 화면은 늘 기본값과 현재 시각을 씁니다.")
    if locked:
        st.caption("보여 주는 때와 중요도는 감독자만 바꿀 수 있습니다.")
    ss.mode = st.radio("추천을 보여 주는 때", list(MODES), format_func=MODES.get, index=list(MODES).index(ss.mode),
                       key="set_mode", disabled=locked,
                       help="Shadow 방식에서는 사용자가 먼저 병원을 고른 뒤 추천이 공개되어, 진료에 영향을 주지 않고 "
                            "성능을 비교합니다 (제안서 §4.3 Stage 3).")
    ss.clock = st.time_input("시뮬레이션 시각", ss.clock, key="set_clock", step=60 * 30)
    with st.popover("추천 기준 중요도", width="stretch"):
        st.caption("병원 순위를 매길 때 각 기준을 얼마나 중요하게 볼지 조절합니다. 1.0이 기본값입니다.")
        draft = ss.get("weights_draft", 0)
        ss.weights = Weights(**{name: st.slider(label, 0.0, 2.0, getattr(ss.weights, name), 0.1, key=f"{name}_{draft}",
                                                disabled=locked) for name, label in WEIGHTS.items()})
        st.button("기본값으로", width="stretch", disabled=locked, on_click=default_weights)
    with st.popover("사용성 평가 기록", width="stretch"):
        st.caption("모의 케이스로 평가할 때만 씁니다. 참여자 코드를 넣어 두면 그 뒤에 확인하는 환자의 감사 기록에 표시되어 "
                   "`scripts/analyze_usability.py`로 기존 방식과 비교할 수 있습니다. 이름 대신 코드만 쓰세요.")
        ss.study_participant = st.text_input("참여자 코드 (예: P03)", ss.get("study_participant", ""),
                                             key="set_participant").strip()
        ss.study_scenario = st.text_input("시나리오 번호", ss.get("study_scenario", ""), key="set_scenario").strip()
    if not auth_enabled():
        ss.user = st.text_input("기록에 남길 이름", ss.user, key="set_user")


def study_tags() -> dict:
    """Marks a case as part of a usability session (docs/VALIDATION_PLAN.md); empty outside one."""
    ss = st.session_state
    if not ss.get("study_participant"):
        return {}
    return {"study_participant": ss.study_participant, "study_scenario": ss.study_scenario}


CSS = f"""
<style>
.stMarkdown, .stMarkdown p, .stMarkdown li, label p, button p {{word-break:keep-all;overflow-wrap:anywhere}}
[data-testid="stAppViewContainer"] .block-container {{padding-top:4.2rem}}
[data-testid="stForm"] {{border-radius:16px}}
h1 a, h2 a {{display:none!important}}

/* Titles, demo notice, steps */
.t-brand {{font-weight:700;font-size:1.1rem;letter-spacing:-.01em;color:{INK}}}
.st-key-top a p, .st-key-top button p {{color:{MUTED};font-size:.95rem}}
.st-key-top a {{position:relative;left:.5rem}}
.t-notice {{color:{CLAY};font-size:.88rem;line-height:1.5;margin:0 0 18px;padding:0 0 12px;
  border-bottom:1px solid {DUST}}}
h1.t-title {{font-size:clamp(1.85rem,4.4vw,2.6rem);font-weight:600;line-height:1.28;letter-spacing:-.03em;
  margin:0 0 14px;padding:0;color:{INK};word-break:keep-all;text-wrap:balance}}
h1.t-title.small {{font-size:clamp(1.5rem,3.2vw,2rem)}}
h1.t-title .keep {{display:inline-block}}
.t-lead {{font-size:1.08rem!important;line-height:1.65;color:{INK2};margin:0 0 22px;max-width:62ch}}
.t-steps {{list-style:none;display:flex;gap:6px;margin:0 0 34px!important;padding:0!important}}
.t-steps li {{flex:1;margin:0!important;padding:9px 0 0!important;border-top:4px solid {DUST};color:{MUTED};
  font-size:.95rem}}
.t-steps li.done {{border-color:{INK};color:{INK}}}
.t-steps li.now {{border-color:{SIGNAL};color:{INK};font-weight:700}}

/* Note and form */
.t-note {{background:{WHITE};border-radius:14px;padding:18px 20px;margin-bottom:14px}}
.t-note p {{font-size:1.02rem;line-height:1.95;margin:8px 0 10px}}
.t-note small {{color:{MUTED};font-size:.88rem}}
.t-note mark {{background:#F9D9C5;color:{INK};padding:2px 4px;border-radius:4px}}
.st-key-fields > div {{flex:1 1 28%!important;width:auto!important;min-width:0!important}}
.st-key-fields > div:first-child {{flex-basis:62%!important}}

/* Patient column */
.t-who {{display:none}}
.t-patient h2 {{font-size:1.45rem;font-weight:600;line-height:1.35;margin:0 0 12px;padding:0}}
.t-patient h3 {{font-size:.95rem;font-weight:600;color:{MUTED};margin:20px 0 6px;padding:0;letter-spacing:0}}
.t-patient dl {{margin:0}}
.t-patient dl div {{display:flex;justify-content:space-between;gap:12px;padding:7px 0;border-top:1px solid {GRID}}}
.t-patient dt {{color:{MUTED}}}
.t-patient dd {{margin:0;font-weight:500;font-variant-numeric:tabular-nums}}
.t-patient ul {{list-style:none;margin:0;padding:0}}
.t-patient li {{margin:0;padding:3px 0}}
.t-log li {{display:flex;flex-direction:column;padding:7px 0;border-top:1px solid {GRID}}}
.t-log li.no b {{text-decoration:line-through;font-weight:500;color:{MUTED}}}
.t-log span {{color:{MUTED};font-size:.9rem}}

/* Call list: the first hospital is framed, the others are plain rows */
.t-row {{display:flex;gap:18px;align-items:flex-start;padding-bottom:22px}}
.t-row .n {{font-size:1.5rem;font-weight:600;line-height:1.3;color:{MUTED};min-width:1.1em;
  font-variant-numeric:tabular-nums}}
.t-row .who {{flex:1;min-width:0}}
.t-row .who b {{display:block;font-size:1.16rem;font-weight:600;line-height:1.35}}
.t-row .who small {{color:{MUTED};font-size:.9rem}}
.t-row .who p {{margin:4px 0 0;color:{INK2};line-height:1.55}}
.t-row .who p.warn {{color:{CLAY}}}
.t-row .num {{text-align:right;min-width:4.6em}}
.t-row .num b {{display:block;font-size:1.3rem;font-weight:600;font-variant-numeric:tabular-nums}}
.t-row .num small {{color:{MUTED};font-size:.8rem;white-space:nowrap}}
.st-key-now {{background:{WHITE};border:2px solid {INK};border-radius:16px;padding:22px 24px}}
.st-key-now .n {{color:{SIGNAL}}}
.st-key-now .who b {{font-size:1.4rem}}
.st-key-now .num b {{font-size:1.7rem}}
.st-key-later2, .st-key-later3 {{padding:16px 24px 18px;border-bottom:1px solid {DUST}}}
.st-key-later2 [data-testid="stButton"], .st-key-later3 [data-testid="stButton"] {{padding-left:calc(1.65rem + 18px)}}
.t-alert {{border-left:5px solid {SIGNAL};background:{WHITE};padding:14px 18px;line-height:1.6;margin-bottom:12px}}
[data-testid="stCode"] pre {{background:{WHITE}}}
[data-testid="stCode"] pre, [data-testid="stCode"] code, [data-testid="stCode"] code span {{
  font-family:"Sofia Sans","Noto Sans KR",sans-serif!important;font-size:1rem!important;line-height:1.7!important;
  word-break:keep-all}}

/* Check area */
.t-group {{font-size:.86rem!important;color:{MUTED};margin:18px 0 6px 8px!important}}
[data-testid="stLayoutWrapper"]:has(> .st-key-phone_menu) {{display:none}}
[class*="st-key-check"] {{border-top:1px solid {DUST};padding:10px 0 2px}}
.st-key-check0 {{border-top:0;padding-top:0}}
.t-state {{font-weight:600;white-space:nowrap}}
.t-state::before {{content:"";display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:8px;
  background:currentColor}}
.t-state.ok {{color:{STATUS["good"]}}}
.t-state.warn {{color:#8A6100}}
.t-state.bad {{color:{STATUS["critical"]}}}
.t-state.off {{color:{MUTED}}}

@media (max-width:767px) {{
  [data-testid="stHorizontalBlock"] {{gap:1rem!important}}
  .t-steps li {{font-size:.8rem}}
  .st-key-fields > div {{flex-basis:42%!important}}
  .st-key-fields > div:first-child {{flex-basis:100%!important}}
  /* The work comes before the patient column, under one line about the patient */
  .t-who {{display:block;font-weight:600;font-size:1.05rem!important;margin:-14px 0 0!important}}
  .st-key-work [data-testid="stHorizontalBlock"]:first-of-type {{flex-direction:column-reverse}}
  .st-key-work [data-testid="stColumn"] {{min-width:100%!important;width:100%!important}}
  .st-key-now {{padding:18px}}
  .st-key-later2 [data-testid="stButton"], .st-key-later3 [data-testid="stButton"] {{
    padding-left:calc(1.65rem + 12px)}}
  .t-row {{flex-wrap:wrap;gap:6px 12px}}
  .t-row .who {{flex-basis:70%}}
  .t-row .num {{text-align:left;min-width:0}}
  .t-row .num:nth-of-type(2) {{margin-left:calc(1.65rem + 12px)}}
  [data-testid="stLayoutWrapper"]:has(> .st-key-phone_menu) {{display:block}}
  .st-key-phone_menu a, [class*="st-key-check"] a {{position:relative;left:-.5rem}}
  [class*="st-key-check"] [data-testid="stColumn"]:nth-child(-n+2) {{min-width:0!important;width:auto!important;
    flex:0 0 auto!important}}
  [class*="st-key-check"] [data-testid="stHorizontalBlock"] {{gap:.35rem 1rem!important}}
  .sh-tile {{margin-bottom:1rem}}
}}
</style>
"""
