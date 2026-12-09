"""Real-data check helpers, exercised with synthetic responses in the provider's format."""

import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from synapse_h.live_check import ANSEONG, capability_rates, quality_by_region, render_report, replay_anseong
from synapse_h.public_feed import KST, NEMCClient, load_regions, sample_client

ROOT = Path(__file__).resolve().parents[1]


def _xml(items):
    body = "".join("<item>" + "".join(f"<{k}>{v}</{k}>" for k, v in it.items()) + "</item>" for it in items)
    return (f"<response><header><resultCode>00</resultCode></header><body><items>{body}</items>"
            f"<totalCount>{len(items)}</totalCount></body></response>")


def two_region_client():
    fresh = (datetime.now(KST) - timedelta(minutes=5)).strftime("%Y%m%d%H%M%S")
    data = {
        "가도": {"dir": [{"hpid": "A1", "dutyName": "가병원", "wgs84Lat": "37.0", "wgs84Lon": "127.0"}],
                 "beds": [{"hpid": "A1", "hvec": "2", "hvidate": fresh}], "sev": []},
        "나도": {"dir": [{"hpid": "B1", "dutyName": "나병원", "wgs84Lat": "35.8", "wgs84Lon": "127.1"}],
                 "beds": [{"hpid": "B1", "hvec": "1", "hvidate": fresh}],
                 "sev": [{"hpid": "B1", "MKioskTy15": "Y", "MKioskTy16": "Y", "MKioskTy17": "Y"}]},
    }

    def fetch(url, params):
        op = url.rsplit("/", 1)[-1]
        region = params.get("Q0") or params.get("STAGE1")
        part = {"getEgytListInfoInqire": "dir", "getEmrrmRltmUsefulSckbdInfoInqire": "beds",
                "getSrsillDissAceptncPosblInfoInqire": "sev", "getStrmListInfoInqire": "trauma"}[op]
        return _xml(data[region].get(part, []))

    return NEMCClient("k", fetch=fetch)


def test_regions_share_one_map_and_keep_their_region():
    snap = load_regions(two_region_client(), ["가도", "나도"], extra_origins={ANSEONG[0]: ANSEONG[1:]})
    assert snap.regions == {"A1": "가도", "B1": "나도"}
    a, b = (next(h for h in snap.hospitals if h.id == i) for i in ("A1", "B1"))
    assert 120 < ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5 < 140  # ~133 km apart
    assert ANSEONG[0] in snap.origins


def test_replay_finds_the_far_capable_hospital():
    snap = load_regions(two_region_client(), ["가도", "나도"], extra_origins={ANSEONG[0]: ANSEONG[1:]})
    r = replay_anseong(snap)
    assert [c["hospital"] for c in r["candidates"]] == ["나병원"] and r["eligible"] == 1
    assert r["candidates"][0]["air_min"] < r["candidates"][0]["road_min"]
    assert "필수 역량 없음" in r["excluded"]


def test_quality_and_rates_on_the_bundled_sample():
    snap = load_regions(sample_client(), ["경기도"])
    q = quality_by_region(snap)
    assert q[0]["hospitals"] == 6 and q[0]["excluded_stale"] == 1
    labels = [r["capability"] for r in capability_rates(snap)]
    assert len(labels) == len(set(labels))


def test_report_and_script_run_offline(tmp_path):
    snap = load_regions(sample_client(), ["경기도"], extra_origins={ANSEONG[0]: ANSEONG[1:]})
    text = render_report(snap, ["경기도"], "sample", snap.fetched_at)
    assert "안성" in text and "데이터 품질" in text and "합성 샘플" in text
    out = subprocess.run([sys.executable, "scripts/live_data_check.py", "--sample", "--out", str(tmp_path)],
                         cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 0 and (tmp_path / "live_data_report.md").exists()
    missing_key = subprocess.run([sys.executable, "scripts/live_data_check.py", "--out", str(tmp_path)],
                                 cwd=ROOT, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
    assert missing_key.returncode != 0 and "DATA_GO_KR_SERVICE_KEY" in missing_key.stderr


def test_pathway_replay_counts_strict_and_call_first_candidates(tmp_path):
    from synapse_h.live_check import replay_pathways

    client = sample_client()
    overrides = {i["hpid"]: {"trauma_surgery"} for i in client.trauma_centers("경기도")}
    assert overrides == {"X9000003": {"trauma_surgery"}}
    snap = load_regions(client, ["경기도"], capability_overrides=overrides, extra_origins={ANSEONG[0]: ANSEONG[1:]})
    rows = {r["pathway"]: r for r in replay_pathways(snap)}
    assert rows["중증 외상"]["eligible"] == 1 and rows["중증 외상"]["top"] == "가상 서부대학교병원"
    for r in rows.values():
        assert r["eligible"] == r["strict"] + r["needs_call"]
    out = subprocess.run([sys.executable, "scripts/live_data_check.py", "--sample", "--out", str(tmp_path)],
                         cwd=ROOT, capture_output=True, text=True)
    report = (tmp_path / "live_data_report.md").read_text(encoding="utf-8")
    assert out.returncode == 0 and "경로별 후보" in report and "외상센터 목록" in report and "1곳" in report
