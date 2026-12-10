# Pre-registered test: does engine headroom track NESO's contracted connection dates? (written Dec 9, 2026, before any run)

**Data.** Open GB case from `bench/gb_case.py` (ETYS 2025 Appendix B, TEC register of Dec 7 2026, FES 2024 demand),
winter ratings and winter peak demand. Queue = TEC register rows that are not Built, with a positive MW increase and a
"MW Effective From" year, matched to an existing substation.

**Measure.** For each of the 40 existing substations with the most queued MW: the largest new generation its
highest-voltage busbar can take in full AC under every usable single-branch outage (`headroom_p1_mw`,
`bench/gb_headroom.py`). For the same site: the MW-weighted mean contracted connection year of its queued projects.

**Hypothesis.** Sites with less headroom were given later connection dates (they need reinforcement first).

**Test, fixed now.** Spearman rank correlation between `headroom_p1_mw` and the MW-weighted year, over sites with at
least two queued projects. The hypothesis is supported only if rho < 0 and the one-sided p-value < 0.05. Whatever the
result, it is reported, together with the number of sites.

**Known confounds, stated before the result.** Connection dates also depend on reinforcement plans, consenting,
NESO's Gate 2 reordering and project readiness; the dispatch in the open case is an approximation, not NESO's
background; offshore radials and HVDC links are not modelled. A null result would not show that the engine is wrong,
and a positive one would not show that NESO uses the same reasoning.

## Added Dec 10, after the first result (not pre-registered)
The pre-registered test was run and not supported (docs/RESULT_GB.md). A second run applies the distribution-factor
rule (`--dfax=0.05`). It was chosen after seeing the first result, so it is exploratory and will be reported as such,
next to the pre-registered result, never in place of it.
