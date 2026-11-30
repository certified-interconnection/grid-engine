# Large grids: engine scaling and a PJM sized cluster study

Every number below is copied from a `results/*.json` file written by a committed script, and the script is named next
to the table it feeds. Nothing is estimated. Two Kaggle runs were still going when this was written; the rows that
depend on them say so.

## Grids and sources

`data/sources_large.csv` records both Texas A&M synthetic grids, downloaded from the official Electric Grid Test Case
Repository (electricgrids.engr.tamu.edu) in MATPOWER format through `bench/fetch_large.py`, which also re-checks every
file against the recorded sha256:

| case | bus | branch | gen | file bytes | sha256 |
|---|---|---|---|---|---|
| ACTIVSg10k | 10,000 | 12,706 | 2,485 | 2,913,749 | 78b1c51c...45482f |
| ACTIVSg25k | 25,000 | 32,230 | 4,834 | 7,075,993 | a4157af7...954b0e |

Repository pages: `https://electricgrids.engr.tamu.edu/electric-grid-test-cases/activsg10k/` and
`.../activsg25k/`. Both cases are in `gridengine/cases.py` (`CASES`), so every bench script takes them by name.

## The published cases, solved by PYPOWER

`bench/large_probe.py` -> `results/large_probe.json`:

| case | PYPOWER converges | V range (pu) | worst rated loading | rated branches over 100% | unrated branches | load MW | largest branch flow MVA |
|---|---|---|---|---|---|---|---|
| ACTIVSg10k | yes | 0.9572 - 1.0890 | 15.8681 | 18 | 2,462 | 150,916.9 | 3,530.5 |
| ACTIVSg25k | yes | 0.9643 - 1.0903 | 3.9265 | 2 | 8,899 | 234,527.5 | 2,411.0 |

Both published cases are already insecure before any outage, which is why the scaling script reports `secure` and
`secure_incremental` side by side.

The probe used to pair the from-end real flow with the to-end real flow when forming a branch's apparent power, so its
worst loading and its over-100% count were wrong (ACTIVSg25k read 1.2912 with 156 branches over). It now takes the
larger of the two end magnitudes. This is the reason the numbers above differ from the interim report.

## ACTIVSg10k has no Power Grid Model solution

`results/large_probe.json` and `results/scaling_case_ACTIVSg10k.json`. The grid has five phase-shifting branches, and
two of them (rows 7087 and 12559 of the published branch matrix) put 7.7 and 26 degrees across 0.001 and 0.0012 pu of
reactance. The recorded attempts:

- three shift references (published, reparameterized against the DC angle field, reparameterized against PYPOWER's
  solved angles) times all four initializations Power Grid Model 1.13.217 offers (flat, linear, average_source,
  default): twelve attempts, all twelve raise `SparseMatrixError`;
- the other three calculation methods (`iterative_current`, `linear_current`, `iterative_linear`) are rejected
  outright for a `generic_branch` case (`InvalidCalculationMethod`), so Newton is the only method there is;
- with only one of the five shifts in service, rows 7087 and 12559 each still raise `SparseMatrixError`;
- an exact continuation that walks the shift column from zero to its published value, reparameterizing each step
  against the previous step's angles so every step starts from the previous solution: it solves to t = 0.2, at
  t = 0.35 a node collapses to 0 pu and at t = 0.5 it raises `SparseMatrixError`. It never reaches the published case.

Zeroing the shifts is not the published case: it moves voltages by 0.0425 pu and flows by 1,404.5 MVA, and leaves 105
rated branches over 100% with a worst loading of 22.18, against 18 and 15.87 for the published solution. So no
security number is reported for ACTIVSg10k: the file records the P1 count (8,729 outages) and the failure.

ACTIVSg25k has no phase-shifting branch and solves from a flat start.

## Engine scaling

`bench/engine_scaling.py` -> `results/scaling_<case>.json`. One Power Grid Model batch per season over the P1 set
(every in-service branch outage that does not island the grid). Milliseconds per case is the batch wall time divided
by the number of cases, so it includes building the update arrays and summarising the outputs.

| case | P1 outages | case118 | case300 | ACTIVSg2000 | ACTIVSg10k | ACTIVSg25k |
|---|---|---|---|---|---|---|
| P1 count | | 177 | 322 | 2,756 | 8,729 | 21,290 |
| summer peak | ms/case | 5.19 | 28.44 | 241.27 | no solution | 388.15 |
| summer peak | secure share | 1.0000 | 0.8975 | 0.9917 | | 0.0000 (0.9967 incremental) |
| winter peak | ms/case | 12.32 | 57.11 | pending | no solution | 383.01 |
| winter peak | secure share | 1.0000 | 0.9193 | pending | | 0.0000 (1.0000 incremental) |
| light load | ms/case | 8.31 | 24.89 | pending | no solution | 375.70 |
| light load | secure share | 1.0000 | 0.9565 | pending | | 0.0000 (0.9967 incremental) |

Two things about the ACTIVSg25k row. It is a seeded sample of 300 of the 21,290 P1 outages (`p1_sampled: true`), so the
share is an estimate, not a census; the full set is 2.3 hours per season at 388 ms per case. And its `secure` share is
zero because the published case is already over its ratings at the base case (worst loading 3.9265), so nothing can be
secure under the absolute rule. The incremental rule, which charges an outage only for what it makes worse, is the
informative number there: 0.9967, 1.0000 and 0.9967.

## PYPOWER cross-check on a seeded sample

