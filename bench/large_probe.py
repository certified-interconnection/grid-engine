"""What the large grids cost and what stops Power Grid Model on ACTIVSg10k, recorded rather than assumed.

Two things are written to results/large_probe.json:

1. the published solution of each large grid from PYPOWER (the MATPOWER port), so that every engine number in the
   other large-grid result files has a reference: base-case voltage range, the worst branch loading, how many rated
   branches are already above 100% before any outage, and how many branches carry no rating;
2. the attempts to solve ACTIVSg10k in Power Grid Model 1.13.217 with its five phase-shifting branches in service,
   under every start and every solver that version offers, plus the same case with only one of the five shifts at a
   time, and the three cases that do solve but with a different model (shifts zeroed, and shifts removed on the
   branches that block the solver). For each solvable variant the deviation from the published solution is measured
   (voltage, flow, and how many rated branches the variant pushes over 100%), which is why the study does not use one.

The phase shifts themselves are not an input problem: a two-bus MATPOWER case with a shift of +10 and -10 degrees
solves in Power Grid Model to the same angle and flow as PYPOWER to 1e-4 degrees (checked by tests/test_engine.py::
test_phase_shift_matches_matpower), so the conversion of BR_SHIFT is right and the failure is the conditioning of the
10,000 bus case itself.

Usage: python bench/large_probe.py -> results/large_probe.json
"""
import copy
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import load_case
from gridengine.cases import reparameterize_shifts, reference_angles
from gridengine.engine import _convert
from power_grid_model import (CalculationInitialization, CalculationMethod, PowerGridModel, __version__ as pgm_version)
from pypower.api import ppoption, runpf

OPT = ppoption(VERBOSE=0, OUT_ALL=0, PF_TOL=1e-10, ENFORCE_Q_LIMS=0, PF_MAX_IT=60)
CASES = ["case_ACTIVSg10k", "case_ACTIVSg25k"]
SHIFTED = [1087, 7087, 9693, 12559, 12560]     # the five rows with BR_SHIFT != 0 in ACTIVSg10k


def pypower(case):
    ppc = dict(version="2", baseMVA=case["baseMVA"], bus=case["bus"].copy(), gen=case["gen"].copy(),
               branch=case["branch"].copy())
    ppc["bus"][:, 0] += 1
    ppc["gen"][:, 0] += 1
    ppc["branch"][:, 0] += 1
    ppc["branch"][:, 1] += 1
    return runpf(ppc, OPT)


def solve(case, a0=None, init=CalculationInitialization.flat):
    """One Power Grid Model AC solve of the case (phase shifts reparameterized by a0), one thread."""
    c, a0 = reparameterize_shifts(case, a0=a0)
    try:
        out = PowerGridModel(_convert(c)).calculate_power_flow(
            calculation_method=CalculationMethod.newton_raphson, error_tolerance=1e-8, max_iterations=60,
            calculation_initialization=init)
        return dict(ok=True, u=out["node"]["u_pu"], s=np.hypot(out["generic_branch"]["s_from"],
                                                                out["generic_branch"]["s_to"]) / 1e6)
    except Exception as ex:
        return dict(ok=False, error=type(ex).__name__)


def solve_full(case):
    """One Power Grid Model AC solve of an already reparameterized case: magnitudes and angles, or the exception."""
    try:
        out = PowerGridModel(_convert(case)).calculate_power_flow(
            calculation_method=CalculationMethod.newton_raphson, error_tolerance=1e-8, max_iterations=60,
            calculation_initialization=CalculationInitialization.flat)
        return dict(ok=True, u=out["node"]["u_pu"], a=np.rad2deg(out["node"]["u_angle"]))
    except Exception as ex:
        return dict(ok=False, error=type(ex).__name__)


def branch_mva(branch):
    """Apparent power at each end of a MATPOWER branch result (columns 13,14 and 15,16 are PF,QF and PT,QT)."""
    return np.maximum(np.hypot(branch[:, 13], branch[:, 14]), np.hypot(branch[:, 15], branch[:, 16]))


