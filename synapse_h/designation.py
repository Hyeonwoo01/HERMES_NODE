"""Request for a transfer destination to be designated by the control room.

The amended Emergency Medical Service Act (passed by the Cabinet on 13 October
2026) lets the National Emergency Medical Center's control room and the 119
emergency control centres designate the receiving hospital when a suitable one
is not found quickly for a severe emergency patient. A designation compels a
hospital, so the request has to say why: the patient summary, the capabilities
required, every hospital already refused and why, and the candidates the
engine would choose with their reasons.

When to ask is set in ``DESIGNATION_RULES``. The thresholds are placeholders
until the enforcement decree and the control rooms' procedures are published.
"""

from __future__ import annotations

from datetime import datetime, timezone

from .capabilities import PATHWAYS, required_capabilities
from .models import CAPABILITY_LABELS, KST, CaseRecord, Hospital, Recommendation

DESIGNATION_RULES = {
    "after_refusals": 3,  # refusals for this case before a request is advised
    "after_minutes": 30.0,  # minutes since the clinician confirmed the case
}
RECIPIENTS = "중앙응급의료상황실 / 119구급상황관리센터"


def designation_due(rec: Recommendation, refusals: int, elapsed_min: float | None) -> str:
    """Why a designation request is advised now ('' when it is not)."""
    if rec.case.ktas > 2 and rec.options:
        return ""  # the law covers severe emergency patients; lower acuity keeps the normal search
    if not rec.options and refusals:
        return f"적합 병원 {refusals}곳이 {'모두 ' if refusals > 1 else ''}수용을 거절해 지역에 남은 후보가 없음"
    if not rec.options:
        return "필수 역량과 병상을 갖춘 병원이 지역 네트워크에 없음"
    if refusals >= DESIGNATION_RULES["after_refusals"]:
        return f"수용 거절 {refusals}회"
    if elapsed_min is not None and elapsed_min >= DESIGNATION_RULES["after_minutes"]:
        return f"확인 후 {elapsed_min:.0f}분 동안 수용 병원 미확정"
    return ""


def designation_request(rec: Recommendation, origin_name: str, contacts: list[dict],
                        hospitals: dict[str, Hospital], reason: str, elapsed_min: float | None,
                        requested_by: str = "", now: datetime | None = None) -> dict:
    """Structured request. ``contacts`` are audit-trace contacts: {hospital, accepted, reason, t}."""
    case: CaseRecord = rec.case
    now = now or datetime.now(timezone.utc)
    caps = sorted(required_capabilities(case.pathway, case.age))
    return {
        "type": "transfer_destination_designation_request",
        "to": RECIPIENTS,
        "case_id": case.case_id,
        "created_at": now.isoformat(timespec="seconds"),
        "requested_by": requested_by,
        "reason": reason,
        "elapsed_min": None if elapsed_min is None else round(elapsed_min, 1),
        "origin": origin_name,
        "patient": {
            "age": case.age, "sex": case.sex, "pathway": PATHWAYS[case.pathway].label, "pre_ktas": case.ktas,
            "onset_min": round(case.minutes_since_onset(now), 1), "sbp": case.sbp, "dbp": case.dbp, "hr": case.hr,
            "spo2": case.spo2, "gcs": case.gcs, "red_flags": list(case.red_flags),
        },
        "required_capabilities": [CAPABILITY_LABELS[c] for c in caps],
        "refusals": [
            {"hospital": hospitals[c["hospital"]].name if c["hospital"] in hospitals else c["hospital"],
             "reason": c.get("reason") or "사유 미기록",
             "at": datetime.fromtimestamp(c["t"], timezone.utc).isoformat(timespec="seconds") if c.get("t") else None}
            for c in contacts if not c["accepted"]
        ],
        "candidates": [
            {"rank": o.rank, "hospital": o.hospital.name, "tier": o.hospital.tier, "travel_min": o.travel_min,
             "accept_score": round(o.readiness.accept_prob, 2), "reason": o.reason, "warnings": list(o.warnings)}
            for o in rec.options
        ],
        "safety_flags": list(rec.safety_flags),
        "note": "추천 순위와 수용 점수는 참고용(합성 계수, 미검증)이며 지정 판단은 상황실이 합니다.",
    }


def format_request(req: dict) -> str:
    """Plain text for a phone call or message to the control room."""
    p = req["patient"]
    sex = {"male": "남", "female": "여"}.get(p["sex"], p["sex"])
    bp = f"{p['sbp']}/{p['dbp']}" if p["dbp"] else f"{p['sbp']}"
    written = datetime.fromisoformat(req["created_at"]).astimezone(KST)
    lines = [
        f"[이송병원 지정 요청] {req['to']} · {written:%H:%M} 작성",
        f"케이스 {req['case_id']} · 의뢰 {req['origin']} · 요청 사유: {req['reason']}",
        f"환자: {p['age']}세 {sex} · {p['pathway']} · Pre-KTAS {p['pre_ktas']} · 발병 {p['onset_min']:.0f}분 전",
        f"활력: BP {bp} · HR {p['hr']} · SpO2 {p['spo2']}%" + (f" · GCS {p['gcs']}" if p["gcs"] else "")
        + (f" · 주의: {', '.join(p['red_flags'])}" if p["red_flags"] else ""),
        "필요 역량: " + ", ".join(req["required_capabilities"]),
    ]
    if req["refusals"]:
        lines.append("거절 이력: " + "; ".join(f"{r['hospital']}({r['reason']})" for r in req["refusals"]))
    else:
        lines.append("거절 이력: 없음")
    if req["candidates"]:
        lines.append("엔진 후보 (참고용):")
        for c in req["candidates"]:
            warn = f" · 주의: {'; '.join(c['warnings'])}" if c["warnings"] else ""
            lines.append(f"  {c['rank']}. {c['hospital']} ({c['tier']}) · 도로 {c['travel_min']:.0f}분 · "
                         f"수용 점수 {c['accept_score']:.0%}{warn}")
    else:
        why = "적합 병원이 모두 거절함" if req["refusals"] else "지역 내 적합 병원 없음"
        lines.append(f"엔진 후보: {why} — 지역 밖 병원·항공 이송 검토 필요")
    lines.append(req["note"])
    return "\n".join(lines)
