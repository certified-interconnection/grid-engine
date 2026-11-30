# Large grids: engine scaling to 25,000 buses, a PJM sized cluster study, and the scaling figure

Every number below is read from a `results/*.json` written by a committed script, and `bench/report_large.py` prints
the same tables from the same files. Nothing is estimated. Where a grid could not be solved, that is reported as a
result, not as a missing row.

All five grids in the scaling table were measured in one Kaggle CPU session (`sehajrsingh/ge-large-timing`), so the
milliseconds per case are comparable with each other. Earlier reports mixed a laptop run of ACTIVSg2000 with Kaggle runs
of the other grids; those numbers are replaced.

## Grids and sources

`data/sources_large.csv` records both Texas A&M synthetic grids, downloaded in MATPOWER format from the official
Electric Grid Test Case Repository (electricgrids.engr.tamu.edu) by `bench/fetch_large.py`, which re-checks every file
against the recorded sha256.

| case | bus | branch | gen | file bytes | sha256 |
|---|---|---|---|---|---|
| ACTIVSg10k | 10,000 | 12,706 | 2,485 | 2,913,749 | 78b1c51c...45482f |
| ACTIVSg25k | 25,000 | 32,230 | 4,834 | 7,075,993 | a4157af7...954b0e |

Repository pages: `https://electricgrids.engr.tamu.edu/electric-grid-test-cases/activsg10k/` and
`https://electricgrids.engr.tamu.edu/electric-grid-test-cases/activsg25k/`. Both are in `gridengine/cases.py`
(`CASES`), so every bench script takes them by name.

## Engine scaling

`bench/engine_scaling.py` -> `results/scaling_<case>.json`. One Power Grid Model 1.13.217 batch per season over the P1
set (every in-service branch outage that does not island the grid). Milliseconds per case is the batch wall time
divided by the number of cases, so it includes building the update arrays and summarising the outputs, which is what a
user of the engine pays.

| case | bus | P1 outages | run | sampled | season | ms per case | secure share | incremental share |
|---|---|---|---|---|---|---|---|---|
| case118 | 118 | 177 | 177 | False | summer_peak | 1.04 | 1.0 | 1.0 |
| case118 | 118 | 177 | 177 | False | winter_peak | 1.02 | 1.0 | 1.0 |
| case118 | 118 | 177 | 177 | False | light_load | 1.0 | 1.0 | 1.0 |
| case300 | 300 | 322 | 322 | False | summer_peak | 2.51 | 0.913 | 0.913 |
| case300 | 300 | 322 | 322 | False | winter_peak | 2.49 | 0.9379 | 0.9379 |
| case300 | 300 | 322 | 322 | False | light_load | 2.29 | 0.9565 | 0.9565 |
| case_ACTIVSg2000 | 2000 | 2756 | 2756 | False | summer_peak | 34.71 | 0.9917 | 0.9917 |
| case_ACTIVSg2000 | 2000 | 2756 | 2756 | False | winter_peak | 34.79 | 0.9996 | 0.9996 |
| case_ACTIVSg2000 | 2000 | 2756 | 2756 | False | light_load | 32.98 | 0.9996 | 0.9996 |
| case_ACTIVSg10k | 10000 | 8729 | 0 | | all | no solution: IterationDiverge | | |
| case_ACTIVSg25k | 25000 | 21290 | 300 | True | summer_peak | 407.92 | 0.0 | 0.9967 |
| case_ACTIVSg25k | 25000 | 21290 | 300 | True | winter_peak | 404.25 | 0.0 | 1.0 |
| case_ACTIVSg25k | 25000 | 21290 | 300 | True | light_load | 410.89 | 0.0 | 0.9967 |

The two rules, from the JSON: `secure` means no branch above its rating and every voltage inside the engine band
(0.90, 1.10) pu; `secure_incremental` also counts a case where the base case was already insecure and this outage
makes nothing worse, with a 0.005 tolerance on loading and voltage.

Reading the table:

