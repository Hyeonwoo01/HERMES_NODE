"""환자 전원 — the one screen a transfer nurse needs: note, check, call list, done.

It always ranks with the default weights at the current time; the experiment settings of the check area stay there.
"""

from datetime import datetime, timedelta, timezone

import streamlit as st

from common import (can, context_notes, denied, designation_panel, esc, extract, fields_to_check, md, now_kst,
                    old_list_warning)
from guard import note_problem
from layout import study_tags, user_header
from synapse_h.capabilities import PATHWAYS, required_capabilities
from synapse_h.data import SCENARIOS, travel_minutes
from synapse_h.handoff import SEX_KO, sbar
from synapse_h.intake import OPTIONAL_FIELDS, RED_FLAG_LABELS, REQUIRED_FIELDS, build_case
from synapse_h.models import CAPABILITY_LABELS
from synapse_h.optimizer import Weights, rank_destinations

ss = st.session_state
ss.setdefault("flow", {"stage": "note"})
T = ss.flow  # the patient in progress
MODE = "visible"
SCEN = {s["id"]: s for s in SCENARIOS}
EXAMPLES = {"stroke": "뇌졸중", "trauma": "외상", "pediatric": "소아", "stemi": "심근경색", "obstetric": "산과"}
PICK_REASONS = ["보호자·환자 요청", "최근 통화로 확인된 정보", "임상적 판단", "기타"]
REFUSAL_REASONS = ["가용 병상 없음", "담당 전문의 부재", "장비 사용 중", "중환자실 포화", "기타"]
FIELDS = {"pathway": "의심 질환", "ktas": "중증도 Pre-KTAS", "age": "나이", "sex": "성별", "onset_min": "발병 후 (분)",
          "sbp": "수축기 혈압", "dbp": "이완기 혈압", "hr": "맥박", "spo2": "산소포화도 (%)", "rr": "호흡수",
          "gcs": "의식 (GCS)"}


def go(stage, **kw):
    T.update(stage=stage, **kw)
    st.rerun()


def to_check(read, values, flags, todo=()):
    """Open the form with these values. A widget remembers its value under its key, so every visit gets new keys."""
    go("check", read=read, values=values, flags=flags, todo=todo, draft=T.get("draft", 0) + 1)


def restart():
    # The next patient usually leaves from the same hospital. New widget keys, so nothing of this patient is left.
    ss.flow = {"stage": "note", "origin_id": T["origin_id"], "draft": T["draft"] + 1}
    st.rerun()


def disease(case):
    return esc(PATHWAYS[case.pathway].label.split(" (")[0])


# ---------------------------------------------------------------------------
# 1. 환자 정보
# ---------------------------------------------------------------------------
def use_example():
    if ss.example:
        s = SCEN[ss.example]
        T.update(note=s["note"], origin_id=s["origin"], draft=T.get("draft", 0) + 1)


def note_view():
    st.markdown('<h1 class="t-title">어느 병원에 먼저 전화할지<br>순서를 보여 줍니다</h1>'
                '<p class="t-lead">의뢰 메모를 넣고 읽은 내용을 확인하면, 이 환자를 받을 수 있는 병원을 전화할 순서대로 '
                '정리합니다. 병원은 의료진이 고릅니다.</p>', unsafe_allow_html=True)
    # A widget forgets its value while another step or page is shown; the patient in progress remembers it.
    draft = T.get("draft", 0)
    note = st.text_area("의뢰 메모", T.get("note", ""), key=f"memo_{draft}", height=170,
                        placeholder="예) 72세 남성, 안면마비와 편마비. 발생 40분 전. 혈압 160/90, 맥박 92, 산소포화도 96%. "
                                    "Pre-KTAS 2.")
    st.pills("메모가 없으면 예시로 해 보세요", list(EXAMPLES), format_func=EXAMPLES.get, key="example",
             on_change=use_example)
    places = {k: o.name.replace(" (의뢰기관)", "") for k, o in ss.origins.items()}
    start = T.get("origin_id")
    origin = st.selectbox("보내는 병원", list(places), index=list(places).index(start) if start in places else 0,
                          format_func=places.get, key=f"origin_{draft}")
    T.update(note=note, origin_id=origin)
    if st.button("메모 읽기", type="primary", width="stretch"):
        problem = note_problem(note) if note.strip() else "메모를 넣거나 예시를 하나 골라 주세요."
        if not problem:
            read = extract(note, False)
            to_check(read, {k: f.value for k, f in read.fields.items()}, read.red_flags,
                     [k for k in REQUIRED_FIELDS if read.fields[k].status != "extracted"])
        st.error(problem)
    if st.button("메모 없이 직접 입력", type="tertiary", width="stretch"):
        to_check(None, {}, [])


