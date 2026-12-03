"""Measure what the heavy runs cost before committing a kernel to them: build time, milliseconds per outage case,
one DC screen solve, one PYPOWER solve. Writes results/timing_probe.json.

Usage: python bench/timing_probe.py [case ...]  (default: the two large grids)
"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, apply_season, dc, load_case, p1
from gridengine.cases import reparameterize_shifts
from power_grid_model import __version__ as pgm_version
from pypower.api import ppoption, runpf

CASES = [a for a in sys.argv[1:] if not a.startswith("-")] or ["case_ACTIVSg10k", "case_ACTIVSg25k"]
OPT = ppoption(VERBOSE=0, OUT_ALL=0, PF_TOL=1e-10, ENFORCE_Q_LIMS=0, PF_MAX_IT=60)
out = dict(power_grid_model=pgm_version, cpu=os.cpu_count(), cases={})
os.makedirs("results", exist_ok=True)

for name in CASES:
    rec = {}
    t = time.time()
    case, a0 = reparameterize_shifts(load_case(name))
    rec["load_seconds"] = round(time.time() - t, 1)
    t = time.time()
    try:
        eng = Engine(case, rating_sample=200)
    except Exception as ex:
        rec["build_failed"] = f"{type(ex).__name__}: {str(ex)[:200]}"
        out["cases"][name] = rec
        print(name, rec, flush=True)
        continue
    rec["build_seconds_rating_sample_200"] = round(time.time() - t, 1)
    rec["ratings"] = eng.ratings
    rec["n_bus"] = int(case["bus"].shape[0])
    P1 = p1(eng.branches)
    rec["p1_count"] = len(P1)
    e = Engine(apply_season(eng.case, "summer_peak"))
    t = time.time()
    b = e.base_case()
    rec["base_case_seconds"] = round(time.time() - t, 2)
    rec["base_case"] = dict(converged=bool(b["converged"][0]), vmin=round(float(b["vmin"][0]), 4),
                            vmax=round(float(b["vmax"][0]), 4), max_loading=round(float(b["max_loading"][0]), 4))
    for n, chunk in ((20, 20), (60, 60)):
        t = time.perf_counter()
        r = e.contingency_analysis(P1[:n], chunk=chunk)
        rec[f"ac_{n}_cases_chunk_{chunk}"] = dict(seconds=round(r["seconds"], 2),
                                                  ms_per_case=round(1000 * r["seconds"] / r["n"], 2),
                                                  converged=int(r["converged"].sum()))
    d = dc._parts(e.case)
    t = time.perf_counter()
    for c in P1[:100]:
        dc._solve(d["p"], d, c)
    rec["dc_ms_per_outage"] = round(1000 * (time.perf_counter() - t) / 100, 2)
    ppc = dict(version="2", baseMVA=e.case["baseMVA"], bus=e.case["bus"].copy(), gen=e.case["gen"].copy(),
               branch=e.case["branch"].copy())
    ppc["bus"][:, 0] += 1; ppc["gen"][:, 0] += 1; ppc["branch"][:, 0] += 1; ppc["branch"][:, 1] += 1
    t = time.time()
    r0, ok = runpf(ppc, OPT)
    rec["pypower_base_seconds"] = round(time.time() - t, 1)
    rec["pypower_converged"] = bool(ok)
    out["cases"][name] = rec
    print(name, json.dumps(rec), flush=True)
    json.dump(out, open("results/timing_probe.json", "w"), indent=1)

json.dump(out, open("results/timing_probe.json", "w"), indent=1)
print("wrote results/timing_probe.json")