- IEEE 118 is fully secure under every P1 outage in all three seasons, so its shares are 1.0 by construction.
- IEEE 300 loses 8.7 percent of its P1 outages in summer and 4.4 percent in light load; the two rules agree because its
  base case is secure.
- ACTIVSg2000 is secure in 99.17 percent of its 2,756 P1 outages in summer and 99.96 percent in winter and light load.
  All 2,756 outages are solved, no sampling.
- ACTIVSg25k is a seeded sample of 300 of the 21,290 P1 outages per season (`p1_sampled: true`, `numpy default_rng(0)`),
  so its share is an estimate and not a census. Its `secure` share is zero because the published case is already over
  its ratings at the base case (worst loading 3.9265, see the probe table below), so nothing can satisfy the absolute
  rule. The incremental rule is the informative number: 0.9967, 1.0000 and 0.9967. A full census at 407.92 ms per case
  is 2.4 hours per season.

## ACTIVSg10k has no Power Grid Model solution

`results/scaling_case_ACTIVSg10k.json` and `results/validate_pypower_large_case_ACTIVSg10k.json`. The P1 count is
recorded (8,729 outages) and the build raises `IterationDiverge` ("failed to converge after 30 iterations, max
deviation 21817.1"). The grid has five phase-shifting branches, two of them putting 7.7 and 26 degrees across 0.001 and
0.0012 pu of reactance. `results/large_probe.json` records the attempts:

- three shift references (published, reparameterized against the DC angle field, reparameterized against PYPOWER's
  solved angles) times all four initializations Power Grid Model 1.13.217 offers (flat, linear, average_source,
  default): twelve attempts, all twelve raise `SparseMatrixError`;
- the other three calculation methods (`iterative_current`, `linear_current`, `iterative_linear`) are rejected
  outright for a `generic_branch` case (`InvalidCalculationMethod`), so Newton is the only method there is;
- with only one of the five shifts in service, rows 7087 and 12559 each still raise `SparseMatrixError`;
- an exact continuation that walks the shift column from zero to its published value, reparameterizing each step
  against the previous step's angles: it solves to t = 0.2, at t = 0.35 a node collapses to 0 pu and at t = 0.5 it
  raises `SparseMatrixError`. It never reaches the published case.

Zeroing the shifts is not the published case: it moves voltages by 0.0425 pu and flows by 1,404.5 MVA, and leaves 105
rated branches over 100 percent with a worst loading of 22.18, against 18 and 15.87 for the published solution. So no
security number is reported for ACTIVSg10k.

ACTIVSg25k has no phase-shifting branch and solves from a flat start.

The published cases, solved by PYPOWER, from `bench/large_probe.py` -> `results/large_probe.json`:

| case | PYPOWER converges | V range (pu) | worst rated loading | rated branches over 100% | unrated branches | load MW |
|---|---|---|---|---|---|---|
| ACTIVSg10k | yes | 0.9572 - 1.0890 | 15.8681 | 18 | 2,462 | 150,916.9 |
| ACTIVSg25k | yes | 0.9643 - 1.0903 | 3.9265 | 2 | 8,899 | 234,527.5 |

## PYPOWER cross-check on a seeded sample of 200 outages

`bench/validate_pypower_large.py` -> `results/validate_pypower_large_<case>.json`. 200 P1 outages drawn with
`numpy default_rng(0)`, plus the base case, solved both ways on summer peak: PYPOWER at tolerance 1e-10 with reactive
limits off, the engine in one Power Grid Model batch. PYPOWER runs the case as published; the engine runs the exact
phase-shift reparameterization, and its angles are mapped back before comparing.

| case | P1 count | outages compared | max voltage difference (pu) | max angle difference (deg) | converged one side only |
|---|---|---|---|---|---|
| case_ACTIVSg10k | not computed | 0 | engine build failed: IterationDiverge | | |
| case_ACTIVSg25k | 21290 | 200 | 1.02e-12 | 1.28e-10 | 0 / 0 / 0 |

All 200 outages converge in both solvers, and the largest disagreement is a picovolt: 1.02e-12 pu of voltage and
1.28e-10 degrees of angle. The engine batch took 45.07 s for the 200 cases (225.35 ms per case) and PYPOWER took
152.5 s single threaded.

The smaller grids keep their committed cross-checks from `bench/validate_pypower.py`: IEEE 118 compares all 177 P1
outages with a largest voltage difference of 1.55e-11 pu and 8.58e-10 degrees, and ACTIVSg2000 compares all 2,756 with
5.07e-11 pu and 1.75e-09 degrees, with no case where only one solver converged.

## Cluster study with real PJM request sizes

`bench/queue_study_large.py` -> `results/queue_large_case_ACTIVSg2000.json`, with
`bench/merge_queue_large.py` joining the two halves. The requests are PJM's public active queue
(`data/pjm_generation_requests.csv`, 2,348 active requests with a MW figure, median 100 MW, capped at 1,500 MW, scaled
by grid load over 67 GW), placed as clusters of 5 to 8 co-located requests within four branches of a seed bus, about
30 percent of them loads.

Per cluster: a DC screen of every request at full size under the P1 outages picks the 30 worst outages plus the base
case; the AC search then finds individual capacity, the whole cluster at once, the exact best all-or-nothing subset,
largest first and first come on that screen; and the best subset the search would admit is re-checked in AC against the
FULL P1 set, base plus every single outage, compared case by case with the same set solved without any request. A
failing outage joins the screen and the search repeats, up to three rounds.

| quantity | value |
|---|---|
| clusters | 20 |
| P1 outages in every full re-check | 2756 |
| AC cases per full re-check (base plus every P1 outage) | 2757 |
| full re-checks run (rounds over all clusters) | 43 |
| AC cases solved in the full re-checks | 118551 |
| requested MW | 14116.0 |
| admitted MW | 2550.8 |
| admitted share | 0.1807 |
| clusters where nothing fits | 6 |
| clusters whose final answer passed the full P1 re-check | 20 of 20 |
| study wall seconds | 9802.4 |
| rating rule | published |

Per cluster, from the same file:

| seed | requests | requested MW | admitted MW | rounds | full re-check |
|---|---|---|---|---|---|
| 0 | 5 | 358.0 | 358.0 | 1 | pass |
| 1 | 5 | 569.0 | 200.0 | 3 | pass |
| 2 | 8 | 1390.4 | 762.2 | 3 | pass |
| 3 | 8 | 831.0 | 178.0 | 2 | pass |
| 4 | 7 | 913.7 | 11.5 | 3 | pass |
| 5 | 6 | 597.6 | 0.0 | 2 | pass |
| 6 | 5 | 539.0 | 255.0 | 2 | pass |
| 7 | 6 | 615.1 | 150.0 | 2 | pass |
| 8 | 7 | 735.0 | 0.0 | 2 | pass |
| 9 | 8 | 679.1 | 0.0 | 2 | pass |
| 10 | 8 | 984.2 | 214.5 | 2 | pass |
| 11 | 7 | 1654.0 | 0.0 | 2 | pass |
| 12 | 8 | 718.8 | 0.0 | 3 | pass |
| 13 | 6 | 273.0 | 5.0 | 3 | pass |
| 14 | 6 | 516.0 | 22.0 | 2 | pass |
| 15 | 8 | 1016.0 | 197.1 | 2 | pass |
| 16 | 5 | 464.9 | 19.9 | 2 | pass |
| 17 | 6 | 412.0 | 20.0 | 2 | pass |
| 18 | 6 | 227.6 | 157.6 | 2 | pass |
| 19 | 6 | 621.6 | 0.0 | 1 | pass |

The cached baseline of the full P1 set (`results/queue_baseline_case_ACTIVSg2000.json`, 2,757 AC cases including the
base) is solved once and reused by every cluster, which is what makes 43 full re-checks affordable. Six clusters (5, 8,
9, 11, 12 and 19) end with nothing admitted, so their final answer is the empty set and the re-check passes trivially;
the other 14 admit 2,550.8 MW of the 14,116.0 MW requested.

The study runs on ACTIVSg2000, not ACTIVSg10k as the brief asked, because the 10,000 bus published case has no engine
solution at all (above). It does not run on ACTIVSg25k either: its full re-check is 21,290 AC cases per round at about
0.41 s each, 2.4 hours per cluster per round, which does not fit 20 clusters in a session. ACTIVSg2000 is the largest
grid where a 20 cluster study with a full P1 re-check of every answer fits.

## Figure

`bench/figures_large.py` -> `results/figure_scaling.svg`: milliseconds per outage case against grid size on a log
scale, IEEE 118, IEEE 300, synthetic 2,000, 10,000 and 25,000 bus. Unfilled hatched bars, black lines on a transparent
background, x markers, monospace labels. ACTIVSg10k keeps its place on the axis with a note and no bar, because there is
nothing measured to draw.

| grid | ms per outage case |
|---|---|
| IEEE 118 | 1.04 |
| IEEE 300 | 2.51 |
| ACTIVSg2000 | 34.71 |
| ACTIVSg10k | no solution (no bar) |
| ACTIVSg25k | 407.92 (300 of 21,290 sampled) |

From 118 to 25,000 buses the cost per outage case grows by about 390 times for 212 times the buses, and from 2,000 to
25,000 by 11.8 times for 12.5 times the buses.

## What ran where

Kaggle dataset `sehajrsingh/ge-large-src`, kernels `sehajrsingh/ge-large-*`, one at a time because these grids need the
memory. All seven kernels finished COMPLETE:

| kernel | plan | what it produced |
|---|---|---|
| ge-large-timing | timing | `scaling_case118`, `case300`, `ACTIVSg2000`, `ACTIVSg25k` and the figure, one session |
| ge-large-seasons2000 | seasons2000 | a second, independent ACTIVSg2000 run (agrees with timing to the case count) |
| ge-large-queue-a | queueA | clusters 0 to 9 of the queue study |
| ge-large-finish | finish | clusters 10 to 19, both PYPOWER cross-checks, the figure |
| ge-large-scale, ge-large-queue-b, ge-large-probe | scale, queueB, probe | earlier versions of the same runs |

The kernels write into `/kaggle/working/results`, but the Kaggle output listing contained only the unpacked source
copy under `code/`, so the downloads were taken from `code/results`, which is where the committed scripts write. The
kernels' own logs are in the downloads and show every step and its exit code. `bench/report_large.py` regenerates the
tables above from the committed JSONs.

## Tests

`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -q`: 26 passed.

## Failures and limits

- ACTIVSg10k has no Power Grid Model solution in 1.13.217 under any start, method or shift reference tried, so its
  engine scaling row, its P1 secure share and its cross-check are failures, recorded as such in
  `results/scaling_case_ACTIVSg10k.json` and `results/validate_pypower_large_case_ACTIVSg10k.json`. That is the main
  deviation from the brief.
- The cluster study therefore runs on ACTIVSg2000, the largest grid whose full P1 re-check fits a session, not on
  ACTIVSg10k.
- ACTIVSg25k engine scaling uses a seeded sample of 300 of 21,290 P1 outages per season, and its synthetic ratings for
  8,899 unrated branches come from a seeded sample of 300 outages (the rule is unchanged, only the sample it may look
  at is capped, and the size is recorded in the JSON).
- The ACTIVSg25k `secure` share is 0 for all seasons because the published case is already over its ratings at the base
  case.
- The per-cluster records in `results/queue_large_case_ACTIVSg2000.json` are the merged halves; the two halves are
  kept as `..._a10.json` and `..._b10.json`, and the merge refuses files whose grid, ratings or queue parameters differ.

## Fixed in earlier sessions of this job

- `bench/large_probe.py`: apparent power was formed from PF and PT, so every loading it reported was wrong. Now the
  larger of the two end magnitudes.
- `bench/validate_pypower_large.py`: the angle comparison added the reference field to angles that were already in the
  reparameterized frame, which manufactured a constant difference equal to max(a0). PYPOWER now runs the published
  case.
- Kaggle: `--dir-mode skip` uploads only top level files, which silently drops every folder, so the source dataset is
  shipped as one archive that the runners unpack.