# ---------------------------------------------------------------------------
# 2. 내용 확인
# ---------------------------------------------------------------------------
def marked(note, fields):
    out, pos = [], 0
    for a, b in sorted({f.span for f in fields.values() if f.span and f.span[1] > f.span[0]}):
        if a >= pos:
            out += [esc(note[pos:a]), f"<mark>{esc(note[a:b])}</mark>"]
            pos = b
    return "".join(out) + esc(note[pos:])


def check_view():
    read, correcting = T["read"], "case" in T
    if correcting:
        title = "고칠 내용을 바꾸고 다시 확인해 주세요"
    elif read is None:
        title = "환자 정보를 입력해 주세요"
    else:
        title = "읽은 내용이 맞는지 확인해 주세요"
        if T["todo"]:
            title += f". {len(T['todo'])}개는 직접 채워야 합니다"
    st.markdown(f'<h1 class="t-title small">{title}</h1>', unsafe_allow_html=True)
    left, right = st.columns([5, 8], gap="large") if read else (None, st.container())
    if read:
        with left:
            st.markdown(f'<div class="t-note"><b>의뢰 메모</b><p>{marked(read.note, read.fields)}</p>'
                        '<small>색칠한 부분을 읽어 분명한 값만 칸에 채웠습니다.</small></div>', unsafe_allow_html=True)
            if not correcting:
                context_notes(read.notes)
                fields_to_check(read)
    with right:
        if can("confirm_case"):
            case_form()
        else:
            denied("환자 정보 확인")
    if correcting:
        if st.button("고치지 않고 돌아가기", type="tertiary"):
            go("calls")
    elif st.button("처음으로", type="tertiary"):
        go("note")


def case_form():
    start, draft = T["values"], T["draft"]

    def label(name):
        return FIELDS[name] + (" ⚠ 입력 필요" if name in T["todo"] else "")

    def number(name):
        return st.number_input(label(name), value=start.get(name), step=1, key=f"{name}_{draft}")

    def choose(name, options, show=str):
        v = start.get(name)
        return st.selectbox(label(name), options, index=options.index(v) if v in options else None, format_func=show,
                            placeholder="선택", key=f"{name}_{draft}")

    with st.form(f"form_{draft}", border=False):
        with st.container(horizontal=True, key="fields"):  # three to a row, two on a phone
            v = {"pathway": choose("pathway", list(PATHWAYS), lambda k: PATHWAYS[k].label.split(" (")[0]),
                 "ktas": choose("ktas", [1, 2, 3, 4, 5]), "age": number("age"),
                 "sex": choose("sex", list(SEX_KO), SEX_KO.get)}
            v |= {name: number(name) for name in ("onset_min", "sbp", "dbp", "hr", "spo2", "rr", "gcs")}
        flags = st.pills("위험 신호 (메모와 다르면 눌러서 켜거나 끄세요)", RED_FLAG_LABELS, selection_mode="multi",
                         default=T["flags"], key=f"flags_{draft}")
        ok = st.form_submit_button("확인했습니다. 병원 찾기", type="primary", width="stretch")
    if ok:
        confirm(v, flags)


def confirm(values, flags):
    try:
        case = build_case("pending", T["origin_id"], values, T["read"].note if T["read"] else "", flags, ss.user,
                          datetime.now(timezone.utc))
    except ValueError as e:
        st.error(str(e))
        return
    if "case" in T:  # the same patient, corrected: calls made so far still count
        case.case_id = T["case"].case_id
        ss.audit.case_opened(case.case_id, MODE, ss.user, **study_tags())
    else:
        case.case_id = ss.audit.open_case("A-", 1060, MODE, ss.user, **study_tags())
        T.update(refused=set(), log=[])
    T.pop("designation", None)  # a request built from the old values
    go("calls", case=case, calling=None, picking=None)


# ---------------------------------------------------------------------------
# 3. 전화 순서
# ---------------------------------------------------------------------------
def patient(case):
    needs = "".join(f"<li>{esc(CAPABILITY_LABELS[c])}</li>" for c in sorted(required_capabilities(case.pathway, case.age)))
    calls = "".join(f'<li class="{"yes" if c["ok"] else "no"}"><b>{esc(c["name"])}</b><span>{esc(c["result"])}</span></li>'
                    for c in T["log"])
    onset = now_kst() - timedelta(minutes=case.minutes_since_onset())
    facts = {"중증도": f"Pre-KTAS {case.ktas}", "발병": f"{case.minutes_since_onset():.0f}분 전 ({onset:%H:%M})",
             "혈압": f"{case.sbp}/{case.dbp or '–'}", "맥박": case.hr, "산소포화도": f"{case.spo2}%"}
    st.markdown(
        f'<div class="t-patient"><h2>{case.age}세 {SEX_KO[case.sex]}성<br>{disease(case)}</h2>'
        f'<dl>{"".join(f"<div><dt>{k}</dt><dd>{v}</dd></div>" for k, v in facts.items())}</dl>'
        f'<h3>받을 병원에 필요한 것</h3><ul>{needs}</ul>'
        + (f'<h3>지금까지 건 전화</h3><ul class="t-log">{calls}</ul>' if calls else "") + "</div>",
        unsafe_allow_html=True)


