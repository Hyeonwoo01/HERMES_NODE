"""Prospective proxy study on the live public emergency feed (protocol: docs/STUDY_PUBLIC_PROXY.md).

Every 30 minutes a snapshot of the feed is stored. For each snapshot, origin and
pathway, two hospitals are picked from the same eligible set:

* engine  — the ranking engine's rank 1 (unchanged engine, default weights)
* nearest — the eligible hospital with the shortest estimated road time,
            a stand-in for "call the nearest capable hospital first"

The outcome is whether the picked hospital is still usable 30 and 60 minutes
later: present in the feed, fresh, beds available, required capabilities still
reported, and no hospital-posted message blocking that pathway. This is a
proxy. Staying "usable" in the feed is not the same as accepting a patient.
"""

from __future__ import annotations

import bisect
import gzip
import json
import random
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from .data import travel_minutes
from .intake import build_case
from .models import Hospital, Origin
from .optimizer import eligibility, needs_verification, rank_destinations
from .public_feed import KST, Snapshot

ORIGINS = {
    "ANSEONG": ("경기 안성시청 부근", 37.0079, 127.2797),
    "SEOUL": ("서울시청 부근", 37.5663, 126.9779),
    "CHEONGJU": ("충북 청주시청 부근", 36.6424, 127.4890),
}
CASES = {
    "stroke": dict(age=72, sex="male", pathway="stroke", ktas=2, onset_min=43, sbp=160, dbp=90, hr=92, spo2=96),
    "stemi": dict(age=58, sex="male", pathway="stemi", ktas=2, onset_min=120, sbp=100, dbp=70, hr=110, spo2=94),
    "trauma": dict(age=40, sex="male", pathway="trauma", ktas=1, onset_min=25, sbp=82, dbp=50, hr=128, spo2=91,
                   gcs=7),
    "gi_bleed": dict(age=55, sex="female", pathway="gi_bleed", ktas=2, onset_min=90, sbp=96, dbp=60, hr=118,
                     spo2=97),
    "obstetric": dict(age=34, sex="female", pathway="obstetric", ktas=2, onset_min=40, sbp=118, dbp=72, hr=96,
                      spo2=98),
}
# Message type codes (symTypCod) that block a pathway. The code table follows the provider's guide as
# used by two open-source clients; confirm against the current guide. Y000 (about 70% of messages) is a
# general emergency-room notice whose text often concerns one department (e.g. paediatrics), so it does
# not block every pathway (protocol change 2026-12-15). Trauma has no pathway code in this feed.
BLOCKING_CODES = {
    "stroke": {"Y0020"},
    "stemi": {"Y0010"},
    "trauma": set(),
    "gi_bleed": {"Y0081"},
    "obstetric": {"Y0100", "Y0111", "Y0112"},
}
HORIZONS_MIN = (30, 60)
MATCH_TOLERANCE_MIN = 12  # a follow-up snapshot must be this close to t + horizon


# ---- snapshot records -------------------------------------------------------

def make_record(snap: Snapshot, messages: list[dict]) -> dict:
    """A self-contained, JSON-serialisable snapshot (public data only)."""
    return {
        "t": snap.fetched_at.isoformat(),
        "hospitals": [{
            "id": h.id, "name": h.name, "tier": h.tier, "x": h.x, "y": h.y,
            "capabilities": sorted(h.capabilities), "unverified": sorted(h.unverified),
            "beds": h.beds_available, "load": h.load, "feed_age_min": h.feed_age_min,
            "region": snap.regions.get(h.id, ""),
        } for h in snap.hospitals],
        "origins": {k: {"name": snap.origins[k].name, "x": snap.origins[k].x, "y": snap.origins[k].y}
                    for k in ORIGINS if k in snap.origins},
        "messages": [{k: v for k, v in m.items() if k == "hpid" or k.startswith("sym")} for m in messages],
        "notes": list(snap.notes),
    }


