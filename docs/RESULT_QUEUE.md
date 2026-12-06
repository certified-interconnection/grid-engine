# Queue impact: how much could certified screening speed up PJM's queue?

**This is a calibrated model, not a measurement.** It is a discrete-event simulation of PJM's
interconnection process, calibrated on PJM's own queue file and run forward under the Manual 14H
cycle rules. Every number below is read from `results/queue_impact.json` (written by
`bench/queue_study.py`, 50 seeds, about 1 minute on the laptop). Sources and assumptions:
`data/queue/sources.csv`, `docs/QUEUE_MODEL.md`. Figures: `results/queue_calibration.svg`,
`results/queue_impact.svg`.

## What was reviewed from the earlier session
The unreviewed WIP commit (c7af8ea) had working code but several errors, all fixed in 546aaf5:
the 25% restudy reduction was a no-op (`round(2 * 0.75) = 2`), steady MW per year was averaged over
the years after arrivals stopped, the study-pace fit sat on the edge of its grid, validation compared
2050-horizon outcomes with snapshot-censored data, targets were hard-coded, and several parameters
(540-day study, 15-month construction) had no source that matched them. `data/queue/sources.csv` did
not exist.

## 1. Fitted from PJM's queue file
| quantity | value |
|---|---|
| requests, 2019-2023 arrival rate | 807.0 per year (2008-2017: 275.0 per year) |
| MW per request, 2019-2023 | median 75.0, mean 128.9 (4,000 requests) |
| survival against withdrawal, 2008-2017 hazard | 0.681 at 12 months, 0.431 at 36, 0.287 at 60 |
| hazard fitted to month | 128 (at least 30 at risk), carried forward after |
| study duration from window close (calibrated) | 16.0 months |
| build spread, lognormal sigma (calibrated) | 1.2 (median 26 months from LBNL) |
| viable share (calibrated) | 0.754 |

## 2. Calibration fit, model vs PJM observed (snapshot 2026-11-24, both censored the same way)
Stated tolerance: completion share within 3 pp, medians within 10%.

| cohort | n | completion obs / model | median yrs to operation obs / model | median yrs to withdrawal obs / model | within tolerance |
|---|---|---|---|---|---|
| 2008-2017 (fit) | 2,750 | 0.246 / 0.244 | 3.105 / 3.096 | 1.188 / 1.234 | all three |
| 2008-2012 | 1,344 | 0.217 / 0.242 | 2.951 / 3.189 | 1.276 / 1.295 | all three |
| 2013-2017 | 1,406 | 0.274 / 0.246 | 3.162 / 3.011 | 1.172 / 1.174 | all three |
| 2018-2020 | 2,132 | 0.072 / 0.234 | 2.523 / 2.927 | 1.306 / 1.107 | none |
| 2021-2023 | 2,341 | 0.000 / 0.212 | none served / 2.624 | 1.478 / 0.985 | none |

- Spread not reproduced: the 2008-2017 quartiles of time to operation are 1.70 and 5.10 years
  observed, 2.42 and 4.30 in the model (one study length per window, no project-size effect).
- 2018+ cohorts fail: the process that served 2008-2017 would have connected 23.4% of 2018-2020
  requests by now; PJM connected 7.2%. Reproducing 7.2% (model 6.9%) takes 60 months of study from
  window close instead of 16. That is the backlog the Manual 14H reform targets.
- External check (not fitted, all US regions, not PJM-specific): the forward Manual 14H baseline gives
  a median of 3.749 years (45 months) from request to agreement and 5.25 years to operation; LBNL
  Queued Up 2026 reports a median of 45 months request to agreement in 2025 and 5 years request to
  operation for 2025 builds.

## 3. Counterfactuals (Manual 14H forward model, 50 seeds)
Baseline: median 5.25 years request to operation [4.97, 5.65 over seeds, 5th to 95th pct], median
3.75 years to agreement, completion share 0.170, 17,600 MW per year reaching operation [15,795, 19,200],
cycle every 18.9 months, 1.56 restudy overruns per cycle.

Change vs baseline, mean [5th, 95th percentile of the per-seed change]:

