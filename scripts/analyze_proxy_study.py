"""Analyse the stored snapshots of the proxy study (protocol: docs/STUDY_PUBLIC_PROXY.md).

    python scripts/analyze_proxy_study.py --in snapshots --out study-out
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from synapse_h.proxy_study import evaluate, read_records, render, summarize  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", default="snapshots")
    ap.add_argument("--out", default="study-out")
    args = ap.parse_args()
    paths = sorted(Path(args.src).rglob("snapshot_*.json.gz"))
    if not paths:
        sys.exit(f"{args.src}에 스냅샷이 없습니다.")
    records = read_records(paths)
    rows = evaluate(records)
    summary = summarize(rows)
    report = render(summary, len(records), records[0]["t"][:16], records[-1]["t"][:16])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "proxy_study_report.md").write_text(report, encoding="utf-8")
    (out / "proxy_study_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(report)
    print(report)


if __name__ == "__main__":
    main()
