# Large grids: engine scaling and a PJM-sized cluster study

Interim status, written while the Kaggle runs of 2026-11-30 are still going. Every number below is copied from a
`results/*.json` produced by a committed script; nothing is estimated. The sections that depend on the runs still in
flight say so instead of guessing.

## Grids and sources

`data/sources_large.csv` records both Texas A&M synthetic grids, downloaded from the official Electric Grid Test Case
Repository (electricgrids.engr.tamu.edu) in MATPOWER format:

| case | bus | branch | gen | file bytes | sha256 |
|---|---|---|---|---|---|
| ACTIVSg10k | 10,000 | 12,706 | 2,485 | 2,913,749 | 78b1c51c...45482f |
| ACTIVSg25k | 25,000 | 32,230 | 4,834 | 7,075,993 | a4157af7...954b0e |

Both are in `gridengine/cases.py` (`CASES`), so every bench script takes them by name.

## Reference solutions (PYPOWER, published case, no modifications)

`bench/large_probe.py` -> `results/large_probe.json`:

| case | PYPOWER converges | V range (pu) | worst rated loading | rated branches over 100% | unrated branches | total load MW |
|---|---|---|---|---|---|---|
| ACTIVSg10k | yes | 0.9572 - 1.0890 | 1.1436 | 34 | 2,462 | 150,916.9 |
| ACTIVSg25k | yes | 0.9643 - 1.0903 | 1.2912 | 156 | 8,899 | 234,527.5 |

So both published cases are already partly overloaded before any outage, which is why the scaling script reports
`secure` and `secure_incremental` side by side.

## Power Grid Model cannot solve ACTIVSg10k

`results/large_probe.json` (probe committed earlier) and re-confirmed on 2026-11-30 by building the engine on the
reparameterized case directly: `SparseMatrixError` from the factorization, with the five phase-shifting branches
absorbed into a DC angle reference (the exact reparameterization of `gridengine.cases.reparameterize_shifts`), and
likewise with PYPOWER's own solved angles as the reference. The three shifts that block are rows 7087, 12559, 12560 of
the published branch matrix; zeroing all five does make it solve but moves voltages by 0.043 pu and flows by 4,849
MVA, so that variant is not the published case and no security number is reported for it. The 10,000 bus grid
therefore has a P1 count and a recorded failure, not a secure share.

ACTIVSg25k has no phase-shifting branch and solves from a flat start.

## Engine scaling: committed results for the smaller grids

From `results/scaling_<case>.json` (all P1 outages, one Power Grid Model batch per season):

| case | P1 count | summer peak ms/case | secure share summer | winter peak ms/case | light load ms/case |
|---|---|---|---|---|---|
| case118 | 177 | 5.19 | 1.0000 | 12.32 | 8.31 |
| case300 | 322 | 28.44 | 0.8975 | 57.11 | 24.89 |
| ACTIVSg2000 | 2,756 | 241.27 | 0.9917 | not run | not run |

## PYPOWER cross-check, committed results

`bench/validate_pypower.py` -> `results/validate_pypower_case*.json`, P1 set solved both ways:

| case | P1 outages compared | max voltage difference (pu) | max angle difference (deg) | cases only one solver converged |
|---|---|---|---|---|
| case118 | 177 | 1.55e-11 | 8.58e-10 | 0 |
| ACTIVSg2000 | 2,756 | 5.07e-11 | 1.75e-09 | 0 |

## Cluster study

Pending: `bench/queue_study_large.py` with the real PJM queue sizes (2,348 active requests, median 100 MW, capped at
1,500 MW) is running on Kaggle as `sehajrsingh/ge-large-queue-a` and `ge-large-queue-b`, ten clusters each, on the
largest grid whose full P1 re-check fits one session (ACTIVSg2000, 2,756 P1 outages). A full re-check of every
admitted set is 2,757 AC cases per cluster; on ACTIVSg25k the same re-check is 21,290 AC cases at roughly 3.9 s each
(about 23 hours per cluster), and ACTIVSg10k cannot be solved at all, which is why the study does not run on those two.

## Figure

Pending, from `bench/figures_large.py` -> `results/figure_scaling.svg`: seconds per outage case against grid size on a
log scale. It reads every `results/scaling_*.json`; a grid whose case Power Grid Model cannot solve keeps its place on
the axis with a note and no bar.

## Tests

`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -q`: 26 passed.

## Fixed in this session

- `bench/queue_study_large.py`: the cached base case of the full P1 set was stored without its base row, so the
  full re-check compared every case against the previous one and crashed on the length mismatch. The cache now holds
  `all_<key>` arrays aligned with `[()] + P1`, and a cluster completes a full re-check.
- `gridengine/cases.py`: the `reparameterize_shifts` docstring claimed the function makes ACTIVSg10k solvable; the
  measurement says otherwise, so the docstring now states the measured outcome.
- Kaggle runners: prefer a source archive if the dataset ships one, and tolerate a step that produced no results
  directory. The previous kernels finished COMPLETE with no result files because results were only written inside the
  extracted source tree.
