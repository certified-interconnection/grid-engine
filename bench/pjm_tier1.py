"""PJM's published Tier-1 rule, reproduced on public grids and checked in full AC.

Bernabeu, Martin, Graf, Chen, Callagham and Ulmer (PJM), "Reimagining the Queue: Optimization-Guided Generation
Interconnection", IEEE PES GM 2026: choose the projects x_j in {0,1} that maximize sum_j P_j x_j subject to
|F_base(i,k) + sum_j DFAX(i,j,k) P_j x_j| <= F_limit(i) for every element i and N-1 contingency k (linear sensitivities,
thermal only). The selected set is Tier-1 (no network upgrades). On PJM's Transition Cycle 1 they report 62 projects,
7,868 MW in Tier-1, and a Monte Carlo of random Tier-1 withdrawals (about 70% chance of two or fewer overloads) run on
the same linear model. They state that results are validated in full AC but give no AC numbers.

Here, on the clusters of results/queue_large_case_ACTIVSg2000.json (synthetic 2,000-bus Texas grid, request sizes from
PJM's queue), for each cluster:
  1. Tier-1 pick = exact best subset under the linear N-1 model (gridengine.dc.Lodf.best_subset, every single outage the
     grid can pass), the same optimization as the paper for clusters of 5 to 8 requests.
  2. Full AC check of that pick under every single outage (CapacityStudy.secure, pre-existing violations not charged).
  3. The engine's own AC-verified best subset (already in the file) for comparison.
  4. Withdrawal Monte Carlo, in AC: drop a random subset of the Tier-1 projects (as in the paper: a random count, then
     a uniform draw) and AC-check what's left. `--mc=N` draws per cluster (default 20).

    python bench/pjm_tier1.py [--mc=20] [--clusters=K] -> results/pjm_tier1_case_ACTIVSg2000.json
"""
from __future__ import annotations

import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, apply_season, load_case, p1                    # noqa: E402
from gridengine.capacity import CapacityStudy, usable_contingencies          # noqa: E402
from gridengine.dc import Lodf                                                # noqa: E402


def flag(name, default=None, cast=str):
    for a in sys.argv[1:]:
        if a.startswith(f"--{name}="):
            return cast(a.split("=", 1)[1])
    return default


MC = flag("mc", 20, int)
NCL = flag("clusters", None, int)
SRC = flag("src", "results/queue_large_case_ACTIVSg2000.json")
OUT = flag("out", "results/pjm_tier1_case_ACTIVSg2000.json")


def main():
    d = json.load(open(SRC))
    season = d.get("season", "summer_peak")
    E = Engine(apply_season(load_case(d["case"]), season))
    keep = usable_contingencies(CapacityStudy(E, [0], share_baseline=True), p1(E.branches))[0]
    L = Lodf(E.case, keep)
    rng = np.random.default_rng(0)
    out = []
    clusters = d["clusters"][:NCL] if NCL else d["clusters"]
    for ci, c in enumerate(clusters):
        t = time.time()
        reqs = [dict(bus=int(r["bus"]), mw=float(r["mw"]), kind=r["kind"]) for r in c["requests"]]
        pick = L.best_subset(reqs)
        adm = [reqs[j] for j in pick["admitted"]]
        cs = CapacityStudy(E, sorted({r["bus"] for r in reqs}))
        ok, r = cs.secure(adm, np.ones(len(adm)), keep) if adm else (True, None)
        worst = float(np.nanmax(r["max_loading"])) if r is not None else 0.0
        nviol = int((~cs._ok(r, cs._baseline([()] + list(cs.keep(keep))))).sum()) if r is not None else 0
        mc = []
        if adm and MC:
            for _ in range(MC):
                m = int(rng.integers(1, len(adm) + 1))
                drop = set(int(i) for i in rng.choice(len(adm), size=m, replace=True))
                rest = [a for i, a in enumerate(adm) if i not in drop]
                if not rest:
                    mc.append(dict(n_dropped=len(drop), secure=True)); continue
                okm, _ = cs.secure(rest, np.ones(len(rest)), keep)
                mc.append(dict(n_dropped=len(drop), secure=bool(okm)))
        rec = dict(cluster=ci, center=c.get("center"), n_requests=len(reqs), sum_mw=float(sum(r["mw"] for r in reqs)),
                   tier1_mw=float(pick["mw"]), tier1_n=len(adm), tier1_ac_secure=bool(ok), tier1_ac_cases_failing=nviol,
                   tier1_ac_worst_loading=worst, engine_ac_best_mw=float(c.get("admitted_mw", np.nan)),
                   mc=mc, seconds=round(time.time() - t, 1))
        out.append(rec)
        print(ci, "Tier-1", round(pick["mw"]), "MW", "AC secure" if ok else f"AC INSECURE ({nviol} outages)",
              "| engine AC best", rec["engine_ac_best_mw"], "| MC secure", sum(m["secure"] for m in mc), "/", len(mc), rec["seconds"], "s", flush=True)
    s = dict(clusters=len(out), tier1_ac_insecure=sum(not r["tier1_ac_secure"] for r in out),
             tier1_mw=sum(r["tier1_mw"] for r in out), tier1_mw_ac_secure=sum(r["tier1_mw"] for r in out if r["tier1_ac_secure"]),
             engine_ac_best_mw=float(np.nansum([r["engine_ac_best_mw"] for r in out])),
             mc_draws=sum(len(r["mc"]) for r in out), mc_secure=sum(m["secure"] for r in out for m in r["mc"]))
    print(s)
    os.makedirs("results", exist_ok=True)
    json.dump(dict(case=d["case"], season=season, outages=len(keep), source=SRC, summary=s, clusters=out), open(OUT, "w"), indent=1)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
