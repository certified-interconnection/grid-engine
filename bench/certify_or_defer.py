"""Certify-or-defer vs the scaled-linear baseline, on the AC capacity maps already computed.

For every (grid, season, bus, kind) the map gives the AC capacity y under the usable single-outage set. The DC (linear)
capacity x is computed here on exactly the same grid, ratings and outage set (gridengine.dc.Lodf, milliseconds). A
request of size R, drawn from PJM's active queue sizes scaled to the grid, fits if R <= y.

A screen answers each request one of two ways: certify "fits" with no AC study, or defer it to the full AC study
(always right, costs a study). Methods:
  linear      certify if x >= R                       (what a DC/DFAX screen does)
  scaled-0.95 certify if 0.95 x >= R                  (the baseline that beat the earlier certified screen)
  cod-global  certify if a x >= R, a = the split-conformal lower quantile of y/x at level delta on the calibration
              rows (P(y < a x) <= delta for an exchangeable new row)
  cod-group   as cod-global, with one a per group (kind x DC-margin tercile); Mondrian conformal, same guarantee per group
Protocol: leave one season out. Calibrate on two seasons of a grid, test on the third; never calibrate across grids
(that transfer failed before: IEEE 118 -> IEEE 300 certified picks failed 61%).
Reported per method: certified share (work saved), false-certify share (R > y among all requests, and among certified),
and the oracle global scale factor that would reach the same error on the test season (chosen after the fact, so it
is NOT a usable method; it shows how close the calibrated factor gets).
Usage: python bench/certify_or_defer.py [delta=0.05] [draws=5]"""
from __future__ import annotations

import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gridengine import Engine, apply_season, load_case, p1, SEASONS            # noqa: E402
from gridengine.capacity import CapacityStudy, usable_contingencies
from gridengine.contingencies import p2, p4_sample           # noqa: E402
from gridengine.dc import Lodf                                                # noqa: E402
import queue_requests as qr                                                    # noqa: E402

DELTA = float(sys.argv[1]) if len(sys.argv) > 1 else 0.05
DRAWS = int(sys.argv[2]) if len(sys.argv) > 2 else 5
GRIDS = {"case118": ("results/capacity_case118.json", False), "case300": ("results/capacity_case300_map.json", True)}
# Optional: evaluate against a map built with another outage set (bench/capacity_study.py --mapset=...).
# GE_TRUTH=P1+P2+P4 GE_MAPS=case118:results/capacity_case118_p2p4.json:1
TRUTH = os.environ.get("GE_TRUTH", "P1")
if os.environ.get("GE_MAPS"):
    # grid:path[:drop], drop=1 removes outages already insecure before any request (match the map's --dropinsecure)
    _m = [x.split(":") for x in os.environ["GE_MAPS"].split(",")]
    GRIDS = {m[0]: (m[1], bool(int(m[2])) if len(m) > 2 else GRIDS.get(m[0], (None, False))[1]) for m in _m}


def conformal_lower(ratios, delta):
    """Split-conformal lower bound a with P(new ratio < a) <= delta: the floor(delta*(n+1))-th smallest ratio."""
    r = np.sort(np.asarray(ratios, float)); n = len(r)
    k = int(np.floor(delta * (n + 1)))
    return 0.0 if k < 1 else float(r[k - 1])


def rows_for(grid):
    path, drop = GRIDS[grid]
    d = json.load(open(path)); cap = float(d["map_cap_mw"])
    base = Engine(load_case(grid))
    out = []
    for s in SEASONS:
        E = Engine(apply_season(base.case, s))
        conts = p1(E.branches) if TRUTH == "P1" else p1(E.branches) + p2(E.branches) + p4_sample(E.branches, n=200, seed=0)
        keep = usable_contingencies(CapacityStudy(E, [0], share_baseline=True, drop_insecure=drop), conts)[0]
        t = time.time(); L = Lodf(E.case, keep); t_build = time.time() - t
        rows = [r for r in d["map"] if r["season"] == s]
        t = time.time()
        for r in rows:
            x = L.capacity(r["bus"], r["kind"], cap)
            out.append(dict(season=s, bus=r["bus"], kind=r["kind"], x=x, y=float(r[TRUTH]["mw"]),
                            capped=bool(r[TRUTH].get("capped", False))))
        print(grid, s, len(rows), "rows, DC build", round(t_build, 2), "s, per-row DC", round((time.time() - t) / len(rows) * 1e3, 2), "ms",
              flush=True)
    total = float(base.case["bus"][:, 2].sum())
    return out, cap, total


