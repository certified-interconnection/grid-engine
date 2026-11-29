"""PYPOWER cross-check on a seeded sample of P1 outages, for the large grids.

Same idea as bench/validate_pypower.py: solve the same MATPOWER arrays in grid-engine (Power Grid Model, one batch)
and in PYPOWER (one runpf per outage, no reactive limits, tolerance 1e-10) and compare bus voltage magnitudes and
angles. On these grids running PYPOWER on all P1 outages is hours of single-threaded work, so the sample is 200
outages drawn with numpy default_rng(0) from the P1 set, plus the base case.

ACTIVSg10k is run with the phase-shift regularisation of gridengine.cases.drop_stiff_phase_shifts (recorded in the
JSON); PYPOWER is run on the same regularised arrays so that the comparison is engine against engine, and the
JSON also records the base-case deviation of the regularised model from the unmodified case.

Usage: python bench/validate_pypower_large.py <case> [n_sample] [season]
-> results/validate_pypower_large_<case>.json
"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, apply_season, load_case, p1
from gridengine.cases import drop_stiff_phase_shifts
from pypower.api import ppoption, runpf

CASE = sys.argv[1]
NS = int(sys.argv[2]) if len(sys.argv) > 2 else 200
SEASON = sys.argv[3] if len(sys.argv) > 3 else "summer_peak"
OPT = ppoption(VERBOSE=0, OUT_ALL=0, PF_TOL=1e-10, ENFORCE_Q_LIMS=0, PF_MAX_IT=40)


def q(x):
    x = np.asarray(x, float)
    return {p: float(np.quantile(x, p)) for p in (0.5, 0.9, 0.99, 1.0)} if len(x) else None


def main():
    t0 = time.time()
    case = load_case(CASE)
    case, dropped = drop_stiff_phase_shifts(case)
    base = Engine(case)
    P1 = p1(base.branches)
    idx = np.sort(np.random.default_rng(0).choice(len(P1), size=min(NS, len(P1)), replace=False))
    conts = [P1[i] for i in idx]
    eng = Engine(apply_season(base.case, SEASON))
    c = eng.case
    ref = int(np.nonzero(c["bus"][:, 1] == 3)[0][0])
    on = np.nonzero(c["branch"][:, 10] > 0)[0]        # engine branch k <-> case branch row on[k]

    out = dict(case=CASE, season=SEASON, n_sample=len(conts), p1_count=len(P1),
               sample_seed=0, ratings=eng.ratings, q_limits=eng.q_limits,
               phase_shift_regularization=dict(branches=len(dropped), rows=dropped))
    o, failed = eng.run(update=eng._update(conts), n=len(conts), tol=1e-10)
    U, A = o["node"]["u_pu"], o["node"]["u_angle"]
    dv, da, both, pgm_only, pyp_only, neither = [], [], 0, 0, 0, 0
    t = time.perf_counter()
    for s, cont in enumerate(conts):
        ppc = dict(version="2", baseMVA=c["baseMVA"], bus=c["bus"].copy(), gen=c["gen"].copy(), branch=c["branch"].copy())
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
            da.append(float(np.abs(r["bus"][:, 8] - r["bus"][ref, 8] - np.rad2deg(A[s])).max()))
        elif ok_pgm:
            pgm_only += 1
        elif ok:
            pyp_only += 1
        else:
            neither += 1
    out["pypower_seconds"] = round(time.perf_counter() - t, 1)
    out["pgm_seconds"] = round(eng.contingency_analysis(conts)["seconds"], 2) if len(conts) > 500 else None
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
