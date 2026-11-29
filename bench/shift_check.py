"""Measure what the phase-shift regularisation costs on ACTIVSg10k, against PYPOWER's solution of the case as published.

Power Grid Model 1.13 cannot solve ACTIVSg10k with its five phase-shifting branches in service (base case raises
SparseMatrixError, each of four of the five branches on its own does too). They have 7.7 to 26 degree shifts across
0.001 to 0.024 pu reactance, so the angle across those branches has to be right in the first Newton step.
gridengine.cases.drop_stiff_phase_shifts removes the shifts; this script solves the unmodified case in PYPOWER (which
converges) and the regularised case in Power Grid Model, and records how far the voltages and flows move.

Usage: python bench/shift_check.py -> results/shift_check_case_ACTIVSg10k.json
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, load_case
from gridengine.cases import drop_stiff_phase_shifts
from pypower.api import ppoption, runpf

CASE = "case_ACTIVSg10k"
OPT = ppoption(VERBOSE=0, OUT_ALL=0, PF_TOL=1e-10, ENFORCE_Q_LIMS=0, PF_MAX_IT=40)

case = load_case(CASE)
case_mod, rows = drop_stiff_phase_shifts(case)
ppc = dict(version="2", baseMVA=case["baseMVA"], bus=case["bus"].copy(), gen=case["gen"].copy(),
           branch=case["branch"].copy())
for k in ("bus", "gen", "branch"):
    ppc[k][:, 0] += 1
ppc["branch"][:, 1] += 1
ref, ok = runpf(ppc, OPT)
eng = Engine(case_mod)
out, failed = eng.run(tol=1e-10)
u = out["node"]["u_pu"][0]
a = np.rad2deg(out["node"]["u_angle"][0])
dv = np.abs(u - ref["bus"][:, 7])
da = np.abs(a - (ref["bus"][:, 8] - ref["bus"][0, 8]))
pf = out["generic_branch"]["p_from"][0] / 1e6
res = dict(
    case=CASE,
    shifted_rows=rows,
    shifts_deg=[float(case["branch"][r, 9]) for r in rows],
    reactance_pu=[float(case["branch"][r, 3]) for r in rows],
    pypower_converged=bool(ok),
    pypower_vm_range=[float(ref["bus"][:, 7].min()), float(ref["bus"][:, 7].max())],
    pypower_published_vm_range=[float(case["bus"][:, 7].min()), float(case["bus"][:, 7].max())],
    pgm_converged=bool(not failed[0]),
    pgm_vm_range=[float(u.min()), float(u.max())],
    max_dvm_pu=float(dv.max()),
    buses_above_0p01_pu=int((dv > 0.01).sum()),
    buses=int(len(dv)),
    max_dangle_deg=float(da.max()),
    flows_on_shifted_rows_pypower_mw=[float(x) for x in ref["branch"][rows, 13]],
    flows_on_shifted_rows_pgm_mw=[float(x) for x in pf[rows]],
    note=("PYPOWER solves the published branch matrix, including the five shifts. Power Grid Model solves the same "
          "arrays with the five shifts set to 0. Flows on those five rows are compared at column 14 of the PYPOWER "
          "branch result matrix (results.branch keeps the input columns first)."),
)
os.makedirs("results", exist_ok=True)
json.dump(res, open(f"results/shift_check_{CASE}.json", "w"), indent=1)
print(json.dumps({k: v for k, v in res.items() if k not in ("note",)}, indent=1))
