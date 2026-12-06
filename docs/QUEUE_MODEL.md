# PJM queue model: assumptions

`gridengine/queue.py`, run by `bench/queue_study.py`, output `results/queue_impact.json`.
This is a calibrated model, not a measurement. Sources with URLs: `data/queue/sources.csv`.

## Data used
- PJM queue file (PlanningQueues.xml, cleaned, snapshot 2026-11-24), 8,190 requests. A request is
  "served" if it has an in-service date and its status is not Withdrawn, "withdrawn" if it has a
  withdrawal date and is not served, otherwise censored at the snapshot.
- Queue windows are the queue letters in the file (U = 2008 to AI = 2022/23). Letters U to AI are
  annual windows (span 11 to 15 months in the file). A window closes at its last submission date.

## Request mechanics (both simulators)
1. Withdrawal is a competing risk drawn once per request from a monthly hazard by age. The hazard is
   fitted on the 2008-2017 cohorts: withdrawals in month a over requests still at risk at a (served
   and censored requests leave the risk set). 3-month moving average; after the last month with at
   least 30 requests at risk the last rate is carried forward. Assumed: the same hazard by age
   applies in the forward process. Withdrawal does not depend on cost results (the queue file has no
   cost data, so a cost-surprise effect cannot be fitted; not modelled).
2. Viability: each request is viable with probability `viable_share`; only viable requests can reach
   operation. Calibrated so the 2008-2017 completion share is reproduced.
3. Build (agreement to operation) is lognormal. Median 26 months, the midpoint of LBNL Queued Up
   2026's 21 months (2008) and 31 months (2025); spread `build_sigma` calibrated.
4. A viable request reaches operation if its withdrawal age is later than its operation date.

## History replay (calibration and validation)
- Each 2008-2023 request keeps its real submission date, window and MW. Its operation date is
  window close + `hist_study_months` + build. One study duration for every request (assumed).
- Fitted on 2008-2017: `hist_study_months` and `build_sigma` on a grid, to the 25th, 50th and 75th
  percentile of time to operation (snapshot-censored, like the data); then `viable_share` =
  observed completion share / simulated completion share at viable_share = 1 (exact, since viability
  is drawn independently).
- Validation compares snapshot-censored simulated statistics per cohort with the observed ones.
  Stated tolerance: completion share within 3 percentage points, medians within 10%.
- Second regime: the study duration that reproduces the 2018-2020 cohort's completion share at the
  snapshot, holding everything else fixed.

## Forward model (Manual 14H cycle process, where the counterfactuals act)
- Arrivals: Poisson at the 2019-2023 observed rate; MW drawn from the 2019-2023 requests.
- Per cycle: application deadline, application review 90 days, Phase I 120, Decision Point I 30,
  Phase II 180, DP II 30, Phase III 180, DP III 30, Final Agreement Negotiation 60 (Manual 14H rev 07).
- Sequencing (Manual 14H): Phase II of a cycle cannot start before DP III of the previous cycle ends;
  Phase III cannot start before the previous cycle's Final Agreement phase ends. The next application
  deadline is posted at Phase II start, at least 180 days ahead. Assumed: PJM sets it at exactly 180
  days (sensitivity: 365).
- Assumed: PJM meets the Manual's Reasonable Efforts durations (sensitivity: phases 1.5x longer).
- Restudy overruns: Manual 14H puts retools inside Phase II, Phase III and Final Agreement. Assumed:
  each of these three overruns by one FERC Order 2023 restudy (150 days) with probability
  `p_restudy` = 0.5, if at least one cycle member withdrew in the preceding phase and DP.
- Agreement (IA) at the end of Final Agreement; operation = IA + build.
- Statistics are for requests arriving in years 10 to 30 of a 40-year arrival run (warm-up and drain
  excluded). MW per year is MW reaching operation per calendar year, years 15 to 35.

## Counterfactuals
- Study speedup s (4.3x as measured in Step 5, 2x conservative): each Phase I/II/III length becomes
  L((1 - a) + a/s), with `analysis_share` a = 0.5 assumed; restudies the same with a = 0.8 assumed.
  Application review, decision points and Final Agreement are not compressed.
- Fewer restudies (25%, 50%): `p_restudy` multiplied by (1 - r).
- Fewer speculative entries (10%, 25%): that fraction of non-viable requests never enters.
- Combined conservative (2x, 25%, 10%) and combined certified (4.3x, 50%, 25%).
- Every scenario uses the same seeds and draws every per-request random number before any scenario
  filter (common random numbers); restudy draws use their own stream. 50 seeds.

## Known limits
- Study time does not depend on cycle size, so fewer speculative entries change only the completion
  share (a smaller denominator), not time or MW. The queue file cannot identify a size effect.
- One study duration per window in the history replay, so the time-to-operation spread is too narrow.
- The 2008-2017 calibration does not reproduce the 2018+ backlog (see docs/RESULT_QUEUE.md).
- analysis_share, restudy_analysis_share and p_restudy have no public source; they are swept.
