# The real GB transmission network: first headroom run and the pre-registered test (Dec 10, 2026)

**Case.** `bench/gb_case.py` from NESO public data (ETYS 2025 Appendix B, TEC register 7 Dec 2026, interconnector
register, FES 2024 GSP demand): 1,696 buses, published winter ratings, solves in full AC at winter peak. Stated
approximations: dispatch rule, half of switched capacitors in service, offshore radials and intra-GB HVDC left out,
four branches overloaded in the base case monitored out and listed in the result file.

**Run.** Kaggle `ge-gb-headroom`, `results/gb_headroom_winter.json`: 40 existing substations with the most queued MW,
largest new generation at the highest-voltage busbar, N-0 and under all 2,158 usable single-branch outages, 9,106 s.

**Pre-registered test (docs/GB_PREREGISTRATION.md): not supported.** Spearman rho between P1 headroom and the
MW-weighted contracted connection year over 40 sites = +0.047, one-sided p = 0.61. The rule (rho < 0 and p < 0.05) is
not met. This result stands as reported.

**Why it is probably not informative yet (diagnosis after the fact, not a re-test).** Under single outages most sites
come out at or near zero (see the file). With no outage the same sites take thousands of MW. That is the pattern seen
before on IEEE 300 and the Texas breaker run: in an approximate case many outages are already insecure before any
request is added, and the engine charges any request that loads an already-overloaded branch at all. Real studies
only charge a project whose distribution factor on that branch is at least about 5%, a rule built on branch
`p2p4-cod` (`dfax=0.05`). The next run applies that rule and a cleaner dispatch, as a separately labelled second
analysis. It does not replace this result.
