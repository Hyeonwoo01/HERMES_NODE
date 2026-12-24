"""What keeps a shared server safe for the next person: limits on a note, and a sign-out that leaves nothing behind.

Every visitor of the public demo runs in one server process, so one oversized input slows the app for all of them.
"""

from __future__ import annotations

import streamlit as st

from synapse_h.llm_intake import find_identifiers

MAX_NOTE = 4000  # characters; a referral note is far shorter, and reading time grows with the square of the length
MAX_CASES = 30  # patients on the multi-patient page


def note_problem(note: str) -> str:
    """Why a note is not read, for the person who typed it ('' when it is fine)."""
    if len(note) > MAX_NOTE:
        return f"메모는 {MAX_NOTE:,}자까지 읽을 수 있습니다. 지금은 {len(note):,}자이니 필요한 부분만 남겨 주세요."
    found = find_identifiers(note)
    if found:
        return (f"메모에 개인정보로 보이는 값이 있습니다 ({', '.join(found)}). 시연용이라 실제 환자 정보는 받지 않습니다. "
                "지우고 다시 눌러 주세요.")
    return ""


def sign_out(label: str, **kw) -> None:
    """Button that ends the session. Only the audit log stays, so the next person never sees this user's patient."""
    ss = st.session_state
    if st.button(label, **kw):
        audit = ss.audit
        audit.system_event("logout", user=ss.current_user.username)
        ss.clear()
        ss.audit = audit
        st.rerun()