def write_record(record: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    t = datetime.fromisoformat(record["t"]).astimezone(KST)
    path = out_dir / f"snapshot_{t:%Y%m%dT%H%M}.json.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False)
    return path


def read_records(paths) -> list[dict]:
    records = []
    for p in sorted(paths):
        with gzip.open(p, "rt", encoding="utf-8") as f:
            records.append(json.load(f))
    return sorted(records, key=lambda r: r["t"])


def hospitals_of(record: dict) -> list[Hospital]:
    return [Hospital(h["id"], h["name"], h["tier"], h["x"], h["y"], frozenset(h["capabilities"]),
                     beds_available=h["beds"], hist_accept_rate=0.70, load=h["load"], confirm_delay_min=6.0,
                     feed_age_min=h["feed_age_min"], unverified=frozenset(h["unverified"]))
            for h in record["hospitals"]]


def _parse_kst(v) -> datetime | None:
    try:
        return datetime.strptime(str(v).strip(), "%Y%m%d%H%M%S").replace(tzinfo=KST)
    except ValueError:
        return None


def blocked(record: dict, hpid: str, pathway: str) -> bool:
    """True when the hospital has a message blocking this pathway in force at the record's time."""
    t = datetime.fromisoformat(record["t"])
    for m in record["messages"]:
        if m.get("hpid") != hpid or str(m.get("symTypCod", "")).strip() not in BLOCKING_CODES[pathway]:
            continue
        start = _parse_kst(m.get("symBlkSttDtm", ""))
        end = _parse_kst(m.get("symBlkEndDtm", ""))
        if (start is None or start <= t) and (end is None or t <= end):
            return True
    return False


# ---- decisions and outcomes -------------------------------------------------

def decide(record: dict, origin_id: str, pathway: str, hospitals: list[Hospital] | None = None) -> dict | None:
    """Engine rank 1 and nearest eligible hospital for one snapshot, origin and pathway."""
    o = record["origins"][origin_id]
    origin = Origin(origin_id, o["name"], o["x"], o["y"])
    hospitals = hospitals if hospitals is not None else hospitals_of(record)
    case = build_case(f"{origin_id}-{pathway}", origin_id, CASES[pathway])
    t = datetime.fromisoformat(record["t"]).astimezone(KST)
    rec = rank_destinations(case, hospitals, origin, hour=t.hour, top_k=1)
    eligible = [h for h in hospitals if eligibility(case, h) is None]
    if not rec.options or not eligible:
        return None
    engine = rec.options[0].hospital
    nearest = min(eligible, key=lambda h: travel_minutes(origin, h))
    return {
        "t": record["t"], "origin": origin_id, "pathway": pathway, "hour": t.hour,
        "engine": engine.id, "nearest": nearest.id, "same": engine.id == nearest.id,
        "engine_road": travel_minutes(origin, engine), "nearest_road": travel_minutes(origin, nearest),
        "engine_unverified": bool(needs_verification(case, engine)),
        "engine_blocked_now": blocked(record, engine.id, pathway),
        "nearest_blocked_now": blocked(record, nearest.id, pathway),
        "candidates": len(eligible),
    }


def usable(record: dict, hpid: str, pathway: str, by_id: dict[str, Hospital] | None = None) -> bool:
    by_id = by_id if by_id is not None else {x.id: x for x in hospitals_of(record)}
    h = by_id.get(hpid)
    if h is None:
        return False
    case = build_case("follow-up", "ANY", CASES[pathway])
    return eligibility(case, h) is None and not blocked(record, hpid, pathway)


def _follow_up(times: list[datetime], t: datetime, minutes: int) -> int | None:
    """Index of the snapshot closest to t + minutes, if within the matching tolerance."""
    target = t + timedelta(minutes=minutes)
    i = bisect.bisect_left(times, target)
    best = min((j for j in (i - 1, i) if 0 <= j < len(times)), key=lambda j: abs(times[j] - target), default=None)
    if best is not None and abs(times[best] - target) <= timedelta(minutes=MATCH_TOLERANCE_MIN):
        return best
    return None


def evaluate(records: list[dict]) -> list[dict]:
    records = sorted(records, key=lambda r: r["t"])
    times = [datetime.fromisoformat(r["t"]) for r in records]
    hospitals = [hospitals_of(r) for r in records]
    by_id = [{h.id: h for h in hs} for hs in hospitals]
    rows = []
    for i, rec in enumerate(records):
        for origin_id in rec["origins"]:
            for pathway in CASES:
                d = decide(rec, origin_id, pathway, hospitals[i])
                if d is None:
                    continue
                for h in HORIZONS_MIN:
                    j = _follow_up(times, times[i], h)
                    ok = (lambda hid: None) if j is None else (
                        lambda hid, j=j: usable(records[j], hid, pathway, by_id[j]))
                    d[f"engine_ok_{h}"] = ok(d["engine"])
                    d[f"nearest_ok_{h}"] = ok(d["nearest"])
                rows.append(d)
    return rows


# ---- summary ----------------------------------------------------------------

def _day(row: dict) -> str:
    return datetime.fromisoformat(row["t"]).astimezone(KST).strftime("%Y-%m-%d")


def paired_difference(rows: list[dict], horizon: int, n_boot: int = 2000, seed: int = 2026) -> dict:
    """Engine minus nearest retention, with a bootstrap over days (decisions within a day are correlated)."""
    pairs = [r for r in rows if r[f"engine_ok_{horizon}"] is not None and r[f"nearest_ok_{horizon}"] is not None]
    if not pairs:
        return {"n": 0, "days": 0, "engine": None, "nearest": None, "diff": None, "low": None, "high": None}
    by_day = defaultdict(list)
    for r in pairs:
        by_day[_day(r)].append(r)

    def rates(sample):
        e = sum(r[f"engine_ok_{horizon}"] for r in sample) / len(sample)
        n = sum(r[f"nearest_ok_{horizon}"] for r in sample) / len(sample)
        return e, n

    e, n = rates(pairs)
    rng = random.Random(seed)
    days = list(by_day)
    diffs = []
    for _ in range(n_boot):
        sample = [r for d in (rng.choice(days) for _ in days) for r in by_day[d]]
        be, bn = rates(sample)
        diffs.append(be - bn)
    diffs.sort()
    return {"n": len(pairs), "days": len(days), "engine": e, "nearest": n, "diff": e - n,
            "low": diffs[int(0.025 * n_boot)], "high": diffs[int(0.975 * n_boot) - 1]}


def summarize(rows: list[dict]) -> dict:
    def subset(pred):
        return [r for r in rows if pred(r)]

    groups = {"all": rows, "night (22–07 KST)": subset(lambda r: r["hour"] >= 22 or r["hour"] < 7),
              "day (07–22 KST)": subset(lambda r: 7 <= r["hour"] < 22)}
    groups.update({f"pathway: {p}": subset(lambda r, p=p: r["pathway"] == p) for p in CASES})
    differ = [r for r in rows if not r["same"]]
    return {
        "decisions": len(rows),
        "same_pick_rate": (len(rows) - len(differ)) / len(rows) if rows else None,
        "mean_extra_road_min": (sum(r["engine_road"] - r["nearest_road"] for r in differ) / len(differ))
        if differ else None,
        "engine_unverified_rate": sum(r["engine_unverified"] for r in rows) / len(rows) if rows else None,
        "blocked_at_pick": {"engine": sum(r["engine_blocked_now"] for r in rows),
                            "nearest": sum(r["nearest_blocked_now"] for r in rows)},
        "groups": {name: {h: paired_difference(g, h) for h in HORIZONS_MIN} for name, g in groups.items()},
        "differing_only": {h: paired_difference(differ, h) for h in HORIZONS_MIN},
    }


def render(summary: dict, n_snapshots: int, first: str | None, last: str | None) -> str:
    def pct(v):
        return "—" if v is None else f"{v:.1%}"

    def pp(v):
        return "—" if v is None else f"{v * 100:+.1f}%p"

    lines = [
        "# 공개 데이터 대리 지표 실험 결과",
        "",
        f"- 스냅샷 {n_snapshots}개 ({first or '—'} ~ {last or '—'}), 결정 {summary['decisions']}건 "
        f"(출발지 {len(ORIGINS)}곳 × 경로 {len(CASES)}개 × 시점)",
        f"- 엔진 1순위와 가장 가까운 병원이 같은 비율: {pct(summary['same_pick_rate'])}",
        "- 둘이 다를 때 엔진 쪽 추가 도로 시간 평균: "
        + ("—" if summary["mean_extra_road_min"] is None else f"{summary['mean_extra_road_min']:+.1f}분"),
        f"- 엔진 1순위가 '통화로 확인' 후보인 비율: {pct(summary['engine_unverified_rate'])}",
        f"- 고른 시점에 이미 수용 불가 메시지가 있던 경우: 엔진 {summary['blocked_at_pick']['engine']}건, "
        f"가장 가까운 병원 {summary['blocked_at_pick']['nearest']}건",
        "",
        "## 30·60분 뒤에도 받을 수 있는 상태로 남은 비율",
        "",
        "| 묶음 | 시점 | 결정 수 | 일수 | 엔진 1순위 | 가장 가까운 병원 | 차이 (일 단위 부트스트랩 95% CI) |",
        "|---|---|---|---|---|---|---|",
    ]
    rows = [("두 정책이 다른 결정만", summary["differing_only"])] + list(summary["groups"].items())
    for name, by_h in rows:
        for h, r in by_h.items():
            ci = "—" if r["low"] is None else f"{pp(r['diff'])} [{pp(r['low'])}, {pp(r['high'])}]"
            lines.append(f"| {name} | +{h}분 | {r['n']} | {r['days']} | {pct(r['engine'])} | {pct(r['nearest'])} | {ci} |")
    lines += [
        "",
        "## 해석할 때 주의",
        "",
        "- '받을 수 있는 상태'는 공공데이터 보고 기준(병상, 수용 가능 항목, 수용 불가 메시지)이며 실제 수용이 아닙니다.",
        "- 엔진은 수용 불가 메시지를 아직 순위에 쓰지 않습니다. 두 정책 모두 같은 후보 집합에서 고릅니다.",
        "- 같은 날의 결정은 서로 연관되어 있어 신뢰구간은 날짜 단위로 다시 뽑아 계산했습니다. 일수가 적으면 구간이 넓습니다.",
        "- 수집 기간의 계절·휴일 영향이 결과에 섞일 수 있습니다.",
    ]
    return "\n".join(lines) + "\n"


def with_time(snap: Snapshot, when: datetime) -> Snapshot:
    """Copy of a snapshot stamped with another time (used to build test series)."""
    return replace(snap, fetched_at=when)
