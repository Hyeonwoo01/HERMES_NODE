"""Reproduce the digital-twin sensitivity table (Table 37 of business plan v2.1).

    python scripts/run_twin_sensitivity.py            # default: 20,000 episodes x 10 seeds per setting
    python scripts/run_twin_sensitivity.py --episodes 1000 --reps 2 --out /tmp/twin

Changes one assumption at a time from the baseline in synapse_h/twin.py and compares both
policies on the same synthetic episodes. Writes results/twin_sensitivity.json (all metrics)
and results/twin_sensitivity.md (the table).
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import scipy  # noqa: E402

from run_twin_experiment import git_commit  # noqa: E402
from synapse_h.twin import TwinParams, replicate, replicate_summary  # noqa: E402

BASE = TwinParams()
WEIGHTS = {"travel": "w_travel", "refusal risk": "w_rejection", "load": "w_load", "uncertainty": "w_uncertainty"}
# (row label, TwinParams field, values tested)
VARIABLES = [
    ("Prediction error (logit SD)", "model_error", (0.0, 1.0, 2.0)),
    ("Unexplained variation (logit SD)", "latent_noise", (0.0, 1.5)),
    ("Stale load reports (probability)", "stale_prob", (0.0, 0.3, 0.5)),
    ("Contact penalty (min per failed call)", "failed_contact_min", (3.0, 4.0, 6.0, 9.0, 12.0)),
    ("Travel surface", "travel_surface", ("urban", "mixed", "rural")),
    ("Regional congestion (mean shift)", "congestion_mean", (-0.5, 0.0, 0.5, 1.0, 1.5)),
    *((f"Weight: {name} (halved, doubled)", field, (getattr(BASE, field) / 2, getattr(BASE, field) * 2))
      for name, field in WEIGHTS.items()),
]


def run(job: tuple[TwinParams, int]) -> dict[str, list[float]]:
    """Synapse-H minus nearest appropriate per metric: mean, then the 95% CI across seeds."""
    params, reps = job
    summary = replicate_summary(replicate(params, reps))
    return {r.metric: [r.mean_diff, r.ci_low, r.ci_high] for r in summary.itertuples()}


def signed(value: float, digits: int) -> str:
    text = f"{value:+.{digits}f}"
    return text if float(text) else text[1:]  # a rounded zero carries no sign


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", type=int, default=BASE.n_episodes)
    ap.add_argument("--reps", type=int, default=10)
    ap.add_argument("--out", default=str(ROOT / "results"))
    args = ap.parse_args()

    base = replace(BASE, n_episodes=args.episodes)
    settings = [("Baseline", None, None, base)]
    settings += [(label, field, value, replace(base, **{field: value}))
                 for label, field, values in VARIABLES for value in values]
    unique = list(dict.fromkeys(params for *_, params in settings))  # the baseline appears in several rows
    with ProcessPoolExecutor() as pool:
        results = dict(zip(unique, pool.map(run, [(params, args.reps) for params in unique])))

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    versions = {"python": platform.python_version(), "numpy": np.__version__,
                "pandas": pd.__version__, "scipy": scipy.__version__}
    record = {
        "description": "Synthetic digital twin: Synapse-H minus nearest-appropriate, one assumption changed at a "
                       "time. Each metric lists the mean difference and its 95% CI across seeds. "
                       "No patient data; not clinical validation.",
        "code_commit": git_commit(),
        "environment": versions,
        "baseline_params": asdict(base),
        "n_seeds": args.reps,
        "settings": [{"variable": label, "field": field, "value": value, "difference": results[params]}
                     for label, field, value, params in settings],
    }
    (out / "twin_sensitivity.json").write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    lines = [
        "# Digital twin sensitivity (synthetic)",
        "",
        f"`python scripts/run_twin_sensitivity.py` · {base.n_episodes:,} paired episodes × {args.reps} seeds "
        f"({base.seed}–{base.seed + args.reps - 1}) per setting · Python {versions['python']}, "
        f"numpy {versions['numpy']}, pandas {versions['pandas']}, scipy {versions['scipy']}.",
        "",
        "Values are Synapse-H minus nearest appropriate, with 95% CIs. A negative time means Synapse-H was faster. "
        "One assumption changes per row and the rest stay at the baseline.",
        "",
        "| Variable | Setting | First-choice gain (pp) | Confirmation + travel (min) |",
        "|---|---|---|---|",
    ]
    for label, field, value, params in settings:
        first = [x * 100 for x in results[params]["first_accept"]]
        total = results[params]["conf_plus_travel"]
        setting = "—" if field is None else str(value) + (" (baseline)" if params == base else "")
        lines.append(f"| {label} | {setting} | "
                     f"{signed(first[0], 1)} [{signed(first[1], 1)}, {signed(first[2], 1)}] | "
                     f"{signed(total[0], 2)} [{signed(total[1], 2)}, {signed(total[2], 2)}] |")
    lines += ["", "Not tested yet: missing pathways or closed sites, mass-casualty demand, and fairness between "
              "patient groups.", "",
              "The confidence interval reflects simulation randomness only, not whether the model "
              "assumptions are right. See `synapse_h/twin.py` for every assumption."]
    (out / "twin_sensitivity.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