def split(case):
    """Patient on the left, the work on the right. On a phone the work comes first, under one line about the patient."""
    st.markdown(f'<p class="t-who">{case.age}세 {SEX_KO[case.sex]}성, {disease(case)}</p>', unsafe_allow_html=True)
    left, right = st.container(key="work").columns([4, 9], gap="large")
    with left:
        patient(case)
    return left, right


def calls_view():
    case, origin = T["case"], ss.origins[T["case"].origin_id]
    left, right = split(case)
    if T["calling"]:
        with right:
            calling_panel(case, origin)
        return
    with left:
        if can("confirm_case") and st.button("환자 정보 고치기", type="tertiary"):
            values = {name: getattr(case, name) for name in REQUIRED_FIELDS + OPTIONAL_FIELDS}
            to_check(T["read"], values | {"onset_min": round(case.minutes_since_onset())}, case.red_flags)
        with st.popover("새 환자 시작", type="tertiary"):
            st.markdown("지금 환자의 화면을 닫고 처음으로 돌아갑니다. 여기까지의 기록은 감사 기록에 남습니다.")
            if st.button("닫고 새로 시작"):
                restart()
    with right:
        rec = rank_destinations(case, ss.network, origin, Weights(), now_kst().hour, T["refused"])
        shown = (case.case_id, case.confirmed_at, len(T["refused"]), tuple(o.hospital.id for o in rec.options))
        if T.get("shown") != shown:  # an ageing feed can change the list by itself
            ss.audit.recommendation(rec, MODE)
            T["shown"] = shown
        call_list(origin, rec)


def row(o):
    warn = "".join(f'<p class="warn">{esc(w)}</p>' for w in o.warnings)
    return (f'<div class="t-row"><span class="n">{o.rank}</span><div class="who"><b>{esc(o.hospital.name)}</b>'
            f'<small>{esc(o.hospital.tier)}</small><p>{esc(o.reason.replace("; ", ", "))}</p>{warn}</div>'
            f'<div class="num"><b>{o.travel_min:.0f}분</b><small>모의 이동</small></div>'
            f'<div class="num"><b>{o.readiness.accept_prob:.0%}</b><small>수용 점수 (미검증)</small></div></div>')


def call_list(origin, rec):
    if rec.options:
        first = esc(rec.options[0].hospital.name)
        title = (f'다음은 <span class="keep">{first}에</span> 전화해 보세요' if T["refused"] else
                 f'<span class="keep">{first}부터</span> 전화해 보세요')
    else:
        title = "지금 조건으로 받을 수 있는 병원이 없습니다"
    st.markdown(f'<h1 class="t-title small">{title}</h1>', unsafe_allow_html=True)
    if rec.escalate:
        st.markdown(f'<div class="t-alert">{esc(rec.escalation_reason)}</div>', unsafe_allow_html=True)
    may_decide = can("decide")
    if not may_decide:
        denied("병원 선택")
    for o in rec.options:
        with st.container(key="now" if o.rank == 1 else f"later{o.rank}"):
            st.markdown(row(o), unsafe_allow_html=True)
            if may_decide:
                call_button(o)
    if may_decide:
        designation_panel(ss.audit, rec, origin.name, {h.id: h for h in ss.network}, len(T["refused"]), ss.user, T,
                          "t_designation")
        if st.button("의료지도에 연락하기", type="secondary" if rec.options else "primary", width="stretch"):
            reason = rec.escalation_reason or "사용자 판단"
            ss.audit.decision(rec.case.case_id, None, None, reason, MODE, ss.user)
            put_on_board(rec.case, None, "에스컬레이션")
            go("done", outcome="escalated", why=reason)
    if rec.options:
        with st.expander("왜 이 순서인가요?"):
            st.markdown(esc(rec.why_top))
            st.markdown("이동 시간, 승인까지 기다리는 시간, 거절 위험, 병원 부하, 정보의 불확실성을 더해 부담이 적은 병원부터 "
                        "보여 줍니다.")
    with st.expander(f"목록에 없는 병원 {len(rec.excluded)}곳과 이유"):
        st.markdown("\n".join(f"- **{md(e.hospital.name)}**: {md(e.reason)}" for e in rec.excluded))


