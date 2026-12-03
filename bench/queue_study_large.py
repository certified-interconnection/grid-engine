"""Cluster study on a large synthetic grid with real PJM request sizes, screened in DC and re-checked in AC on the
FULL P1 set.

The requests are PJM's active queue (data/pjm_generation_requests.csv, see bench/queue_requests.py): MW capped at
1,500 and scaled by grid load / 67 GW, co-located within a few branches of a seed bus, 5 to 8 requests per cluster,
about 30% of them loads.

Per cluster:
  1. screen: DC loading of every request at full size under the P1 outages (gridengine.dc, one sparse solve per
     outage, over the whole P1 set or a seeded pool of it); the n_screen outages with the largest loading, plus the
     base case, form the screen;
  2. search: individual capacity, the whole cluster scaled together, the exact best all-or-nothing subset, largest
     first and first come, all in AC on the screen only;
  3. re-check: the best subset the search would admit is solved in AC against the FULL P1 set (base plus every
     single outage), chunk by chunk, and compared with the base case of the same full set. If it fails, the failing
     outages join the screen and steps 2 and 3 repeat, up to 3 rounds.
The base case of the full P1 set does not depend on the cluster, so it is solved once and cached in
results/queue_baseline_<case>.json; every cluster re-uses it, which is what makes the full re-check affordable.
Each cluster is appended to the JSON as soon as it finishes, so a killed kernel keeps its clusters.

Phase shifts use gridengine.cases.reparameterize_shifts (exact, see results/large_probe.json).

Usage: python bench/queue_study_large.py <case> [n_clusters] [first_cluster] [n_screen] [chunk] [n_pool]
-> results/queue_large_<case>.json
"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, dc, load_case, p1
from gridengine import apply_season
from gridengine.capacity import CapacityStudy
from gridengine.cases import reparameterize_shifts
from power_grid_model import __version__ as pgm_version
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import queue_requests as qr

CASE = sys.argv[1]
NCL = int(sys.argv[2]) if len(sys.argv) > 2 else 20
FIRST = int(sys.argv[3]) if len(sys.argv) > 3 else 0
NSCREEN = int(sys.argv[4]) if len(sys.argv) > 4 else 50
CHUNK = int(sys.argv[5]) if len(sys.argv) > 5 else 100
NPOOL = int(sys.argv[6]) if len(sys.argv) > 6 else 0
SEASON = "summer_peak"
OUT = f"results/queue_large_{CASE}.json"
BASE_OUT = f"results/queue_baseline_{CASE}.json"
KEYS = ("converged", "secure", "max_loading", "vmin", "vmax")


def dc_screen(case, reqs, conts, n):
    """The n P1 outages with the largest DC loading when every request is at full size."""
    d = dc._parts(case)
    rate = np.where(d["rate"] > 0, d["rate"], np.inf)
    v = np.zeros(d["nb"])
    for r in reqs:
        v += r["mw"] * dc._direction(d, int(r["bus"]), r["kind"])
    loads = []
    t = time.perf_counter()
    for c in conts:
        F = dc._solve(np.vstack([d["p"], d["p"] + v]), d, c)[:, 1]
        loads.append(float(np.max(np.abs(F) / rate)))
    order = np.argsort(loads)[::-1][:n]
    top = {str(conts[i]): round(float(loads[i]), 4) for i in order[:5]}
    return [conts[i] for i in sorted(order)], top, round(time.perf_counter() - t, 1)


def base_full(eng, conts_full):
    """Base case of the full P1 set, solved once and cached: it does not depend on the cluster.

    The "all_<key>" arrays line up with [()] + conts_full, i.e. index 0 is the base case, so the re-check can be
    compared case by case with the same set solved without any request."""
    if os.path.exists(BASE_OUT):
        old = json.load(open(BASE_OUT))
        if (old.get("p1_count") == len(conts_full) and old.get("ratings") == eng.ratings
                and all("all_" + k in old for k in KEYS)):
            print("baseline cached", flush=True)
            return old
    t = time.perf_counter()
    b = eng.base_case()
    r = eng.contingency_analysis(list(conts_full), chunk=CHUNK)
    out = dict(case=CASE, p1_count=len(conts_full), ratings=eng.ratings,
               seconds=round(time.perf_counter() - t, 1), case_keys=[()] + list(conts_full),
               **{k: r[k].tolist() for k in KEYS},
               **{"all_" + k: np.r_[np.asarray(b[k]).reshape(1), r[k]].tolist() for k in KEYS},
               base={k: b[k].tolist() for k in KEYS})
    json.dump(out, open(BASE_OUT, "w"))
    print("baseline solved in", out["seconds"], "s", flush=True)
    return out


def recheck(cs, reqs, a, conts_full, base):
    """Full-set AC re-check of one admitted set, chunk by chunk, against the cached base case of the same set."""
    allc = [()] + list(conts_full)
    ok = np.zeros(len(allc), bool)
    r = {k: np.zeros(len(allc)) for k in ("max_loading", "vmin", "vmax")}
    r["converged"] = np.zeros(len(allc), bool)
    for s in range(0, len(allc), CHUNK):
        sl = slice(s, s + CHUNK)
        e = cs._evaluate(reqs, a, allc[sl])
        z = {k: np.asarray(base["all_" + k][sl]) for k in KEYS}
        ok[sl] = cs._ok(e, z)
        for k in r:
            r[k][sl] = e[k]
    return bool(ok.all()), r, ok


def main():
    t0 = time.time()
    case, a0 = reparameterize_shifts(load_case(CASE))
    base = Engine(case, rating_sample=500)
    conts_p1 = p1(base.branches)
    eng = Engine(apply_season(base.case, SEASON))
    mw_pool, fuels = qr.sizes()
    total = float(eng.case["bus"][:, 2].sum())
    scale = qr.scale(total)
    G = qr.graph(eng.branches)
    out = dict(case=CASE, season=SEASON, n_bus=int(case["bus"].shape[0]), p1_count=len(conts_p1),
               n_clusters=NCL, first_cluster=FIRST, n_screen=NSCREEN, n_pool=NPOOL, chunk=CHUNK,
               ratings=base.ratings, q_limits=eng.q_limits, power_grid_model=pgm_version,
               angle_reparameterization=dict(rule="shift_new = BR_SHIFT - (a0_f - a0_t), exact"),
               queue=dict(file="data/pjm_generation_requests.csv", active_sizes=int(len(mw_pool)),
                          pool_mw_max=float(mw_pool.max()), pool_mw_median=float(np.median(mw_pool)),
                          grid_scale=scale, pjm_load_mw=qr.PJM_LOAD_MW, cap_mw=qr.CAP_MW),
               recheck="the admitted set is solved in AC against base plus every P1 outage, chunk by chunk",
               clusters=[], events=[])
    if os.path.exists(OUT):
        old = json.load(open(OUT))
        out["clusters"] = old.get("clusters", [])
    os.makedirs("results", exist_ok=True)
    json.dump(out, open(OUT, "w"), indent=1, default=float)

    bfull = base_full(eng, conts_p1)
    if NPOOL and NPOOL < len(conts_p1):
        pick = np.sort(np.random.default_rng(1).choice(len(conts_p1), size=NPOOL, replace=False))
        pool = [conts_p1[i] for i in pick]
        out["screen_pool"] = dict(n=NPOOL, seed=1, rule="seeded sample of P1 for the DC screen only; the re-check "
                                                       "is always the full P1 set")
        json.dump(out, open(OUT, "w"), indent=1, default=float)
    else:
        pool = conts_p1

    for i in range(FIRST, FIRST + NCL):
        t = time.time()
        rng = np.random.default_rng(2000 + i)
        cl = qr.cluster_requests(G, rng, mw_pool, grid_scale=scale)
        reqs = cl["requests"]
        cs = CapacityStudy(eng, sorted(set(r["bus"] for r in reqs)))
        screen, dc_top, dc_seconds = dc_screen(eng.case, reqs, pool, NSCREEN)
        rec = dict(seed=i, center=cl["center"], requests=reqs, sizes_pjm=cl["sizes_pjm"], max_hops=cl["max_hops"],
                   sum_mw=round(float(sum(r["mw"] for r in reqs)), 1), dc_screen_top=dc_top,
                   dc_screen_seconds=dc_seconds, dc_screen_pool=len(pool), rounds=[])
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
                ok, r, okmask = recheck(cs, reqs, a, conts_p1, bfull)
            else:
                ok, r, okmask = True, None, np.ones(len(conts_p1) + 1, bool)
            failing = [conts_p1[k - 1] for k in np.nonzero(~okmask)[0] if k > 0][:20]
            pre = int((~np.asarray(bfull["secure"], bool)).sum())
            rec["rounds"].append(dict(
                round=rnd, screen_size=len(screen), baseline_insecure_cases=pre,
                individual=ind, joint_mw=round(jt["mw"], 1), joint_t=round(jt["t"], 4), joint_binding=jt["binding"],
                best_subset=best, largest_first=lf, queue=qo,
                sum_individual_mw=round(float(sum(x["capacity_mw"] for x in ind)), 1),
                fits_alone_mw=round(float(sum(r_["mw"] for r_, x in zip(reqs, ind) if x["fits"])), 1),
                recheck_full=bool(ok), recheck_failing=int(len(failing)),
                recheck_binding=(cs._binding(r, okmask, [()] + list(conts_p1)) if not ok else None),
            ))
            final = rec["rounds"][-1]
            print(" cluster", i, "round", rnd, "best", best["mw"], "MW, full re-check", ok,
                  "failing", len(failing), flush=True)
            if ok:
                break
            screen = screen + [c for c in failing if c not in screen]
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
