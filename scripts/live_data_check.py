"""Check real public emergency data and replay the October 2026 Anseong case on it.

    DATA_GO_KR_SERVICE_KEY=<Decoding key> python scripts/live_data_check.py
    python scripts/live_data_check.py --sample          # offline dry run with the bundled synthetic responses

The key comes only from the environment (never a command-line argument, so it does
not end up in shell history or CI logs). Writes <out>/live_data_report.md and
appends it to the GitHub Actions job summary when run in CI. The report holds
aggregate counts and public hospital names only; no patient data is involved.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from synapse_h.live_check import ANSEONG, render_report  # noqa: E402
from synapse_h.public_feed import NEMCClient, PublicFeedError, load_regions, sample_client  # noqa: E402

DEFAULT_REGIONS = "경기도,서울특별시,충청남도,충청북도,전북특별자치도"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--regions", default=DEFAULT_REGIONS, help="시도 이름, 쉼표로 구분")
    ap.add_argument("--out", default="live-out")
    ap.add_argument("--sample", action="store_true", help="번들된 합성 응답으로 실행 (네트워크·키 불필요)")
    args = ap.parse_args()
    regions = [r.strip() for r in args.regions.split(",") if r.strip()]

    if args.sample:
        client, kind = sample_client(), "sample"
        regions = regions[:1]
    else:
        key = os.environ.get("DATA_GO_KR_SERVICE_KEY", "").strip()
        if not key:
            sys.exit("DATA_GO_KR_SERVICE_KEY 환경변수가 없습니다 (data.go.kr Decoding 키).")
        client, kind = NEMCClient(key), "live"

    now = datetime.now(timezone.utc)
    origin = {ANSEONG[0]: ANSEONG[1:]}
    notes, overrides = [], {}
    try:  # trauma-centre designation comes from a separate list operation
        for sido in regions:
            for item in client.trauma_centers(sido):
                if item.get("hpid"):
                    overrides[item["hpid"]] = {"trauma_surgery"}
        notes.append(f"외상센터 목록(getStrmListInfoInqire): {len(overrides)}곳을 외상 수술 역량으로 반영")
    except (PublicFeedError, OSError) as exc:
        notes.append(f"외상센터 목록을 불러오지 못해 외상 역량 없이 계산: {exc}")
    try:
        snap = load_regions(client, regions, now=now, capability_overrides=overrides, extra_origins=origin)
    except PublicFeedError as exc:
        sys.exit(f"공공데이터를 불러오지 못했습니다: {exc}")
    except OSError as exc:
        sys.exit(f"공공데이터포털에 연결하지 못했습니다: {type(exc).__name__}: {getattr(exc, 'reason', exc)}")

    report = render_report(snap, regions, kind, now, notes)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "live_data_report.md").write_text(report, encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(report)
    print(report)


if __name__ == "__main__":
    main()
