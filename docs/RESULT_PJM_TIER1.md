# PJM's published Tier-1 rule, checked in full AC

**What PJM proposed.** Bernabeu, Martin, Graf, Chen, Callagham and Ulmer (PJM), "Reimagining the Queue:
Optimization-Guided Generation Interconnection", IEEE PES General Meeting 2026. Choose the projects that maximize total
MW subject to every element staying within its thermal limit under every N-1 contingency, using linear sensitivities
(PTDF/DFAX). The chosen set is Tier-1 (no network upgrades). On PJM's Transition Cycle 1 (303 projects, 44.5 GW,
about 10,000 contingencies, the full Eastern Interconnection model) they report Tier-1 = 62 projects, 7,868 MW, versus
70 MW of zero-upgrade generation in the actual Phase 3 study. They say results are "validated using full AC power-flow
solutions" but report no AC numbers, and their withdrawal Monte Carlo uses the linear model.

**What this repo checks.** The same rule (exact best subset under linear N-1 sensitivities, `dc.best_subset`, called
`dc_pick` in `results/baselines_*.json` by `bench/cluster_baselines.py`) on clusters of 5 to 8 nearby requests, and
then the selected set in full AC under the same outages (`dc_pick_ac_secure`), against the engine's own AC-verified
best subset (`ac_best_mw`).

| Grid, outage set | clusters | Tier-1 pick fails in full AC | Tier-1 MW (of which AC-secure) | engine AC-verified best |
|---|---|---|---|---|
| IEEE 118, single outages | 90 | 14 (16%) | 15,988 (11,710) | 18,271 MW |
| IEEE 118, single + tower outages | 90 | 9 (10%) | 10,279 (7,892) | 14,798 MW |
| IEEE 300, single outages | 90 | 23 (26%) | 28,018 (15,819) | 29,626 MW |
| IEEE 300, 10-request clusters | 24 | 6 (25%) | 14,127 (8,218) | 14,780 MW |

So on these public grids the linear Tier-1 rule picks a set that turns out insecure in full AC in 10 to 26 percent of
clusters, and only about 55 to 75 percent of its MW survives the AC check, while the engine's AC-verified pick admits
more MW that is secure by construction. Same direction as the certify-or-defer result: linear screens are fast but need
an AC check or a calibrated margin before anyone acts on them.

**Limits.** These are IEEE test grids with synthetic ratings, not the Eastern Interconnection, and clusters of 5 to 8
requests, not a 303-project cycle. PJM's real model and contingency list may behave differently, and PJM says it does
validate in AC. The Texas 2,000-bus run with PJM-sized requests and an AC version of the withdrawal Monte Carlo is in
`bench/pjm_tier1.py` (Kaggle `ge-pjm-tier1`).

## Texas 2,000-bus grid, PJM-sized requests (Kaggle `ge-pjm-tier1`, `results/pjm_tier1_case_ACTIVSg2000.json`)
The 20 clusters of `results/queue_large_case_ACTIVSg2000.json` (5 to 8 requests each, sizes from PJM's queue, summer
peak, every usable single-branch outage, full AC, violations already present before any request not charged). This grid
ships with its own line ratings, unlike IEEE 118 and 300.

| | |
|---|---|
| clusters with a nonempty Tier-1 pick | 19 |
| Tier-1 pick insecure in full AC | **18 of 19** |
| Tier-1 MW picked by the linear rule | 7,464 |
| of which AC-secure (the one secure cluster) | 358 |
| engine's AC-verified best, same clusters | 2,551 |
| PJM's withdrawal Monte Carlo redone in AC: random Tier-1 withdrawals still AC-secure | 61 of 380 draws (16%) |

On this grid the linear Tier-1 rule admits about three times what the full AC check can support, and almost every
cluster it calls "no upgrades needed" breaks a limit in AC. PJM's paper reports a roughly 70% chance of two or fewer
overloads under withdrawals, computed with the linear model; in AC, only 16% of withdrawal draws stay fully secure here
(a stricter test: zero violations, not two or fewer).

Same limits as above: one synthetic grid, small clusters, and PJM states it validates its real results in AC. What this
shows is that the AC check is not a formality: skipping it, the linear rule's picks would mostly be wrong here.
