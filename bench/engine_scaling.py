"""Engine scaling on one grid: P1 contingency count, secure share per season, and seconds per outage case.

For each season (summer peak, winter peak, light load) the P1 set (every single branch outage that does not island
the grid) is solved in one Power Grid Model batch and summarised two ways, because the published synthetic cases
already have branches above their rating before any outage and an absolute count would read zero for that reason
alone:

  secure              no branch above its rating and every voltage inside 0.90 to 1.10 pu (the engine's own rule)
  secure_incremental  the same, or the case was already insecure at the base case and this outage makes nothing
                      worse (the rule gridengine.capacity uses when it charges a project only for violations it
                      causes), tolerance 0.005 on loading and on voltage

Time per outage is the wall time of the batch divided by the number of cases, including building the update arrays
and summarising the outputs, so it is what a user of the engine pays.

Phase shifts are handled by gridengine.cases.reparameterize_shifts, which is exact (it only moves the angle
reference of each branch, so the AC model and every flow are unchanged); results/large_probe.json records why
Power Grid Model needs it on ACTIVSg10k and what the alternatives cost.

A grid whose published case cannot be solved at all still gets a JSON: the file records the exception and the P1
count, so a failure is a result, never a crash.

Usage: python bench/engine_scaling.py <case> [n_sample] [n_rating] [chunk]
  n_sample  0 = every P1 outage, otherwise a seeded random sample of that size (numpy default_rng(0))
  n_rating  how many P1 outages the synthetic-rating rule may see (0 = all); large grids use a sample
  chunk     batch chunk size (default 100: the update array is chunk x n_branch, so big chunks waste memory)
-> results/scaling_<case>.json, rewritten after every season so a killed run keeps its finished seasons
"""
import json
import os
import sys
import time
import traceback

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, SEASONS, apply_season, load_case, p1
from gridengine.cases import reparameterize_shifts
from gridengine.contingencies import branch_table
from gridengine.engine import _convert
from power_grid_model import __version__ as pgm_version

CASE = sys.argv[1]
NS = int(sys.argv[2]) if len(sys.argv) > 2 else 0
NR = int(sys.argv[3]) if len(sys.argv) > 3 else 0
CHUNK = int(sys.argv[4]) if len(sys.argv) > 4 else 100
OUT = f"results/scaling_{CASE}.json"
TOL = 0.005


def sample(conts, n, seed=0):
    if n <= 0 or n >= len(conts):
        return list(conts), False
    idx = np.sort(np.random.default_rng(seed).choice(len(conts), size=n, replace=False))
    return [conts[i] for i in idx], True


def incremental(r, b, v_band):
    """Secure, or already insecure at the base case and not made worse by this outage (tolerance TOL)."""
    lo, hi = v_band
    worse = ((r["max_loading"] > np.maximum(1.0, b["max_loading"][0]) + TOL)
             | (r["vmin"] < np.minimum(lo, b["vmin"][0]) - TOL)
             | (r["vmax"] > np.maximum(hi, b["vmax"][0]) + TOL))
    return r["secure"] | (~bool(b["secure"][0]) & r["converged"] & ~worse)