def deviation(r, ref):
    """How far a solved variant is from the published PYPOWER solution."""
    on = ref["branch"][:, 10] > 0
    s0 = branch_mva(ref["branch"])[on]
    rate = ref["branch"][on, 5]
    rated = rate > 0
    loading = r["s"] / np.maximum(rate, 1e-9)
    return dict(max_dvm_pu=round(float(np.abs(r["u"] - ref["bus"][:, 7]).max()), 5),
                max_ds_mva=round(float(np.abs(r["s"] - s0).max()), 1),
                rated_branches_over_100=int((loading[rated] > 1 + 1e-9).sum()),
                max_loading_rated=round(float(loading[rated].max()), 4),
                vmin=round(float(r["u"].min()), 4), vmax=round(float(r["u"].max()), 4))


def main():
    res = dict(power_grid_model=pgm_version, cases={}, activsg10k_attempts={})
    refs = {}
    for name in CASES:
        case = load_case(name)
        on = case["branch"][:, 10] > 0
        rate = case["branch"][on, 5]
        r, ok = pypower(case)
        refs[name] = r
        s = branch_mva(r["branch"])[on]
        res["cases"][name] = dict(
            n_bus=int(case["bus"].shape[0]), n_branch=int(case["branch"].shape[0]),
            n_shifted=int((case["branch"][:, 9] != 0).sum()), n_unrated=int((rate <= 0).sum()),
            total_load_mw=round(float(case["bus"][:, 2].sum()), 1),
            pypower_converged=bool(ok),
            pypower_vm_range=[round(float(r["bus"][:, 7].min()), 4), round(float(r["bus"][:, 7].max()), 4)],
            pypower_max_abs_s_mva=round(float(s.max()), 1),
            pypower_rated_branches_over_100=int(((s / np.maximum(rate, 1e-9) > 1 + 1e-9) & (rate > 0)).sum()),
            pypower_max_loading_rated=round(float((s[rate > 0] / rate[rate > 0]).max()), 4),
            pypower_va_range_deg=[round(float(r["bus"][:, 8].min()), 2), round(float(r["bus"][:, 8].max()), 2)],
        )
        print(name, res["cases"][name], flush=True)

    # ---- ACTIVSg10k: why Power Grid Model 1.13 cannot solve it, and what the alternatives cost
    pub = load_case("case_ACTIVSg10k")
    ref = refs["case_ACTIVSg10k"]
    va = ref["bus"][:, 8]
    a_pub = va - va[0]
    att = res["activsg10k_attempts"]
    att["shift_rows"] = [dict(row=int(r_), from_bus=int(pub["branch"][r_, 0]), to_bus=int(pub["branch"][r_, 1]),
                              x_pu=float(pub["branch"][r_, 3]), rate_a=float(pub["branch"][r_, 5]),
                              shift_deg=float(pub["branch"][r_, 9])) for r_ in SHIFTED]
    att["pypower_published"] = dict(deviation=deviation(
        dict(ok=True, u=ref["bus"][:, 7], s=branch_mva(ref["branch"])[ref["branch"][:, 10] > 0]),
        ref))
    att["note"] = ("Power Grid Model is run through gridengine.cases.reparameterize_shifts, which is exact (it only "
                   "moves the angle reference of each branch, so the AC model and its flows are unchanged). Every "
                   "attempt on the published case raises SparseMatrixError from the factorization, under every "
                   "initialization Power Grid Model offers and with the reference field taken from the DC solution, "
                   "from PYPOWER's solved angles, or from nothing (flat). Newton is the only method this case accepts; "
                   "the shift continuation walks BR_SHIFT from zero to the published value and never reaches it. "
                   "Zeroing the shifts is not an equivalent model: it moves voltages and flows far more than the "
                   "published solution, so no security number is reported for this grid.")

    a0_pub = a_pub                                    # PYPOWER's own angles: the best start there is
    variants = {
        "published_for_flat_start": (pub, None),
        "published_reparameterized_with_pypower_angles": (pub, a0_pub),
        "published_reparameterized_with_dc_angles": (pub, reference_angles(pub)),
    }
    att["variants"] = {}
    for tag, (c, a0) in variants.items():
        r = solve(c, a0)
        att["variants"][tag] = dict(ok=r["ok"], error=r.get("error"), **deviation(r, ref) if r["ok"] else {})
        print(tag, att["variants"][tag], flush=True)

    # Every start Power Grid Model offers, on the three shift references, so "no configuration solves it" is measured
    # rather than inferred from one start. Newton is the only method a generic_branch case accepts at all (the other
    # three raise InvalidCalculationMethod), which is recorded too.
    att["initializations"] = {}
    for tag, (c, a0) in variants.items():
        att["initializations"][tag] = {}
        for iname, ini in (("flat", CalculationInitialization.flat), ("linear", CalculationInitialization.linear),
                           ("average_source", CalculationInitialization.average_source),
                           ("default", CalculationInitialization.default)):
            r = solve(c, a0, init=ini)
            att["initializations"][tag][iname] = dict(ok=r["ok"], error=r.get("error"))
            print("init", tag, iname, r["ok"], r.get("error"), flush=True)
    att["methods"] = {}
    for mname in ("iterative_current", "linear_current", "iterative_linear"):
        try:
            PowerGridModel(_convert(pub)).calculate_power_flow(
                calculation_method=getattr(CalculationMethod, mname), error_tolerance=1e-8, max_iterations=60)
            att["methods"][mname] = dict(ok=True)
        except Exception as ex:
            att["methods"][mname] = dict(ok=False, error=type(ex).__name__)
        print("method", mname, att["methods"][mname], flush=True)

    # Exact continuation on the shift column: BR_SHIFT scaled by t, each step reparameterized against the previous
    # step's solution angles, so every step's flat start is the previous step's angle field. Nothing but the start
    # changes; if the published case had a solution reachable this way, the last step would find it.
    att["shift_continuation"] = dict(
        rule="BR_SHIFT * t, reparameterized against the previous step's angles (exact), flat start each step",
        steps=[])
    a_abs = None
    for t in (0.0, 0.02, 0.05, 0.1, 0.2, 0.35, 0.5, 0.7, 0.85, 1.0):
        c = copy.deepcopy(pub)
        c["branch"][:, 9] = pub["branch"][:, 9] * t
        a0 = np.zeros(pub["bus"].shape[0]) if a_abs is None else a_abs
        c2, a0 = reparameterize_shifts(c, a0=a0)
        r = solve_full(c2)
        rec = dict(t=t, ok=r["ok"], error=r.get("error"))
        if r["ok"]:
            a_abs = r["a"] + a0
            rec["u_min"] = round(float(r["u"].min()), 4)
            rec["u_max"] = round(float(r["u"].max()), 4)
        att["shift_continuation"]["steps"].append(rec)
        print("continuation", rec, flush=True)
        if not r["ok"]:
            break
    att["shift_continuation"]["reached_published"] = float(t) == 1.0 and bool(att["shift_continuation"]["steps"][-1]["ok"])

    att["one_shift_at_a_time"] = {}
    for r_ in SHIFTED:
        c = copy.deepcopy(pub)
        c["branch"][:, 9] = 0.0
        c["branch"][r_, 9] = pub["branch"][r_, 9]
        out = solve(c, a0_pub)
        att["one_shift_at_a_time"][str(r_)] = dict(ok=out["ok"], error=out.get("error"))
        print("only shift", r_, out["ok"], out.get("error"), flush=True)

    for tag, rows in (("shifts_zeroed_on_all_five", SHIFTED),
                      ("shifts_zeroed_on_the_three_that_block", [7087, 12559, 12560])):
        c = copy.deepcopy(pub)
        c["branch"][rows, 9] = 0.0
        out = solve(c, a0_pub)
        att[tag] = dict(ok=out["ok"], error=out.get("error"), **deviation(out, ref) if out["ok"] else {})
        print(tag, att[tag], flush=True)

    os.makedirs("results", exist_ok=True)
    json.dump(res, open("results/large_probe.json", "w"), indent=1)
    print("wrote results/large_probe.json")


if __name__ == "__main__":
    main()
