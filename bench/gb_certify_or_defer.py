"""Certify-or-defer on the real GB transmission grid (post hoc, after the four-season headroom runs).

For each of the 40 sites and each season, the AC headroom y comes from the committed gb_headroom runs (5% DFAX rule,
every usable single outage, full AC). The linear (DC) headroom x is computed here on the same case, the same outage
set, the same monitored-out branches and the same 5% DFAX rule (gridengine.dc.Lodf, milliseconds per site).

Requests are the real queued projects at each site from NESO's TEC register (built projects excluded by the queue
filter in gb_case.py), each sized at its contracted MW and capped at the study cap. A request fits if MW <= y.

Methods (as in bench/certify_or_defer.py):
  linear       certify if x >= R
  scaled-0.95  certify if 0.95 x >= R
  cod-global   certify if a x >= R, a = split-conformal lower quantile of y/x at level delta on the calibration rows
  cod-group    one a per tercile of x (Mondrian conformal)
Protocols: (1) leave one season out (calibrate on three seasons, test on the fourth; the same sites appear on both
sides), and (2) when sites 41-80 have been run, new sites: calibrate on one block of 40 sites, test on the other.
Usage: python bench/gb_certify_or_defer.py [delta=0.05]   (needs data/gb/gb_<season>.m from bench/gb_case.py)"""
from __future__ import annotations

import json
import os
import sys
import time

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from gridengine import Engine, p1                                         # noqa: E402
from gridengine.capacity import CapacityStudy, usable_contingencies      # noqa: E402
from gridengine.dc import Lodf                                           # noqa: E402
from gridengine.utility_io import load_network                           # noqa: E402

DELTA = float(sys.argv[1]) if len(sys.argv) > 1 else 0.05
DFAX = 0.05
SEASONS = ["winter", "spring", "summer", "autumn"]
AC = {"winter": "kaggle_out/dfax/results/gb_headroom_winter_dfax0.05.json"}
AC.update({s: f"kaggle_out/{s}/results/gb_headroom_{s}_dfax0.05.json" for s in SEASONS[1:]})
AC_B = {s: f"kaggle_out/b/{s}/results/gb_headroom_{s}_dfax0.05_from40.json" for s in SEASONS}   # sites 41-80, if present


def conformal_lower(ratios, delta):
    r = np.sort(np.asarray(ratios, float)); n = len(r)
    k = int(np.floor(delta * (n + 1)))
    return 0.0 if k < 1 else float(r[k - 1])


def rows_for(season):
    acs = [(0, json.load(open(os.path.join(ROOT, AC[season]))))]
    if os.path.exists(os.path.join(ROOT, AC_B[season])):
        acs.append((1, json.load(open(os.path.join(ROOT, AC_B[season])))))
    for _, ac in acs:
        assert ac["season"] == season and abs(ac["dfax"] - DFAX) < 1e-12
    cap = float(acs[0][1]["cap_mw"])
    meta = json.load(open(os.path.join(ROOT, "results", f"gb_case_{season}.json")))
    names = meta["node_names"]
    case = load_network(os.path.join(ROOT, "data", "gb", f"gb_{season}.m"))
    E = Engine(case)
    base, _ = E.run()
    ld0 = np.atleast_2d(base["generic_branch"]["loading"])[0]
    unmon = ld0 > 1.0
    keep, _ = usable_contingencies(CapacityStudy(E, [0], share_baseline=True), p1(E.branches))
    t = time.time()
    L = Lodf(E.case, keep)
    assert L.rate.shape[0] == unmon.shape[0], (L.rate.shape, unmon.shape)
    L.rate = np.where(unmon, np.inf, L.rate)
    L.lim[unmon, :] = np.inf
    print(season, len(keep), "outages, monitored out", int(unmon.sum()), "DC build", round(time.time() - t, 1), "s", flush=True)
    idx = {n: i for i, n in enumerate(names)}
    queue = {}
    for p in meta["queue"]:
        if p["site"] and p["mw"]:
            queue.setdefault(p["site"], []).append(float(p["mw"]))
    out = []
    for block, ac in acs:
        for r in ac["sites"]:
            bus = idx[r["node"]]
            x = L.capacity(bus, "gen", cap, dfax=DFAX)
            out.append(dict(season=season, block=block, site=r["site"], x=round(float(x), 1), y=float(r["headroom_p1_mw"]),
                            requests=[min(m, cap) for m in queue.get(r["site"], [])]))
    return out


def evaluate(rows, a_of):
    cert = fail = n = 0
    for r in rows:
        a = a_of(r)
        for R in r["requests"]:
            c = a * r["x"] >= R; f = R > r["y"] + 1e-9
            cert += c; fail += c and f; n += 1
    return dict(requests=n, certified=cert / max(n, 1), false_certify_all=fail / max(n, 1),
                false_certify_among_certified=fail / max(cert, 1))


def main():
    rows = []
    for s in SEASONS:
        rows += rows_for(s)
    res = dict(delta=DELTA, dfax=DFAX, rows=rows, folds={})
    xs = np.array([r["x"] for r in rows]); ys = np.array([r["y"] for r in rows])
    pos = xs > 0
    res["dc_vs_ac"] = dict(n=len(rows), dc_above_ac_share=float((xs > ys + 1).mean()),
                           median_ratio_ac_over_dc=float(np.median(ys[pos] / xs[pos])) if pos.any() else None)
    print("DC vs AC:", res["dc_vs_ac"], flush=True)
    splits = [(f"season:{s}", lambda r, s=s: r["season"] != s) for s in SEASONS]
    if len({r["block"] for r in rows}) == 2:
        # new sites: calibrate on one block of 40 sites (all seasons), test on the other block (all seasons)
        splits += [("sites:1-40->41-80", lambda r: r["block"] == 0), ("sites:41-80->1-40", lambda r: r["block"] == 1)]
    for test, is_cal in splits:
        cal = [r for r in rows if is_cal(r) and r["x"] > 0]
        tst = [r for r in rows if not is_cal(r)]
        ratio = lambda rs: [r["y"] / r["x"] for r in rs]
        a_glob = conformal_lower(ratio(cal), DELTA)
        edges = np.quantile([r["x"] for r in cal], [1 / 3, 2 / 3])
        g = lambda r: int(np.searchsorted(edges, r["x"]))
        a_grp = {k: conformal_lower(ratio([r for r in cal if g(r) == k]), DELTA) for k in {g(r) for r in cal}}
        m = dict(linear=evaluate(tst, lambda r: 1.0), scaled_095=evaluate(tst, lambda r: 0.95),
                 cod_global=evaluate(tst, lambda r: a_glob), cod_group=evaluate(tst, lambda r: a_grp.get(g(r), 0.0)))
        m["cod_global"]["a"] = a_glob
        m["cod_group"]["a"] = {f"t{k}": v for k, v in sorted(a_grp.items())}
        res["folds"][test] = m
        print("test", test, {k: (round(v["certified"], 3), round(v["false_certify_all"], 3)) for k, v in m.items()}, flush=True)
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    json.dump(res, open(os.path.join(ROOT, "results", "gb_certify_or_defer.json"), "w"), indent=1)
    print("wrote results/gb_certify_or_defer.json")


if __name__ == "__main__":
    main()