| scenario | median yrs to operation | change | completion share change (pp) | MW per year change |
|---|---|---|---|---|
| study 2x faster | 4.09 | -21.9% [-25.4, -18.6] | +3.8 [3.2, 4.6] | +23.1% [13.1, 33.3] |
| study 4.3x faster | 3.60 | -31.3% [-35.4, -28.1] | +5.8 [5.0, 6.9] | +34.9% [25.3, 48.1] |
| 25% fewer restudies | 4.92 | -6.3% [-10.3, -2.3] | +1.0 [0.3, 1.7] | +6.6% [0.8, 14.6] |
| 50% fewer restudies | 4.57 | -12.9% [-18.8, -7.4] | +2.2 [1.2, 3.3] | +13.3% [4.7, 25.1] |
| 10% fewer speculative entries | 5.25 | 0.0% | +0.4 [0.4, 0.5] | 0.0% |
| 25% fewer speculative entries | 5.25 | 0.0% | +1.1 [1.0, 1.2] | 0.0% |
| combined conservative (2x, 25%, 10%) | 3.95 | -24.7% [-29.0, -20.3] | +4.9 [4.0, 6.0] | +26.5% [16.0, 38.6] |
| combined certified (4.3x, 50%, 25%) | 3.45 | -34.1% [-38.3, -30.4] | +7.9 [7.1, 9.1] | +38.5% [27.3, 51.2] |

Fewer speculative entries do nothing to time or MW here by construction: study length does not depend
on cycle size in this model (the queue file cannot identify a size effect), so the only effect is a
smaller denominator. Do not quote it as a benefit or as no benefit; the model cannot say.

The MW gain comes from completion: faster studies let more viable projects reach operation before
the withdrawal hazard takes them. With a 0.754 viable share that link is strong, and it is the
least checkable part of the model.

## 4. Sensitivity (one at a time, 20 seeds each; change in median time to operation)
| parameter (base) | value | baseline yrs | 2x | 4.3x | 50% fewer restudies | combined certified |
|---|---|---|---|---|---|---|
| analysis_share (0.5, assumed) | 0.25 | 5.24 | -16.6% | -24.7% | -12.7% | -28.1% |
| | 1.0 | 5.24 | -31.3% | -42.9% | -12.7% | -45.3% |
| restudy_analysis_share (0.8, assumed) | 0.5 | 5.24 | -18.1% | -27.2% | -12.7% | -32.4% |
| | 1.0 | 5.24 | -24.5% | -33.7% | -12.7% | -35.1% |
| p_restudy (0.5, assumed) | 0 | 3.89 | -9.3% | -14.5% | 0.0% | -14.5% |
| | 1 | 6.47 | -26.1% | -39.8% | -19.0% | -44.5% |
| restudy_days (150, FERC) | 75 | 4.53 | -17.6% | -24.0% | -7.0% | -25.4% |
| build median months (26, LBNL) | 21 | 5.05 | -22.7% | -32.4% | -13.0% | -35.3% |
| | 31 | 5.41 | -21.5% | -30.6% | -12.4% | -33.3% |
| build sigma (1.2, fitted) | 1.0 | 5.42 | -21.4% | -30.5% | -12.3% | -33.1% |
| | 1.4 | 5.07 | -22.7% | -32.3% | -13.0% | -35.2% |
| viable share (0.754, fitted) | 0.603 | 5.24 | -22.0% | -31.3% | -12.5% | -34.1% |
| | 0.905 | 5.24 | -22.1% | -31.4% | -12.6% | -34.2% |
| hazard scale (1.0) | 0.8 | 5.34 | -21.7% | -31.0% | -12.4% | -33.6% |
| | 1.2 | 5.14 | -22.1% | -31.6% | -12.6% | -34.4% |
| application review (90 d, M14H minimum) | 180 | 5.33 | -19.2% | -26.2% | -10.6% | -28.2% |
| deadline notice (180 d, M14H minimum) | 365 | 4.96 | -15.6% | -22.5% | -8.8% | -24.7% |
| all phases 1.5x longer (assumed on time) | 1.5 | 6.55 | -23.6% | -35.7% | -10.7% | -39.1% |
| arrival rate (807/yr) | 275 | 5.23 | -22.0% | -31.2% | -12.7% | -33.9% |

The certified-combined cut in median time to operation ranges from -14.5% (no restudy overruns at
all) to -45.3% (all study time is analysis). The two parameters that move it most, `p_restudy` and
`analysis_share`, have no public source. MW per year under combined certified ranges from +11.2%
(p_restudy 0) to +66.7% (p_restudy 1); see the JSON for every column.

## Failures and limits
- The 2008-2017 calibration does not reproduce the 2018+ cohorts (above). The forward model assumes
  PJM meets the Manual 14H durations; if it does not, the phases-1.5x row is closer.
- Time-to-operation spread too narrow in the history replay.
- No cost-surprise withdrawal, no cycle-size effect, no MW-dependent timing, no affected-system
  studies, no capacity or transmission limits on how much can connect per year.
- Baseline MW per year (17,600) comes from the 2019-2023 arrival rate; PJM's queue file shows
  3,614 to 35,353 MW reaching service per year in 2015-2024 (`observed_mw_in_service_per_year`).
