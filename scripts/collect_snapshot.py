"""Store one snapshot of the live public emergency feed for the proxy study.

    DATA_GO_KR_SERVICE_KEY=<key> python scripts/collect_snapshot.py --out snapshots

Run by .github/workflows/proxy-collect.yml. GitHub's scheduler skips most runs, so each run
takes a short series (--repeat snapshots, --interval-min apart) to make sure the +30 and
+60 minute follow-ups exist. Stops collecting after STUDY_END (YYYY-MM-DD, Korean date).
Stores public hospital data only. Exits with an error only when no snapshot was stored.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from synapse_h.proxy_study import ORIGINS, make_record, write_record  # noqa: E402
from synapse_h.public_feed import BASE_URL, KST, NEMCClient, PublicFeedError, load_regions, sample_client  # noqa: E402

DEFAULT_REGIONS = "경기도,서울특별시,충청남도,충청북도,전북특별자치도"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--regions", default=DEFAULT_REGIONS)
    ap.add_argument("--out", default="snapshots")
    ap.add_argument("--sample", action="store_true", help="합성 응답으로 동작 확인")
    ap.add_argument("--repeat", type=int, default=1, help="한 번 실행에 저장할 스냅샷 수")
    ap.add_argument("--interval-min", type=float, default=30.0, help="스냅샷 사이 간격 (분)")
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

    stored = 0
    for i in range(args.repeat):
        if i:
            time.sleep(args.interval_min * 60)
        try:
            collect_once(client, regions, Path(args.out))
            stored += 1
        except (PublicFeedError, OSError) as exc:
            print(f"공공데이터를 불러오지 못했습니다 ({i + 1}/{args.repeat}): {exc} | {probe()}", flush=True)
    if not stored:
        sys.exit("저장한 스냅샷이 없습니다.")


def probe(timeout: float = 20.0) -> str:
    """Keyless request to the portal: tells 'unreachable from this runner' from 'slow or refusing the key'."""
    url = BASE_URL + "/getEmrrmRltmUsefulSckbdInfoInqire?numOfRows=1"
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 (fixed https host)
            code = resp.status
    except urllib.error.HTTPError as exc:
        code = exc.code  # 401 without a key means the portal answered
        exc.close()
    except (urllib.error.URLError, OSError) as exc:
        return f"키 없이 접속 확인: 응답 없음 ({type(exc).__name__}, {time.monotonic() - t0:.0f}초)"
    return f"키 없이 접속 확인: HTTP {code} ({time.monotonic() - t0:.1f}초)"


def collect_once(client, regions: list[str], out: Path) -> None:
    snap = load_regions(client, regions, now=datetime.now(timezone.utc), extra_origins=ORIGINS)
    messages = []
    for sido in regions:
        try:
            messages += client.messages(sido)
        except (PublicFeedError, OSError) as exc:
            snap.notes.append(f"{sido} 메시지 조회 실패: {exc}")
    path = write_record(make_record(snap, messages), out)
    print(f"{path.name}: 병원 {len(snap.hospitals)}곳, 메시지 {len(messages)}건, " + " · ".join(snap.notes))
    # Field names, type codes and code names only (no message text), to check the message format in the CI log.
    keys = Counter(k for m in messages for k in m)
    codes = Counter((str(m.get("symTypCod", "")).strip(), str(m.get("symTypCodMag", "")).strip(),
                     str(m.get("symBlkMsgTyp", "")).strip()) for m in messages)
    print("메시지 필드:", ", ".join(f"{k}({n})" for k, n in keys.most_common()))
    print("메시지 유형:", ", ".join(f"{c or '-'} {name} [{typ}]({n})" for (c, name, typ), n in codes.most_common(25)))

if __name__ == "__main__":
    main()
