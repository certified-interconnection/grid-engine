# PJM's public interconnection study reports: what they contain, against the engine

Script `bench/pjm_reports.py`; numbers from `results/pjm_reports.json`; per-report rows in
`data/pjm_reports/extract.csv`; every URL in `data/pjm_reports/index.csv`. Raw files are kept
locally in `data/pjm_reports/raw/` (gitignored).

## Access
- PJM's own PlanningQueues.xml lists 10,988 study report URLs: 5,361 feasibility, 4,336 system
  impact, 1,291 facilities. All are indexed in `index.csv`.
- robots.txt on www.pjm.com disallows only admin paths (/xsl/, /temp/, /sitecore and similar); the
  report folders are allowed. Requests went one every 2.5 s with a plain User-Agent. No blocking.
  (ferc.gov, by contrast, served a Cloudflare challenge, so FERC Order 2023 was read from the
  Federal Register.) `/pub/` URLs 308-redirect to `/pjmfiles/pub/`.
- Stratified sample: 4 reports per era (pre-2008, 2008-2012, 2013-2017, 2018-2021) per type,
  rotating fuels, plus 10 probes of the Transition Cycle 2 Phase II URL pattern.
  58 attempted, 49 downloaded and parsed: feasibility 16 of 16, system impact 16 of 16,
  facilities 15 of 16 (one 404), TC2 Phase II 2 of 10 (8 404s, the pattern only exists for TC2
  projects that reached Phase II).
- Spread: eras 12 / 12 / 12 / 13 (pre-2008 / 2008-2012 / 2013-2017 / 2018-2021 plus TC2); fuels
  solar 9, wind 7, storage 7, other 7, natural gas 6, coal 5, nuclear 4, solar+storage 4;
  16 transmission owner zones (AEP 10, ComEd 6, Dominion 6, AEC 5, APS 4, others).
  Report years seen 2006 to 2026.

## What the reports show (pattern extraction; recall limits below)
| | feasibility | system impact | facilities | TC2 Phase II |
|---|---|---|---|---|
| reports | 16 | 16 | 15 | 2 |
| with parsed thermal overload records | 5 | 4 | 0 | 2 |
| overload records (AC / DC) | 23 (0 / 23) | 49 (47 / 2) | 0 | 222 (222 / 0) |
| overloaded facilities per report, max | 11 | 23 | 0 | 32 (median 31.5) |
| highest loading parsed | 168.93% | 262.57% | | 210.5% |
| contingency type of the records | tower 8, breaker 5, single 4, other 6 | tower 18, breaker 16, single 5, bus 1, other 9 | | single 126, breaker 79, tower 9, bus 8 |
| NERC P-codes in contingency names (P1 / P2 / P4 / P7) | 48 / 6 / 78 / 12 | 37 / 13 / 31 / 29 | | 496 / 68 / 383 / 55 |
| reports with voltage violation statements | 0 | 1 | 1 | 0 |
| reports citing network upgrade IDs | 2 | 4 | 11 | 2 |
| largest "total" $ per report: n, median | 6, $1.56M | 6, $0.84M | 13, $4.20M | 1, $27.7M |
| same, 25th to 75th pct | $0.35M to $90.3M | $0.18M to $10.2M | $1.88M to $16.9M | |
| latest report year minus submission year, median (min to max) | 1.0 (0 to 4) | 2.0 (0 to 7) | 5.0 (2 to 9) | 5.0 |

Upgrade classes from the text after each upgrade ID (all reports): facilities studies: terminal
equipment 17, breaker replacement 15, new line or substation 10, reconductor or rebuild 2, other 20;
system impact: reconductor or rebuild 15, terminal equipment 6, breaker 2, other 42; TC2: new line
or substation 43, reconductor or rebuild 15, terminal equipment 14, transformer 6, reactive device
3, breaker 3, other 19.

## Against the engine's patterns (docs/REPORT.md, RESULTS_COSTS.md, IEEE 118 test grid)
- Binding type. Engine: thermal almost everywhere (first upgrade a reconductor in 71 of 80
  clusters, transformer 4, reactive 3, new line 2; a median of 0 buses out of voltage band).
  PJM: every parsed violation record is thermal; voltage violation statements appear in 2 of 49
  reports. Same direction: thermal binds, voltage rarely does.
- Contingency mix. The engine's Step 2 uses single outages (P1) and P1+P7. PJM's records cite
  breaker (P4) and tower (P7) contingencies at least as often as single ones in the old serial
  studies, and P4 is the second most cited code in TC2. The engine has no P2/P4 (stuck breaker,
  bus fault) set; that is a real gap, since those make up a large share of what PJM reports.
- AC vs DC. Old feasibility studies report DC results only (23 of 23 records); system impact and
  TC2 records are AC (47 of 49, 222 of 222). That matches the engine's Step 1b point that DC
  screening misses AC violations, and shows PJM itself moved to AC for the binding study.
- Upgrades. PJM facilities studies are dominated by terminal equipment, breaker replacement and
  substation work, not reconductoring; the engine has only line, transformer and reactive classes.
  The engine's class list is too narrow for the facilities stage.
- Cost. The parsed per-report totals run from tens of thousands of dollars to hundreds of millions,
  the same span of orders of magnitude as the engine's illustrative per-cluster ranges in
  RESULTS_COSTS.md; these are different grids and the parsed totals are not allocated costs (next
  section), so no closer comparison is made.
- Timeline. The latest facilities report comes out a median 5 years after submission (system
  impact 2, feasibility 1), and the two TC2 Phase II reports (2021 entrants) 5 years after. For
  comparison, the queue file's 2008-2017 entrants that reached operation took a median 3.105 years
  (results/queue_impact.json); report years include later revisions, so they overstate first-issue
  lags.

## Failures and limits
- Recall is poor for older formats. 11 of 16 feasibility and 11 of 16 system impact reports gave
  no parsed records and no explicit "no violations" statement: their tables are scanned or laid out
  in ways the three patterns (prose "loads from x% to y%", 2018-2021 PDF table rows, TC2 HTML cells)
  do not catch. Counts above are lower bounds, not a census.
- "Largest total $" is the largest dollar figure on a line with "total", which can be a whole
  upgrade's cost (for example $880.3M on AF1-101, where the second column, $389.7M, is a different
  figure) or a transmission project's estimate ($600M, the Pioneer 765 kV project in Y2-116), not
  the project's allocation.
- Upgrade class "other" is large because the text after an upgrade ID in a PDF table is often
  another column.
- Report year is the latest date in the header, so revised reports count at their last revision.
- 49 reports out of 10,988 indexed; no Transition Cycle 1 or Cycle 1 reports were sampled.
