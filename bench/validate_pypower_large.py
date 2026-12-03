"""PYPOWER cross-check on a seeded sample of P1 outages, for the large grids.

Same idea as bench/validate_pypower.py: solve the same MATPOWER arrays in grid-engine (Power Grid Model, one batch)
and in PYPOWER (one runpf per outage, no reactive limits, tolerance 1e-10) and compare bus voltage magnitudes and
angles. On these grids running PYPOWER on all P1 outages is hours of single-threaded work, so the sample is 200
outages drawn with numpy default_rng(0) from the P1 set, plus the base case.

The engine case is the phase-shift reparameterization of gridengine.cases.reparameterize_shifts, which is exact:
per-branch flows are unchanged and the solution angles are the original ones plus the reference field, so this script
adds a0 back before comparing angles with PYPOWER's run of the case as published. The JSON records a0 and the
reparameterization rule, so the comparison can be repeated.

Usage: python bench/validate_pypower_large.py <case> [n_sample] [season] [chunk]
-> results/validate_pypower_large_<case>.json
"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, apply_season, load_case, p1
from gridengine.cases import reparameterize_shifts
from power_grid_model import __version__ as pgm_version
from pypower.api import ppoption, runpf

CASE = sys.argv[1]
NS = int(sys.argv[2]) if len(sys.argv) > 2 else 200
SEASON = sys.argv[3] if len(sys.argv) > 3 else "summer_peak"
CHUNK = int(sys.argv[4]) if len(sys.argv) > 4 else 100
OPT = ppoption(VERBOSE=0, OUT_ALL=0, PF_TOL=1e-10, ENFORCE_Q_LIMS=0, PF_MAX_IT=60)


def q(x):
    x = np.asarray(x, float)
    return {p: float(np.quantile(x, p)) for p in (0.5, 0.9, 0.99, 1.0)} if len(x) else None


def main():
    t0 = time.time()
    pub = load_case(CASE)                     # the case as published: PYPOWER is run on this one
    case, a0 = reparameterize_shifts(pub)     # the exact reparameterization the engine solves
    out = dict(case=CASE, season=SEASON, n_sample=0, p1_count=None,
               sample_seed=0, power_grid_model=pgm_version,
               pypower_runs="the published case, so the angles compared are the published angles; the engine case "
                            "is the shift reparameterization of the same grid",
               angle_reparameterization=dict(rule="shift_new = BR_SHIFT - (a0_f - a0_t), exact",
                                             a0_range_deg=[round(float(a0.min()), 2), round(float(a0.max()), 2)]))
    try:
        eng = Engine(case, rating_sample=500)
    except Exception as ex:
        # A grid Power Grid Model cannot solve still gets a JSON: the failure is the result, never a crash.
        out["failed"] = dict(stage="build", error=type(ex).__name__, message=str(ex)[:400])
        os.makedirs("results", exist_ok=True)
        json.dump(out, open(f"results/validate_pypower_large_{CASE}.json", "w"), indent=1)
        print("FAILED to build", CASE, type(ex).__name__, str(ex)[:200], flush=True)
        return
    P1 = p1(eng.branches)
    idx = np.sort(np.random.default_rng(0).choice(len(P1), size=min(NS, len(P1)), replace=False))
    conts = [P1[i] for i in idx]
    eng = Engine(apply_season(case, SEASON))
    c = eng.case
    ref_case = apply_season(pub, SEASON)              # same loads, published shifts: what PYPOWER solves
    ref = int(np.nonzero(c["bus"][:, 1] == 3)[0][0])
    on = np.nonzero(c["branch"][:, 10] > 0)[0]        # engine branch k <-> case branch row on[k]

    out.update(n_sample=len(conts), p1_count=len(P1), ratings=eng.ratings, q_limits=eng.q_limits)
    t = time.perf_counter()
    o, failed = eng.run(update=eng._update(conts), n=len(conts), tol=1e-10)
    out["pgm_seconds"] = round(time.perf_counter() - t, 2)
    out["pgm_ms_per_case"] = round(1000 * out["pgm_seconds"] / max(len(conts), 1), 2)
    U, A = o["node"]["u_pu"], np.rad2deg(o["node"]["u_angle"]) + a0[None, :]
    dv, da, both, pgm_only, pyp_only, neither = [], [], 0, 0, 0, 0
    t = time.perf_counter()
    for s, cont in enumerate(conts):
        ppc = dict(version="2", baseMVA=ref_case["baseMVA"], bus=ref_case["bus"].copy(),
                   gen=ref_case["gen"].copy(), branch=ref_case["branch"].copy())
        ppc["bus"][:, 0] += 1; ppc["gen"][:, 0] += 1; ppc["branch"][:, 0] += 1; ppc["branch"][:, 1] += 1
        for bi in cont:
            ppc["branch"][on[bi], 10] = 0
        try:
            r, ok = runpf(ppc, OPT)
        except Exception:
            ok = 0
        u = U[s]
        ok_pgm = bool(np.isfinite(u).all() and (u > 0.3).all() and not failed[s])
        if ok and ok_pgm:
            both += 1
            dv.append(float(np.abs(r["bus"][:, 7] - u).max()))
            da.append(float(np.abs(r["bus"][:, 8] - r["bus"][ref, 8] - (A[s] - A[s][ref])).max()))
        elif ok_pgm:
            pgm_only += 1
        elif ok:
            pyp_only += 1
        else:
            neither += 1
        if (s + 1) % 25 == 0:
            print("compared", s + 1, "of", len(conts), "both", both, flush=True)
    out["pypower_seconds"] = round(time.perf_counter() - t, 1)
    out["compared"] = both
    out["converged_pgm_only"] = pgm_only
    out["converged_pypower_only"] = pyp_only
    out["converged_neither"] = neither
    out["max_dv"] = q(dv)
    out["max_dangle_deg"] = q(da)
    out["seconds"] = round(time.time() - t0, 1)
    os.makedirs("results", exist_ok=True)
    json.dump(out, open(f"results/validate_pypower_large_{CASE}.json", "w"), indent=1)
    print(json.dumps({k: out[k] for k in ("compared", "converged_pgm_only", "converged_pypower_only",
                                          "converged_neither", "max_dv", "max_dangle_deg", "seconds")}, indent=1))


if __name__ == "__main__":
    main()