def main():
    t0 = time.time()
    out = dict(case=CASE, n_sample=NS, n_rating=NR, chunk=CHUNK, power_grid_model=pgm_version, seasons={},
               security_rule="no branch above its rating and every voltage inside the engine band (0.90, 1.10) pu",
               incremental_rule="secure, or the base case was already insecure and this outage makes nothing worse "
                                "(tolerance 0.005 on loading and on voltage)")
    case = load_case(CASE)
    out["n_bus"] = int(case["bus"].shape[0])
    out["n_branch"] = int(case["branch"].shape[0])
    out["total_load_mw"] = round(float(case["bus"][:, 2].sum()), 1)
    out["n_shifted_branches"] = int((case["branch"][:, 9] != 0).sum())
    case, a0 = reparameterize_shifts(case)
    out["angle_reparameterization"] = dict(
        rule="shift_new = BR_SHIFT - (a0_f - a0_t) with a0 the DC angle field of the case; exact, the AC model and "
             "every branch flow are unchanged, and a power flow of the returned case has solution angles a_new "
             "where the original case has a_new + a0",
        a0_range_deg=[round(float(a0.min()), 2), round(float(a0.max()), 2)])
    # Count the P1 set without solving anything, so a grid whose published case cannot be solved still reports it.
    pre = branch_table(_convert(case))
    out["p1_count"] = len(p1(pre))
    out["n_engine_branches"] = len(pre)
    try:
        t = time.perf_counter()
        base = Engine(case, rating_sample=(NR or None))
        out["build_seconds"] = round(time.perf_counter() - t, 1)
        out["ratings"] = base.ratings
        out["q_limits"] = base.q_limits
        out["unrated_branches"] = int((case["branch"][case["branch"][:, 10] > 0, 5] <= 0).sum())
        conts_p1 = p1(base.branches)
        out["p1_count"] = len(conts_p1)
        out["n_engine_branches"] = len(base.branches)
        conts, sampled = sample(conts_p1, NS)
        out["p1_run"] = len(conts)
        out["p1_sampled"] = sampled
        out["p1_sample_seed"] = 0
    except Exception as ex:
        out["failed"] = dict(stage="build", error=type(ex).__name__, message=str(ex)[:400],
                             traceback=traceback.format_exc()[-1500:])
        os.makedirs("results", exist_ok=True)
        json.dump(out, open(OUT, "w"), indent=1)
        print("FAILED to build", CASE, type(ex).__name__, str(ex)[:200], flush=True)
        print("wrote", OUT, flush=True)
        return
    os.makedirs("results", exist_ok=True)
    json.dump(out, open(OUT, "w"), indent=1)

    for season in SEASONS:
        t = time.perf_counter()
        eng = Engine(apply_season(base.case, season))     # ratings are already written back into base.case
        b = eng.base_case()
        try:
            r = eng.contingency_analysis(conts, chunk=CHUNK)
        except Exception as ex:
            out["seasons"][season] = dict(failed=dict(error=type(ex).__name__, message=str(ex)[:400]))
            json.dump(out, open(OUT, "w"), indent=1)
            print(season, "FAILED", type(ex).__name__, flush=True)
            continue
        ok = r["converged"]
        inc = incremental(r, b, eng.v_band)
        out["seasons"][season] = dict(
            n=r["n"], secure=int(r["secure"].sum()), secure_incremental=int(inc.sum()), converged=int(ok.sum()),
            secure_share=round(float(r["secure"].mean()), 4) if r["n"] else None,
            secure_incremental_share=round(float(inc.mean()), 4) if r["n"] else None,
            seconds=round(r["seconds"], 2), ms_per_case=round(1000.0 * r["seconds"] / max(r["n"], 1), 2),
            overloaded_cases=int((r["max_loading"][ok] > 1.0 + 1e-9).sum()),
            low_voltage_cases=int((r["vmin"][ok] < eng.v_band[0]).sum()),
            high_voltage_cases=int((r["vmax"][ok] > eng.v_band[1]).sum()),
            base_case=dict(converged=bool(b["converged"][0]), secure=bool(b["secure"][0]),
                           vmin=round(float(b["vmin"][0]), 4), vmax=round(float(b["vmax"][0]), 4),
                           max_loading=round(float(b["max_loading"][0]), 4)),
            season_seconds=round(time.perf_counter() - t, 1),
        )
        json.dump(out, open(OUT, "w"), indent=1)
        s = out["seasons"][season]
        print(season, s["n"], "cases", s["secure"], "secure", s["secure_incremental"], "incremental",
              s["ms_per_case"], "ms/case", flush=True)
    out["wall_seconds"] = round(time.time() - t0, 1)
    json.dump(out, open(OUT, "w"), indent=1)
    print("wrote", OUT, "in", out["wall_seconds"], "s", flush=True)


if __name__ == "__main__":
    main()
