"""Checks run on real public emergency data (see scripts/live_data_check.py).

Two questions only the real feed can answer:

1. Data quality: how many emergency departments report, how fresh the reports
   are, and how often the capability flags the engine depends on are missing
   ("정보미제공"). Missing flags count as unavailable, so a high missing rate
   shrinks the candidate list.
2. A replay of the October 2026 Anseong case (35-week pregnancy, ruptured
   membranes, refused by 25 hospitals): with the departments reporting *now*,
   which ones would the engine rank for that patient, how far are they, and
   why are the others excluded.

The replay uses current data, not the data of that night, and the acceptance
score still uses assumed values, so it shows what the engine would do with
today's reports, not what would have happened.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter
from datetime import datetime

from .data import air_minutes
from .designation import designation_due
from .intake import build_case
from .models import Origin
from .optimizer import rank_destinations
from .public_feed import CAPABILITY_SOURCES, Snapshot
from .readiness import STALE_THRESHOLD_MIN, UNVERIFIABLE_MIN

ANSEONG = ("ANSEONG", "경기 안성시청 부근 (2026-10 사례 출발지, 좌표 근사)", 37.0079, 127.2797)
ANSEONG_CASE = dict(age=34, sex="female", pathway="obstetric", ktas=2, onset_min=40,
                    sbp=118, dbp=72, hr=96, spo2=98)
OBSTETRIC_LABELS = [CAPABILITY_SOURCES[c][2] for c in ("obstetric_delivery", "obstetric_surgery", "NICU")]


def quality_by_region(snap: Snapshot) -> list[dict]:
    rows = []
    for region in sorted(set(snap.regions.values())):
        hs = [h for h in snap.hospitals if snap.regions.get(h.id) == region]
        ages = [h.feed_age_min for h in hs]
        missing = [len(snap.unknown.get(h.id, [])) for h in hs]
        ob_reported = sum(not any(lbl in snap.unknown.get(h.id, []) for lbl in OBSTETRIC_LABELS) for h in hs)
        rows.append({
            "region": region or "(미지정)",
            "hospitals": len(hs),
            "fresh": sum(a <= STALE_THRESHOLD_MIN for a in ages),
            "stale": sum(STALE_THRESHOLD_MIN < a <= UNVERIFIABLE_MIN for a in ages),
            "excluded_stale": sum(a > UNVERIFIABLE_MIN for a in ages),
            "median_age_min": statistics.median(ages) if ages else None,
            "obstetric_reported": ob_reported,
            "mean_missing_fields": statistics.mean(missing) if missing else None,
        })
    return rows


def capability_rates(snap: Snapshot) -> list[dict]:
    """Per capability: share of hospitals reporting it available, unavailable, or not reporting."""
    n = len(snap.hospitals)
    rows, seen = [], set()
    for cap, (key, _, label) in CAPABILITY_SOURCES.items():
        if key in seen:  # CTA is read from the same field as CT
            continue
        seen.add(key)
        unknown = sum(label in snap.unknown.get(h.id, []) for h in snap.hospitals)
        yes = sum(cap in h.capabilities for h in snap.hospitals)
        rows.append({"capability": label, "available": yes, "not_available": n - yes - unknown,
                     "not_reported": unknown, "not_reported_rate": unknown / n if n else None})
    return rows


def _km(o: Origin, h) -> float:
    return math.hypot(o.x - h.x, o.y - h.y)


def replay_anseong(snap: Snapshot, origin_id: str = ANSEONG[0], top_k: int = 5) -> dict:
    origin = snap.origins[origin_id]
    case = build_case("REPLAY-ANSEONG", origin_id, ANSEONG_CASE, red_flags=["임신"])
    rec = rank_destinations(case, snap.hospitals, origin, top_k=top_k)
    missing = Counter()
    reasons = Counter()
    for e in rec.excluded:
        if e.reason.startswith("필수 역량 없음"):
            reasons["필수 역량 없음"] += 1
            for part in e.reason.split(": ", 1)[1].split(", "):
                missing[part] += 1
        elif e.reason.startswith("가용 병상"):
            reasons["응급실 가용 병상 없음"] += 1
        elif e.reason.startswith("피드"):
            reasons[f"{UNVERIFIABLE_MIN:.0f}분 넘게 미갱신"] += 1
        else:
            reasons["기타"] += 1
    return {
        "origin": origin.name,
        "hospitals": len(snap.hospitals),
        "eligible": len(snap.hospitals) - len(rec.excluded),
        "candidates": [{
            "rank": o.rank, "hospital": o.hospital.name, "region": snap.regions.get(o.hospital.id, ""),
            "km": round(_km(origin, o.hospital), 1), "road_min": o.travel_min,
            "air_min": air_minutes(origin, o.hospital), "er_beds": o.hospital.beds_available,
            "feed_age_min": o.hospital.feed_age_min, "warnings": list(o.warnings),
        } for o in rec.options],
        "excluded": dict(reasons),
        "missing_capabilities": dict(missing),
        "safety_flags": list(rec.safety_flags),
        "designation": designation_due(rec, 0, None),
        "escalation": rec.escalation_reason,
    }


def _table(rows: list[dict], cols: list[tuple[str, str]]) -> list[str]:
    def cell(v):
        if v is None:
            return "—"
        if isinstance(v, float):
            return f"{v:.1f}"
        return str(v)
    out = ["| " + " | ".join(h for _, h in cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join(cell(r[k]) for k, _ in cols) + " |" for r in rows]
    return out


def render_report(snap: Snapshot, regions: list[str], kind: str, fetched_at: datetime) -> str:
    q = quality_by_region(snap)
    rates = capability_rates(snap)
    r = replay_anseong(snap)
    lines = [
        "# 실제 공공 응급의료 데이터 점검",
        "",
        f"- 데이터: {'합성 샘플 응답 (점검 스크립트 확인용)' if kind == 'sample' else snap.source}",
        f"- 불러온 시각: {fetched_at:%Y-%m-%d %H:%M} UTC · 시도: {', '.join(regions)}",
        f"- 병상을 보고한 응급의료기관 {len(snap.hospitals)}곳 · 좌표가 없어 뺀 곳 {len(snap.skipped)}곳",
        "",
        "## 1. 데이터 품질",
        "",
    ]
    lines += _table(q, [("region", "시도"), ("hospitals", "병원"), ("fresh", f"≤{STALE_THRESHOLD_MIN:.0f}분 갱신"),
                        ("stale", f"{STALE_THRESHOLD_MIN:.0f}–{UNVERIFIABLE_MIN:.0f}분"),
                        ("excluded_stale", f"{UNVERIFIABLE_MIN:.0f}분 초과 (제외)"),
                        ("median_age_min", "갱신 경과 중앙값(분)"),
                        ("obstetric_reported", "산과 3종 모두 보고"),
                        ("mean_missing_fields", "병원당 정보미제공 항목")])
    lines += ["", "역량별 보고 현황 (정보미제공은 '없음'으로 처리):", ""]
    lines += _table([{**x, "not_reported_rate": None if x["not_reported_rate"] is None
                      else f"{x['not_reported_rate']:.0%}"} for x in rates],
                    [("capability", "역량"), ("available", "가능"), ("not_available", "불가"),
                     ("not_reported", "정보미제공"), ("not_reported_rate", "정보미제공 비율")])
    lines += [
        "",
        "## 2. 2026-10 안성 산모 사례 재실행 (현재 데이터)",
        "",
        f"출발지: {r['origin']} · 환자: 34세 여, 임신 35주, 조기양막파수 의심, Pre-KTAS 2 · "
        "필요 역량: 분만실, 응급 산과 수술, 신생아 중환자실",
        "",
    ]
    lines.append(f"받을 수 있는 병원 {r['eligible']}곳 / 전체 {r['hospitals']}곳")
    lines.append("")
    if r["candidates"]:
        lines += _table(r["candidates"], [("rank", "순위"), ("hospital", "병원"), ("region", "시도"),
                                          ("km", "직선거리 km"), ("road_min", "도로 추정(분)"),
                                          ("air_min", "헬기 추정(분)"), ("er_beds", "응급실 가용"),
                                          ("feed_age_min", "갱신(분 전)")])
    else:
        lines.append("**받을 수 있는 병원이 없습니다.** " + r["escalation"])
    lines += ["", "제외 사유: " + (", ".join(f"{k} {v}곳" for k, v in r["excluded"].items()) or "없음")]
    if r["missing_capabilities"]:
        lines.append("부족한 역량 (병원 수): " + ", ".join(f"{k} {v}" for k, v in
                                                     sorted(r["missing_capabilities"].items(), key=lambda kv: -kv[1])))
    if r["safety_flags"]:
        lines.append("안전 플래그: " + ", ".join(r["safety_flags"]))
    if r["designation"]:
        lines.append("상황실 지정 요청 권고: " + r["designation"])
    lines += [
        "",
        "## 해석할 때 주의",
        "",
        "- 지금 보고된 데이터로 계산했습니다. 사건 당일 새벽의 병원 상황을 재현한 것이 아닙니다.",
        "- '가능'은 병원이 스스로 보고한 값이며 실제 수용을 보장하지 않습니다. 수용률·응답 시간은 가정값입니다.",
        "- 도로 시간은 직선거리 × 1.3 ÷ 45km/h, 헬기는 준비 15분 + 직선거리 ÷ 200km/h로 추정했습니다.",
        "- 정보미제공을 '없음'으로 처리하므로, 보고율이 낮은 지역은 후보가 실제보다 적게 나올 수 있습니다.",
    ]
    return "\n".join(lines) + "\n"
