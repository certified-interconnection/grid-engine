# Realism check: engine headroom vs published DNO data (post hoc)

**What:** compare the engine's transmission headroom (5% DFAX, all four seasons) with what SSEN publishes for the same grid supply points. Source: SSEN GSP layer, mirrored at github.com/rhystheblob/gb-grid-map (`data/gsp.geojson`, also `bsp.geojson`, `substations.geojson`). Script: `validation/dno_compare.py`. Output: `results/gb_dno_compare.json`.

**Not pre-registered.** I ran this after the main results.

## Coverage
- The public data only covers SSEN (SHEPD in the north of Scotland and SEPD in southern England): 86 GSPs. The other DNOs aren't in this source.
- 6 of the 80 engine sites match an SSEN GSP by site code: CHIC, COWL, ECLA, KINT, MELK, NURS.

## Result
| Site | Engine min-season headroom (MW) | SSEN gen RAG | SSEN contracted / connected gen |
|---|---|---|---|
| KINT Kintore | 0 | Red | 4.36 |
| NURS Nursling | 94 | Red | 4.57 |
| CHIC Chickerell | 2,250 | Red | 1.81 |
| ECLA East Claydon | 4,313 | Red | 6.52 |
| COWL Cowley | 4,875 | Red | 2.10 |
| MELK Melksham | 5,063 | Red | 3.30 |

- **All 6 are Red at the DNO.** Across all 78 SSEN GSPs that have a status, 59 are Red, 18 Green and 1 Amber. So the RAG status can't separate good sites from bad ones.
- The DNO "constraint" at every matched site is substation thermal capacity, meaning the 132/33 kV GSP transformers. The engine measures the 275/400 kV transmission network behind them. These are different layers, so disagreement is expected.
- Engine headroom vs SSEN oversubscription (contracted / connected): Spearman rho = -0.26, n = 6, p = 0.62. That's the expected sign but nowhere near significant.

## What this means
- The two sites the engine flags as full (Kintore, Nursling) are also heavily oversubscribed at the DNO (more than 4x contracted vs connected). That's consistent, but it's 2 sites.
- This doesn't validate the engine. Public DNO headroom is too coarse (almost everything is Red) and sits at the wrong voltage level.
- A real external check needs transmission-level data: NESO's TEC register / Gate 2 queue outcomes by site, or ETYS boundary capability. That's the next step if time allows.
