"""Cluster study on a large synthetic grid with real PJM request sizes, screened in DC and re-checked in AC on the
FULL P1 set.

The requests are PJM's active queue (data/pjm_generation_requests.csv, see bench/queue_requests.py): MW capped at
1,500 and scaled by grid load / 67 GW, co-located within a few branches of a seed bus, 5 to 8 requests per cluster,
about 30% of them loads.

Per cluster:
  1. screen: DC loading of every request at full size under every P1 outage (gridengine.dc, one sparse solve per
     outage); the n_screen outages with the largest loading, plus the base case, form the screen;
  2. search: individual capacity, the whole cluster scaled together, the exact best all-or-nothing subset, largest
     first and first come, all in AC on the screen only;
  3. re-check: the best subset the search would admit is solved in AC against the FULL P1 set (base plus every
     single outage). If it fails, the failing outages join the screen and steps 2 and 3 repeat, up to 3 rounds.
Each cluster is appended to the JSON as soon as it finishes, so a killed kernel keeps its clusters.

Usage: python bench/queue_study_large.py <case> [n_clusters] [first_cluster] [n_screen] [chunk]
-> results/queue_large_<case>.json
"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, apply_season, dc, load_case, p1
from gridengine.capacity import CapacityStudy
from gridengine.cases import drop_stiff_phase_shifts
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import queue_requests as qr

CASE = sys.argv[1]
NCL = int(sys.argv[2]) if len(sys.argv) > 2 else 20
FIRST = int(sys.argv[3]) if len(sys.argv) > 3 else 0
NSCREEN = int(sys.argv[4]) if len(sys.argv) > 4 else 50
CHUNK = int(sys.argv[5]) if len(sys.argv) > 5 else 100
SEASON = "summer_peak"
OUT = f"results/queue_large_{CASE}.json"


def dc_screen(case, reqs, conts, n):
    """The n P1 outages with the largest DC loading when every request is at full size."""
    d = dc._parts(case)
    rate = np.where(d["rate"] > 0, d["rate"], np.inf)
    v = np.zeros(d["nb"])
    for r in reqs:
        v += r["mw"] * dc._direction(d, int(r["bus"]), r["kind"])
    loads = []
    for c in conts:
        F = dc._solve(np.vstack([d["p"], d["p"] + v]), d, c)[:, 1]
        loads.append(float(np.max(np.abs(F) / rate)))
    order = np.argsort(loads)[::-1][:n]
    return [conts[i] for i in sorted(order)], {str(conts[i][0]): loads[i] for i in order[:5]}


def main():
    t0 = time.time()
    case = load_case(CASE)
    case, dropped = drop_stiff_phase_shifts(case)
    base = Engine(case, rating_sample=500)
    conts_full = p1(base.branches)
    eng = Engine(apply_season(base.case, SEASON))
    mw_pool, fuels = qr.sizes()
    total = float(eng.case["bus"][:, 2].sum())
    scale = qr.scale(total)
    G = qr.graph(eng.branches)
    out = dict(case=CASE, season=SEASON, n_bus=int(case["bus"].shape[0]), p1_count=len(conts_full),
               n_clusters=NCL, first_cluster=FIRST, n_screen=NSCREEN,
               ratings=base.ratings, q_limits=base.q_limits, phase_shift_regularization=dict(branches=len(dropped)),
               queue=dict(file="data/pjm_generation_requests.csv", active_sizes=int(len(mw_pool)),
                          pool_mw_max=float(mw_pool.max()), pool_mw_median=float(np.median(mw_pool)),
                          grid_scale=scale, pjm_load_mw=qr.PJM_LOAD_MW, cap_mw=qr.CAP_MW),
               clusters=[], events=[])
    if os.path.exists(OUT):
        old = json.load(open(OUT))
        out["clusters"] = old.get("clusters", [])
    os.makedirs("results", exist_ok=True)

    for i in range(FIRST, FIRST + NCL):
        t = time.time()
        rng = np.random.default_rng(2000 + i)
        cl = qr.cluster_requests(G, rng, mw_pool, grid_scale=scale)
        reqs = cl["requests"]
        cs = CapacityStudy(eng, sorted(set(r["bus"] for r in reqs)))
        screen, dc_top = dc_screen(eng.case, reqs, conts_full, NSCREEN)
        rec = dict(seed=i, center=cl["center"], requests=reqs, sizes_pjm=cl["sizes_pjm"], max_hops=cl["max_hops"],
                   sum_mw=round(float(sum(r["mw"] for r in reqs)), 1), dc_screen_top=dc_top, rounds=[])
        final = None
        for rnd in range(3):
            ind = cs.individual(reqs, screen, tol=0.02)
            jt = cs.joint(reqs, screen, tol=0.02)
            best = cs.best_subset(reqs, screen)
            lf = cs.admit(reqs, screen)
            qo = cs.admit(reqs, screen, order=list(rng.permutation(len(reqs))))
            a = np.zeros(len(reqs))
            for j in best["admitted"]:
                a[j] = 1.0
            if best["admitted"]:
                ok, r = cs.secure(reqs, a, conts_full)
            else:
                ok, r = True, None
            failing = []
            if not ok:
                bad = np.nonzero(~cs._ok(r, cs._baseline([()] + list(conts_full)))[0])[0]
                failing = [conts_full[k - 1] for k in bad if k > 0][:20]
            rec["rounds"].append(dict(
                round=rnd, screen_size=len(screen),
                individual=ind, joint_mw=round(jt["mw"], 1), joint_t=round(jt["t"], 4), joint_binding=jt["binding"],
                best_subset=best, largest_first=lf, queue=qo,
                sum_individual_mw=round(float(sum(x["capacity_mw"] for x in ind)), 1),
                fits_alone_mw=round(float(sum(r_["mw"] for r_, x in zip(reqs, ind) if x["fits"])), 1),
                recheck_full=bool(ok), recheck_failing=int(len(failing)),
                recheck_binding=(cs._binding(r, cs._ok(r, cs._baseline([()] + list(conts_full)))[0],
                                             [()] + list(conts_full)) if not ok else None),
            ))
            final = rec["rounds"][-1]
            if ok:
                break
            screen = screen + [c for c in failing if c not in screen]
            print(" cluster", i, "round", rnd, "recheck failed, screen ->", len(screen), flush=True)
        rec.update(admitted=final["best_subset"]["admitted"], admitted_mw=final["best_subset"]["mw"],
                   recheck_full=final["recheck_full"], rounds_used=len(rec["rounds"]),
                   solves=cs.solves, seconds=round(time.time() - t, 1))
        out["clusters"].append(rec)
        json.dump(out, open(OUT, "w"), indent=1, default=float)
        print("cluster", i, "requests", len(reqs), "MW", rec["sum_mw"], "admitted", rec["admitted_mw"],
              "full re-check", rec["recheck_full"], "rounds", rec["rounds_used"], "s", rec["seconds"], flush=True)
    out["wall_seconds"] = round(time.time() - t0, 1)
    json.dump(out, open(OUT, "w"), indent=1, default=float)
    print("wrote", OUT, flush=True)


if __name__ == "__main__":
    main()
