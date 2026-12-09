# PJM's own study reports vs the engine, project by project

Script `bench/pjm_compare.py`, Kaggle `ge-pjm-compare`, results `results/pjm_compare.json`.

For the 11 parsed PJM study reports that list thermal overloads, each project's MW (from PJM's queue file) was placed at
25 sampled buses of the synthetic 2,000-bus Texas grid (summer peak, 2,733 usable single-branch outages, full AC), and
the engine counted the distinct facilities the project overloads (worse than without it, above 100%).

| Project | Report | MW | PJM overloaded facilities | Engine, median over 25 buses [25th, 75th pct] |
|---|---|---|---|---|
| Y2-110 | feasibility | 565 | 11 | 12 [9, 16] |
| X2-066 | system impact | 312 | 6 | 6 [4, 10] |
| AA2-148 | feasibility | 175 | 6 | 3 [2, 6] |
| AD1-145 | feasibility | 9.6 | 2 | 0 [0, 0] |
| AA1-104 | system impact | 20 | 2 | 1 [0, 1] |
| AC1-206 | system impact | 85 | 8 | 2 [1, 3] |
| AF2-268 | feasibility | 2 | 1 | 0 [0, 0] |
| AF2-061 | feasibility | 40 | 2 | 1 [1, 2] |
| AF1-101 | system impact | 800 | 23 | 17 [12, 21] |
| AH1-546 | TC2 phase II (cluster) | 79.8 | 32 | 2 [1, 3] |
| AH1-305 | TC2 phase II (cluster) | 275 | 31 | 6 [3, 9] |

**For the nine per-project reports (feasibility and system impact), the engine's counts track PJM's: Spearman rank
correlation 0.92 (p = 0.0005), and for the four largest projects the PJM count sits inside or near the engine's
interquartile range.** The two Transition Cycle 2 reports are cluster studies, so their overload lists cover the whole
cluster, not one project, and the engine's single-project counts are much lower, as they should be. Across all 11 the
correlation is 0.74. 9 of the 11 projects later withdrew from PJM's queue.

With PJM's 5% distribution-factor cutoff applied, the engine's counts drop sharply (median 0 to 5), well below PJM's,
which suggests the reports list facilities a project affects by less than 5% too, or use a lower cutoff in the
feasibility stage.

**Limits.** Different grids: a PJM project's facilities on the real Eastern Interconnection vs the same MW on a
synthetic Texas grid, so this checks scale and ordering, not a match. Eleven reports, parsed automatically.
