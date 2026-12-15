"""Proxy study on stored feed snapshots (synthetic series, no network)."""

import copy
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from synapse_h.proxy_study import (ORIGINS, blocked, decide, evaluate, make_record, paired_difference, read_records,
                                   render, summarize, write_record)
from synapse_h.public_feed import load_regions, sample_client

ROOT = Path(__file__).resolve().parents[1]


def base_record():
    client = sample_client()
    snap = load_regions(client, ["경기도"], extra_origins=ORIGINS)
    return make_record(snap, client.messages("경기도"))


def series(n=5, step_min=30, mutate=None):
    first = base_record()
    t0 = datetime.fromisoformat(first["t"])
    out = []
    for i in range(n):
        r = copy.deepcopy(first)
        r["t"] = (t0 + timedelta(minutes=step_min * i)).isoformat()
        if mutate:
            mutate(r, i)
        out.append(r)
    return out


def test_record_round_trip_and_messages(tmp_path):
    rec = base_record()
    assert set(rec["origins"]) == set(ORIGINS) and rec["messages"][0]["symTypCod"] == "Y0111"
    assert blocked(rec, "X9000001", "obstetric") and not blocked(rec, "X9000001", "stemi")
    path = write_record(rec, tmp_path)
    assert read_records([path])[0]["hospitals"] == rec["hospitals"]



def test_general_emergency_room_notice_does_not_block_every_pathway():
    rec = base_record()
    rec["messages"] = [dict(rec["messages"][0], symTypCod="Y000"), dict(rec["messages"][0], symTypCod="Y0020")]
    assert blocked(rec, "X9000001", "stroke")
    assert not any(blocked(rec, "X9000001", p) for p in ("stemi", "trauma", "gi_bleed", "obstetric"))

def test_decisions_compare_engine_and_nearest_from_the_same_candidates():
    d = decide(base_record(), "ANSEONG", "stemi")
    assert d is not None and d["candidates"] >= 1
    assert d["engine_road"] >= d["nearest_road"]  # nearest is by definition the shortest road time


def test_hospital_that_loses_beds_counts_as_not_usable_later():
    stemi = decide(base_record(), "ANSEONG", "stemi")

    def drop_engine_pick(r, i):
        if i > 0:
            for h in r["hospitals"]:
                if h["id"] == stemi["engine"]:
                    h["beds"] = 0

    rows = [r for r in evaluate(series(mutate=drop_engine_pick))
            if r["pathway"] == "stemi" and r["origin"] == "ANSEONG"]
    assert rows[0]["engine_ok_30"] is False and rows[0]["engine_ok_60"] is False
    assert rows[-1]["engine_ok_30"] is None  # no follow-up after the last snapshot
    if not rows[0]["same"]:
        assert rows[0]["nearest_ok_30"] is True


def test_summary_bootstraps_over_days_and_renders(tmp_path):
    recs = series(n=6)
    for i, r in enumerate(recs):  # spread over two days
        t = datetime.fromisoformat(r["t"]) + timedelta(days=i % 2)
        r["t"] = t.isoformat()
    rows = evaluate(recs)
    s = summarize(rows)
    assert s["decisions"] == len(rows) > 0
    stable = paired_difference(evaluate(series(n=4)), 30)
    assert stable["n"] > 0 and stable["engine"] == stable["nearest"] == 1.0 and stable["diff"] == 0  # nothing changed
    text = render(s, len(recs), recs[0]["t"][:16], recs[-1]["t"][:16])
    assert "대리 지표" in text and "+60분" in text


def test_scripts_run_offline(tmp_path):
    snaps = tmp_path / "snaps"
    for _ in range(2):
        out = subprocess.run([sys.executable, "scripts/collect_snapshot.py", "--sample", "--out", str(snaps)],
                             cwd=ROOT, capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
    ended = subprocess.run([sys.executable, "scripts/collect_snapshot.py", "--sample", "--out", str(snaps)],
                           cwd=ROOT, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "STUDY_END": "2000-01-01"})
    assert ended.returncode == 0 and "끝났습니다" in ended.stdout
    rep = subprocess.run([sys.executable, "scripts/analyze_proxy_study.py", "--in", str(snaps), "--out",
                          str(tmp_path / "out")], cwd=ROOT, capture_output=True, text=True)
    assert rep.returncode == 0, rep.stderr
    assert (tmp_path / "out" / "proxy_study_report.md").exists()
