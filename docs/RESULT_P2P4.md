# Certify-or-defer with bus faults and stuck breakers (IEEE 118)

**Question.** PJM's study reports cite breaker and bus outages about as often as single lines. Does the certify-or-defer
guarantee still hold, and does it still save work, when the outage set includes them?

**Setup.** IEEE 118, three seasons, every bus as a generation and a load request (708 rows, 3,540 requests).
Outage set P1 + P2 + P4: every single branch, every bus fault, and 200 seeded stuck-breaker pairs
(`p4_sample(n=200, seed=0)`). Outages that are already insecure before any request is added are dropped
(`--dropinsecure=1`), the way a study assigns existing violations to the base case. Truth is the full AC capacity under
that set; the screen is DC/LODF over the same set. Calibrate on two seasons, test on the third, delta = 0.05.

Run: Kaggle `sehajrsingh/ge-p2p4-cod` v3. Files: `results/capacity_case118_p2p4.json`,
`results/certify_or_defer_p2p4_case118.json`.

An earlier run (v2) did not drop already-insecure outages; one stuck-breaker pair was at 441 percent loading with
nothing added, so almost every request "failed". Those numbers are discarded.

## What breaker and bus faults do to capacity
Mean capacity per request drops from 180 MW (no outages) to 31 MW, and 19 percent of requests have none (summer).

## Results (held-out season; share certified / share of certified that are wrong)

| Season | Linear screen | 0.95 scaled | Certify-or-defer, global | Certify-or-defer, per group |
|---|---|---|---|---|
| Summer | 18.9% / 12.1% | 18.5% / 11.9% | 0.1% / 0% | 0.8% / 0% |
| Winter | 20.8% / 26.8% | 19.7% / 27.6% | 0.0% / 0% | 21.5% / 12.6% |
| Light load | 40.6% / 21.9% | 40.0% / 21.8% | 0.1% / 0% | 28.3% / 12.3% |

For comparison, under single-line outages only (P1) the 0.95 screen was wrong on 0.5 to 3.5 percent of what it
certified, and the global certify-or-defer certified 61 to 96 percent with at most 2.1 percent wrong.

## What it means
1. **The usual shortcut breaks.** With breaker and bus faults, a 0.95 scaled DC screen is wrong on 12 to 28 percent
   of what it approves.
2. **The global guarantee holds, and it says "I can't tell".** The calibrated factor falls to zero, so it defers
   essentially everything and certifies nothing wrong. It is honest, but on this outage set it saves no studies.
3. **The per-group variant does not hold here.** Small groups give factors above 1 and 12 to 13 percent wrong among
   certified, above the 5 percent target. Use the global rule when breaker and bus faults are in the set.
4. The gap is the DC/LODF screen itself, not the calibration. A screen that sees multi-element outages better (for
   example AC sensitivities, or the learned operator) is the next thing to test.

Limits: one grid (IEEE 118), synthetic ratings, a 200-pair sample of stuck breakers, three seasons.

## Update Dec 7: IEEE 300, and the top-K screen

**IEEE 300 (Kaggle `ge-p2p4-300`, same protocol).** The 0.95 DC screen approves every request and 73 to 83 percent of
its approvals are wrong. The global certify-or-defer rule again certifies nothing wrong and nothing at all. But 67 percent
of buses come out with zero capacity (mean 28 MW vs 365 MW with no outages), and the binding outages are mostly at
100.0 to 100.5 percent loading with nothing added. That is a modeling gap, not a grid fact: real studies (PJM) only hold
a project responsible for an overload if its distribution factor is at least about 5 percent. The engine charges any
contribution, however small, to an outage that is already at its limit. **Next: add a distribution-factor threshold and
rerun 118 and 300 before quoting these zero-capacity numbers.**

**Top-K hybrid screen (Kaggle `ge-topk-118`, K = 5, 10, 20, about 59 / 114 / 224 AC solves per request).** Running full
AC only on the K outages the DC screen ranks worst certifies 81 to 87 percent of requests but 10 to 28 percent of those
are wrong (K=20 still 10 to 24 percent), so the binding outage in AC is often not in DC's top K. Calibrated, its factor
falls to zero like the DC one, because about 19 percent of requests have zero true capacity. **The top-K idea does not
fix the breaker and bus-fault case.** Honest result: under P1+P2+P4 the guarantee stays safe on both grids, but no fast
screen tested here saves studies.

## Update Dec 8: the 5% distribution-factor rule, and what actually causes the zero capacities

Implemented the PJM-style cutoff (`CapacityStudy(..., dfax=0.05)` and `Lodf.capacity(..., dfax=0.05)`): an overload is
charged to a request only on a branch where it adds at least 5% of its MW of flow; other branches may not get worse than
without the request or 100%, whichever is higher. Off by default (every earlier result unchanged).

Checked on IEEE 118 summer: single outages (4 buses) and P1+P2+P4 on 6 buses that the map had at zero. **Capacity came out
identical with and without the cutoff.** The binding branches are ones the request really does load (well above 5%),
sitting at 99.5 to 100% with nothing added. So the earlier explanation (missing distribution-factor rule) was wrong.

The likely cause is the test grids' ratings: IEEE 118 and 300 have no real ratings, so ratings were set as the worst
single-outage flow divided by 0.7. That leaves margin for P1 but not for bus faults and stuck breakers, so under P2/P4
many branches already sit at their limit. The zero-capacity share is a property of these synthetic ratings, not of real
grids. Next: rerun P1+P2+P4 on the 2,000-bus Texas grid, which ships with its own ratings, before drawing conclusions about
breaker and bus faults.