def call_button(o):
    def call(reason=""):
        ss.audit.decision(T["case"].case_id, o.hospital.id, o.rank, reason, MODE, ss.user)
        go("calls", calling=o.hospital.id, calling_rank=o.rank, picking=None)

    if o.rank == 1:
        if st.button("이 병원에 전화하기", type="primary", width="stretch", key="call1"):
            call()
    elif T.get("picking") == o.hospital.id:
        why = st.pills("먼저 전화하는 이유", PICK_REASONS, key=f"why_{o.hospital.id}")
        if st.button("이 병원에 전화하기", disabled=not why, key=f"go_{o.hospital.id}"):
            call(why)
    elif st.button("여기에 먼저 전화", key=f"pick_{o.hospital.id}"):
        go("calls", picking=o.hospital.id)


def calling_panel(case, origin):
    h = next(x for x in ss.network if x.id == T["calling"])
    st.markdown(f'<h1 class="t-title small"><span class="keep">{esc(h.name)}에</span> 전화해 주세요</h1>'
                '<p class="t-lead">이 앱은 전화를 걸지 않습니다. 직접 전화해 아래 요약을 읽어 주고, 결과를 눌러 주세요.</p>',
                unsafe_allow_html=True)
    st.code(sbar(case, origin.name, contacts=[c["name"] for c in T["log"]] + [h.name]), language=None, wrap_lines=True)
    if not can("record_outcome"):
        denied("통화 결과 기록")
        return

    def record(accepted, reason=""):
        ss.audit.contact_outcome(case.case_id, h.id, accepted, reason, recommended_rank=T["calling_rank"])
        T["log"].append({"name": h.name, "ok": accepted, "result": "받기로 함" if accepted else f"거절, {reason}"})

    if st.button("받기로 했습니다", type="primary", width="stretch"):
        record(True)
        h.beds_available = max(0, h.beds_available - 1)
        put_on_board(case, h.id, "수용")
        go("done", outcome="accepted", destination=h.id, calling=None)
    why = st.pills("거절했다면 이유를 골라 주세요", REFUSAL_REASONS, key=f"no_{h.id}")
    if st.button("거절했습니다. 다음 병원 보기", width="stretch", disabled=not why):
        record(False, why)
        T["refused"].add(h.id)
        go("calls", calling=None)
    if st.button("전화하지 않고 목록으로", type="tertiary"):
        go("calls", calling=None)


def put_on_board(case, hospital, status):
    """The regional board keeps one line per patient, with the latest outcome."""
    ss.transfers = [t for t in ss.transfers if t["case_id"] != case.case_id] + [
        {"case_id": case.case_id, "origin": case.origin_id, "hospital": hospital, "status": status}]


# ---------------------------------------------------------------------------
# 4. 전원 확정
# ---------------------------------------------------------------------------
def done_view():
    case, origin = T["case"], ss.origins[T["case"].origin_id]
    _, right = split(case)
    with right:
        if T["outcome"] == "accepted":
            h = next(x for x in ss.network if x.id == T["destination"])
            minutes = next(t for t in ss.audit.traces() if t.case_id == case.case_id).measured_minutes
            took = f"{minutes:.0f}분 걸렸습니다" if minutes >= 1 else "1분 안에 끝났습니다"
            st.markdown(f'<h1 class="t-title small"><span class="keep">{esc(h.name)}에서</span> 환자를 받기로 했습니다</h1>'
                        f'<p class="t-lead">전화 {len(T["log"])}번, 내용 확인부터 {took}. 이동은 약 '
                        f'{travel_minutes(origin, h):.0f}분입니다 (모의 값).</p>', unsafe_allow_html=True)
            st.markdown("**받는 병원에 보낼 요약**")
            st.code(sbar(case, origin.name, h, [c["name"] for c in T["log"]]), language=None, wrap_lines=True)
        else:
            st.markdown('<h1 class="t-title small">의료지도에 연락해 주세요</h1>'
                        f'<p class="t-lead">{esc(T["why"])}</p>', unsafe_allow_html=True)
        if st.button("새 환자 시작", type="primary", width="stretch"):
            restart()
        if T["outcome"] == "escalated" and st.button("전화 순서로 돌아가기", type="tertiary"):
            go("calls")


stage = T["stage"]
st.html(f"<style>.block-container {{max-width:{720 if stage == 'note' else 1120}px!important}}</style>")
found = stage == "done" and T["outcome"] == "accepted"  # calling medical control does not settle the transfer
user_header(3 if found else {"note": 0, "check": 1}.get(stage, 2))
old_list_warning()
{"note": note_view, "check": check_view, "calls": calls_view, "done": done_view}[stage]()
