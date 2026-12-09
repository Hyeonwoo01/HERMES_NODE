"""Store one snapshot of the live public emergency feed for the proxy study.

    DATA_GO_KR_SERVICE_KEY=<key> python scripts/collect_snapshot.py --out snapshots

Run every 30 minutes by .github/workflows/proxy-collect.yml. Stops collecting after
STUDY_END (YYYY-MM-DD, Korean date). Stores public hospital data only.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from synapse_h.proxy_study import ORIGINS, make_record, write_record  # noqa: E402
from synapse_h.public_feed import KST, NEMCClient, PublicFeedError, load_regions, sample_client  # noqa: E402

DEFAULT_REGIONS = "경기도,서울특별시,충청남도,충청북도,전북특별자치도"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--regions", default=DEFAULT_REGIONS)
    ap.add_argument("--out", default="snapshots")
    ap.add_argument("--sample", action="store_true", help="합성 응답으로 동작 확인")
    args = ap.parse_args()

    end = os.environ.get("STUDY_END", "").strip()
    today = datetime.now(KST).date()
    if end and today > date.fromisoformat(end):
        print(f"수집 기간이 끝났습니다 (STUDY_END={end}).")
        return

    regions = [r.strip() for r in args.regions.split(",") if r.strip()]
    if args.sample:
        client, regions = sample_client(), regions[:1]
    else:
        key = os.environ.get("DATA_GO_KR_SERVICE_KEY", "").strip()
        if not key:
            sys.exit("DATA_GO_KR_SERVICE_KEY 환경변수가 없습니다.")
        client = NEMCClient(key)

    now = datetime.now(timezone.utc)
    try:
        snap = load_regions(client, regions, now=now, extra_origins=ORIGINS)
    except (PublicFeedError, OSError) as exc:
        sys.exit(f"공공데이터를 불러오지 못했습니다: {exc}")
    messages = []
    for sido in regions:
        try:
            messages += client.messages(sido)
        except (PublicFeedError, OSError) as exc:
            snap.notes.append(f"{sido} 메시지 조회 실패: {exc}")
    path = write_record(make_record(snap, messages), Path(args.out))
    print(f"{path.name}: 병원 {len(snap.hospitals)}곳, 메시지 {len(messages)}건, " + " · ".join(snap.notes))
    # Field names and type codes only (no message text), to check the message format in the CI log.
    keys = Counter(k for m in messages for k in m)
    codes = Counter(str(m.get("symTypCod", "")).strip() for m in messages)
    print("메시지 필드:", ", ".join(f"{k}({n})" for k, n in keys.most_common()))
    print("메시지 유형:", ", ".join(f"{k or '-'}({n})" for k, n in codes.most_common(15)))


if __name__ == "__main__":
    main()
