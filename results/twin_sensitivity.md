# Digital twin sensitivity (synthetic)

`python scripts/run_twin_sensitivity.py` · 20,000 paired episodes × 10 seeds (2026–2035) per setting · Python 3.13.18, numpy 2.5.4, pandas 3.0.6, scipy 1.18.1.

Values are Synapse-H minus nearest appropriate, with 95% CIs. A negative time means Synapse-H was faster. One assumption changes per row and the rest stay at the baseline.

| Variable | Setting | First-choice gain (pp) | Confirmation + travel (min) |
|---|---|---|---|
| Baseline | — | +5.5 [+5.3, +5.7] | -0.14 [-0.15, -0.12] |
| Prediction error (logit SD) | 0.0 | +5.5 [+5.4, +5.6] | -0.14 [-0.15, -0.13] |
| Prediction error (logit SD) | 1.0 | +4.9 [+4.7, +5.1] | -0.05 [-0.07, -0.03] |
| Prediction error (logit SD) | 2.0 | +4.0 [+3.9, +4.2] | +0.11 [+0.09, +0.13] |
| Unexplained variation (logit SD) | 0.0 | +5.8 [+5.6, +6.0] | -0.15 [-0.17, -0.14] |
| Unexplained variation (logit SD) | 1.5 | +4.5 [+4.3, +4.7] | -0.07 [-0.10, -0.05] |
| Stale load reports (probability) | 0.0 | +5.7 [+5.6, +5.9] | -0.19 [-0.21, -0.17] |
| Stale load reports (probability) | 0.3 | +5.2 [+5.0, +5.4] | -0.10 [-0.11, -0.08] |
| Stale load reports (probability) | 0.5 | +4.8 [+4.7, +5.0] | -0.06 [-0.08, -0.05] |
| Contact penalty (min per failed call) | 3.0 | +5.5 [+5.3, +5.7] | +0.09 [+0.08, +0.09] |
| Contact penalty (min per failed call) | 4.0 | +5.5 [+5.3, +5.7] | +0.01 [0.00, +0.02] |
| Contact penalty (min per failed call) | 6.0 (baseline) | +5.5 [+5.3, +5.7] | -0.14 [-0.15, -0.12] |
| Contact penalty (min per failed call) | 9.0 | +5.5 [+5.3, +5.7] | -0.36 [-0.38, -0.34] |
| Contact penalty (min per failed call) | 12.0 | +5.5 [+5.3, +5.7] | -0.59 [-0.61, -0.56] |
| Travel surface | urban (baseline) | +5.5 [+5.3, +5.7] | -0.14 [-0.15, -0.12] |
| Travel surface | mixed | +4.0 [+3.8, +4.1] | -0.09 [-0.11, -0.08] |
| Travel surface | rural | +2.7 [+2.6, +2.7] | -0.06 [-0.07, -0.05] |
| Regional congestion (mean shift) | -0.5 | +4.9 [+4.7, +5.1] | 0.00 [-0.02, +0.01] |
| Regional congestion (mean shift) | 0.0 (baseline) | +5.5 [+5.3, +5.7] | -0.14 [-0.15, -0.12] |
| Regional congestion (mean shift) | 0.5 | +5.5 [+5.4, +5.6] | -0.25 [-0.26, -0.23] |
| Regional congestion (mean shift) | 1.0 | +4.8 [+4.7, +5.0] | -0.31 [-0.32, -0.29] |
| Regional congestion (mean shift) | 1.5 | +3.8 [+3.7, +3.9] | -0.31 [-0.33, -0.30] |
| Weight: travel (halved, doubled) | 0.5 | +8.4 [+8.3, +8.6] | +0.21 [+0.19, +0.23] |
| Weight: travel (halved, doubled) | 2.0 | +2.8 [+2.6, +2.9] | -0.14 [-0.15, -0.13] |
| Weight: refusal risk (halved, doubled) | 0.5 | +3.7 [+3.6, +3.8] | -0.14 [-0.15, -0.13] |
| Weight: refusal risk (halved, doubled) | 2.0 | +7.8 [+7.7, +8.0] | 0.00 [-0.02, +0.01] |
| Weight: load (halved, doubled) | 0.25 | +4.6 [+4.5, +4.8] | -0.14 [-0.15, -0.13] |
| Weight: load (halved, doubled) | 1.0 | +6.8 [+6.7, +7.0] | -0.08 [-0.10, -0.07] |
| Weight: uncertainty (halved, doubled) | 0.5 | +5.5 [+5.3, +5.7] | -0.17 [-0.18, -0.15] |
| Weight: uncertainty (halved, doubled) | 2.0 | +5.4 [+5.2, +5.5] | -0.05 [-0.06, -0.03] |

Not tested yet: missing pathways or closed sites, mass-casualty demand, and fairness between patient groups.

The confidence interval reflects simulation randomness only, not whether the model assumptions are right. See `synapse_h/twin.py` for every assumption.