`bench/validate_pypower_large.py` -> `results/validate_pypower_large_<case>.json`, 200 P1 outages drawn with
`numpy default_rng(0)`, solved both ways on the same seasons: PYPOWER at tolerance 1e-10 with reactive limits off, the
engine in one Power Grid Model batch. PYPOWER runs the case as published; the engine runs the exact phase-shift
reparameterization, and its angles are mapped back before comparing.

| case | outages compared | max voltage difference (pu) | max angle difference (deg) | cases only one solver converged |
|---|---|---|---|---|
| ACTIVSg25k | pending | pending | pending | pending |
| ACTIVSg10k | no engine build, recorded as a failure | | | |

The interim report carried a 147.65 degree angle difference here. That was a bug in the comparison, not in the
engine: the script ran PYPOWER on the already reparameterized case and then added the reference field to both sides,
so the difference came out as exactly max(a0). It now runs PYPOWER on the published case and the angles are in one
frame. The same reparameterization was checked directly on IEEE 118 with three added shifts: PYPOWER on the published
and the reparameterized case agrees to 5.9e-15 pu and 8.1e-12 MVA, and the engine's angles plus the reference field
match the published angles to 6.6e-13 degrees.

The smaller grids were cross-checked the same way by `bench/validate_pypower.py` and keep their committed results:
IEEE 118 compares all 177 P1 outages with a largest voltage difference of 1.55e-11 pu and 8.58e-10 degrees, and
ACTIVSg2000 compares all 2,756 with 5.07e-11 pu and 1.75e-09 degrees, with no case where only one solver converged.

## Cluster study with real PJM request sizes

`bench/queue_study_large.py` -> `results/queue_large_<case>.json`, with `bench/merge_queue_large.py` joining the two
halves. The requests are PJM's public active queue (`data/pjm_generation_requests.csv`, 2,348 active requests with a MW
figure, median 100 MW, capped at 1,500 MW, scaled by grid load over 67 GW), placed as clusters of 5 to 8 co-located
requests within four branches of a seed bus, about 30% of them loads.

Per cluster: a DC screen of every request at full size under the P1 outages picks the 30 worst outages plus the base
case; the AC search then finds individual capacity, the whole cluster at once, the exact best all-or-nothing subset,
largest first and first come on that screen; and the best subset the search would admit is re-checked in AC against
the FULL P1 set, base plus every single outage, compared case by case with the same set solved without any request. A
failing outage joins the screen and the search repeats, up to three rounds.

The study runs on ACTIVSg2000, not ACTIVSg10k, because the 10,000 bus published case has no engine solution at all
(above), and not on ACTIVSg25k because its full re-check is 21,290 AC cases per cluster per round at about 0.39 s each,
which is 2.3 hours per cluster and does not fit 20 clusters in a session.

| quantity | value |
|---|---|
| clusters | pending (20 planned, 10 in `queue_large_case_ACTIVSg2000_a10.json`) |
| P1 outages in every re-check | 2,756 |
| requested MW, first ten clusters | 7,227.9 |
| admitted MW, first ten clusters | 1,914.7 |
| clusters where nothing fits, first ten | 3 |
| every admitted set re-checked on the full P1 set | yes, all ten |

The cached baseline of the full P1 set (`results/queue_baseline_case_ACTIVSg2000.json`, 2,757 AC cases including the
base) is solved once and reused by every cluster, which is what makes the full re-check affordable.

## Figure

`bench/figures_large.py` -> `results/figure_scaling.svg`: milliseconds per outage case against grid size on a log
scale, IEEE 118, IEEE 300, synthetic 2,000, 10,000 and 25,000 bus. Unfilled hatched bars, black lines on a transparent
background, x markers, monospace labels. ACTIVSg10k keeps its place on the axis with a note and no bar, because there
is nothing measured to draw.

## Tests

`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -q`: 26 passed.

## Failures and limits

- ACTIVSg10k has no Power Grid Model solution in 1.13.217 under any start, method or shift reference tried, so the
  engine scaling row, the P1 secure share and the cross-check for that grid are failures, recorded as such in
  `results/scaling_case_ACTIVSg10k.json` and `results/validate_pypower_large_case_ACTIVSg10k.json`.
- The cluster study therefore runs on ACTIVSg2000, the largest grid whose full P1 re-check fits a session, not on
  ACTIVSg10k as the brief asked.
- ACTIVSg25k engine scaling uses a seeded sample of 300 of 21,290 P1 outages per season, and its synthetic ratings for
  8,899 unrated branches come from a seeded sample of 300 outages (the rule is unchanged, only the sample it may look
  at is capped, and the size is recorded in the JSON).
- The ACTIVSg25k `secure` share is 0 for all seasons because the published case is already over its ratings at the
  base case.

## Fixed in this session

- `bench/large_probe.py`: apparent power was formed from PF and PT, so every loading it reported was wrong. Now the
  larger of the two end magnitudes.
- `bench/validate_pypower_large.py`: the angle comparison added the reference field to angles that were already in the
  reparameterized frame, which manufactured a constant difference equal to max(a0). PYPOWER now runs the published
  case.
- `bench/large_probe.py`: the 10k negative result now records all four initializations on all three shift references,
  the rejected calculation methods, and the shift continuation, instead of one start.
- Kaggle: `--dir-mode skip` uploads only top level files, which silently drops every folder, so the source dataset is
  shipped as one archive that the runners already unpack. The kernels had been running an older dataset and therefore
  an older plan, which is why `ge-large-queue-b` ran a 25k plan and produced no clusters.