def evaluate(rows, R, groups_fn, a_fn):
    x = np.array([r["x"] for r in rows]); y = np.array([r["y"] for r in rows])
    a = a_fn(rows)
    cert = a * x >= R
    fail = R > y + 1e-9
    return dict(certified=float(cert.mean()), false_certify_all=float((cert & fail).mean()),
                false_certify_among_certified=float((cert & fail).sum() / max(cert.sum(), 1)),
                fits_share=float((~fail).mean()), n=int(len(R)))


def main():
    rng = np.random.default_rng(0)
    pool, _ = qr.sizes()
    res = dict(delta=DELTA, draws=DRAWS, grids={})
    for grid in GRIDS:
        rows, cap, total = rows_for(grid)
        sc = qr.scale(total)
        # DRAWS request sizes per row, PJM sizes scaled to the grid; repeated rows carry their own R
        rr = [dict(r, R=float(min(rng.choice(pool) * sc, cap))) for r in rows for _ in range(DRAWS)]
        # groups: kind x tercile of DC capacity (terciles from the calibration rows)
        folds = {}
        for test in SEASONS:
            cal = [r for r in rr if r["season"] != test and r["x"] > 0]
            tst = [r for r in rr if r["season"] == test]
            R = np.array([r["R"] for r in tst])
            ratio = lambda rs: np.array([r["y"] / r["x"] for r in rs])
            a_glob = conformal_lower(ratio(cal), DELTA)
            edges = np.quantile([r["x"] for r in cal], [1 / 3, 2 / 3])
            g = lambda r: (r["kind"], int(np.searchsorted(edges, r["x"])))
            a_grp = {}
            for key in {g(r) for r in cal}:
                a_grp[key] = conformal_lower(ratio([r for r in cal if g(r) == key]), DELTA)
            m = dict(
                linear=evaluate(tst, R, None, lambda rs: np.ones(len(rs))),
                scaled_095=evaluate(tst, R, None, lambda rs: 0.95 * np.ones(len(rs))),
                cod_global=evaluate(tst, R, None, lambda rs: a_glob * np.ones(len(rs))),
                cod_group=evaluate(tst, R, None, lambda rs: np.array([a_grp.get(g(r), 0.0) for r in rs])))
            m["cod_global"]["a"] = a_glob
            m["cod_group"]["a"] = {f"{k[0]}-t{k[1]}": v for k, v in sorted(a_grp.items())}
            # oracle: the single factor that reaches cod_group's false-certify on this test season (after the fact)
            x = np.array([r["x"] for r in tst]); y = np.array([r["y"] for r in tst])
            target = m["cod_group"]["false_certify_all"]
            best = None
            for c in np.linspace(0, 1.2, 1201):
                cert = c * x >= R; fc = float((cert & (R > y + 1e-9)).mean())
                if fc <= target + 1e-12:
                    best = (c, float(cert.mean()))
            m["oracle_global_at_same_error"] = dict(scale=best[0], certified=best[1]) if best else None
            folds[test] = m
            print(grid, "test", test, {k: (round(v["certified"], 3), round(v["false_certify_all"], 3)) for k, v in m.items()
                                       if isinstance(v, dict) and "certified" in v and "false_certify_all" in v}, flush=True)
        res["grids"][grid] = dict(rows=len(rows), requests=len(rr), cap_mw=cap, grid_scale=sc, folds=folds)
    os.makedirs("results", exist_ok=True)
    json.dump(res, open("results/certify_or_defer.json", "w"), indent=1)
    print("wrote results/certify_or_defer.json")


if __name__ == "__main__":
    main()
