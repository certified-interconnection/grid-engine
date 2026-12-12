"""Generation headroom at GB substations with queued projects, on the open GB case (bench/gb_case.py), and the
pre-registered test against NESO's contracted connection dates (docs/GB_PREREGISTRATION.md).

For each of the --sites existing substations with the most queued (not yet built) MW in the TEC register: the largest
new generation the site's highest-voltage busbar can take, in full AC, with no outage (N-0) and under every usable
single-branch outage (P1, winter ratings), using the engine's CapacityStudy. Outages the grid cannot already pass are
dropped first (usable_contingencies), so a request is never blamed for what is already there.

    python bench/gb_headroom.py [--sites=40] [--season=winter] [--cap=3000] [--budget=SECONDS] [--resume=1]
    -> results/gb_headroom_<season>.json
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time
from collections import defaultdict

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from gridengine import Engine, p1                                         # noqa: E402
from gridengine.capacity import CapacityStudy, usable_contingencies      # noqa: E402
from gridengine.utility_io import load_network                           # noqa: E402


def flag(name, default=None, cast=str):
    for a in sys.argv[1:]:
        if a.startswith(f"--{name}="):
            return cast(a.split("=", 1)[1])
    return default


SEASON = flag("season", "winter")
NSITES = flag("sites", 40, int)
FIRST = flag("first", 0, int)           # skip the FIRST largest-queue sites (0 = the original 40)
CAP = flag("cap", 3000.0, float)
BUDGET = flag("budget", None, float)
RESUME = bool(flag("resume", 0, int))
MAXC = flag("maxconts", None, int)        # smoke tests only: first N outages
DFAX = flag("dfax", 0.0, float)          # 0.05 = PJM-style rule: charge an overload only where the request adds >= 5% of its MW
OUT = os.path.join(ROOT, "results", f"gb_headroom_{SEASON}" + (f"_dfax{flag('dfax', 0.0, float):g}" if flag("dfax", 0.0, float) else "") + (f"_from{FIRST}" if FIRST else "") + ".json")


def main():
    t0 = time.time()
    meta = json.load(open(os.path.join(ROOT, "results", f"gb_case_{SEASON}.json")))
    names = meta["node_names"]
    case = load_network(os.path.join(ROOT, "data", "gb", f"gb_{SEASON}.m"))
    E = Engine(case)
    base, _ = E.run()
    ld0 = np.atleast_2d(base["generic_branch"]["loading"])[0]
    E.unmonitored = ld0 > 1.0                    # overloaded with no request and no outage: monitored out, listed
    unmon = [dict(branch=f"{names[int(case['branch'][i, 0])]}-{names[int(case['branch'][i, 1])]}",
                  base_loading=round(float(ld0[i]), 3)) for i in np.nonzero(E.unmonitored)[0]]
    print("monitored out (overloaded in the base case):", unmon, flush=True)
    by_site = defaultdict(list)
    for i, n in enumerate(names):
        by_site[n[:4].upper()].append(i)
    kv = case["bus"][:, 9]
    q = defaultdict(list)
    for p in meta["queue"]:
        if p["site"] and p["site"] in by_site and p["year"]:
            q[p["site"]].append(p)
    sites = sorted(q, key=lambda s: -sum(p["mw"] for p in q[s]))[FIRST:FIRST + NSITES]
    conts = p1(E.branches)[:MAXC] if MAXC else p1(E.branches)
    keep, dropped = usable_contingencies(CapacityStudy(E, [0], share_baseline=True), conts)   # engine default: drop only no-solution cases
    print(f"{len(conts)} P1 outages, {len(keep)} usable, {len(dropped)} dropped; {len(sites)} sites", flush=True)
    done = {}
    if RESUME and os.path.exists(OUT):
        done = {r["site"]: r for r in json.load(open(OUT)).get("sites", [])}
    out = list(done.values())
    for s in sites:
        if s in done:
            continue
        if BUDGET and time.time() - t0 > BUDGET:
            print("budget reached", flush=True); break
        hi = kv[by_site[s]].max()
        bus = int(min(i for i in by_site[s] if kv[i] == hi))
        t = time.time()
        cs = CapacityStudy(E, [bus], dfax=DFAX)
        n0 = cs.capacity([dict(bus=bus, mw=CAP, kind="gen")], [], tol=0.02)
        n1 = cs.capacity([dict(bus=bus, mw=CAP, kind="gen")], keep, tol=0.02)
        mw = [p["mw"] for p in q[s]]; yrs = [p["year"] for p in q[s]]
        wmed = sorted(yrs)[len(yrs) // 2]
        rec = dict(site=s, node=names[bus], kv=float(hi), queued_mw=round(sum(mw), 1), queued_projects=len(mw),
                   median_contract_year=wmed, mw_weighted_year=round(float(np.average(yrs, weights=mw)), 2),
                   headroom_n0_mw=round(float(n0["mw"]), 1), headroom_p1_mw=round(float(n1["mw"]), 1),
                   binding=n1.get("binding"), solves=int(cs.solves), seconds=round(time.time() - t, 1))
        out.append(rec)
        print(s, names[bus], "N-0", rec["headroom_n0_mw"], "P1", rec["headroom_p1_mw"], "MW | queued",
              rec["queued_mw"], "median year", wmed, rec["seconds"], "s", flush=True)
        _write(out, meta, len(conts), len(keep), sites, t0, partial=True, unmon=unmon)
    _write(out, meta, len(conts), len(keep), sites, t0, partial=len(out) < len(sites), unmon=unmon)


def _write(out, meta, n_conts, n_keep, sites, t0, partial, unmon=None):
    from scipy.stats import spearmanr
    test = None
    xs = [r for r in out if r["queued_projects"] >= 2]
    if len(xs) >= 8:
        rho, p2 = spearmanr([r["headroom_p1_mw"] for r in xs], [r["mw_weighted_year"] for r in xs])
        p1side = p2 / 2 if rho < 0 else 1 - p2 / 2
        test = dict(n_sites=len(xs), spearman_rho=round(float(rho), 3), p_one_sided=round(float(p1side), 4),
                    passes=bool(rho < 0 and p1side < 0.05),
                    rule="pre-registered in docs/GB_PREREGISTRATION.md: rho < 0 and one-sided p < 0.05")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(dict(season=SEASON, case_report=meta["report"], p1_outages=n_conts, usable=n_keep, cap_mw=CAP, dfax=DFAX,
                   sites_planned=sites, partial=partial, monitored_out=unmon, seconds=round(time.time() - t0, 1), test=test, sites=out),
              open(OUT, "w"), indent=1)


if __name__ == "__main__":
    main()
