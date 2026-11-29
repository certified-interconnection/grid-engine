"""Engine scaling on one grid: P1 contingency count, secure share per season, and seconds per outage case.

For each season (summer peak, winter peak, light load) the P1 set (every single branch outage that does not island
the grid) is solved in one Power Grid Model batch and summarised by the engine's own security rule (no branch above
its rating, all voltages inside 0.90 to 1.10 pu). Time per outage is the wall time of the batch divided by the
number of cases, including building the update arrays and summarising the outputs, so it is what a user of the
engine actually pays.

ACTIVSg10k has five phase-shifting branches that Power Grid Model cannot solve (see gridengine.cases.
drop_stiff_phase_shifts); they are removed and the rows are recorded in the JSON. ACTIVSg25k has none.

Usage: python bench/engine_scaling.py <case> [n_sample] [n_rating] [chunk]
  n_sample  0 = every P1 outage, otherwise a seeded random sample of that size (numpy default_rng(0))
  n_rating  how many P1 outages the synthetic-rating rule may see (0 = all); large grids use a sample
  chunk     batch chunk size (default 25: the update array is chunk x n_branch, so big chunks waste memory)
-> results/scaling_<case>.json, rewritten after every season so a killed run keeps its finished seasons
"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, SEASONS, apply_season, load_case, p1
from gridengine.cases import drop_stiff_phase_shifts

CASE = sys.argv[1]
NS = int(sys.argv[2]) if len(sys.argv) > 2 else 0
NR = int(sys.argv[3]) if len(sys.argv) > 3 else 0
CHUNK = int(sys.argv[4]) if len(sys.argv) > 4 else 25
OUT = f"results/scaling_{CASE}.json"


def sample(conts, n, seed=0):
    if n <= 0 or n >= len(conts):
        return list(conts), False
    idx = np.sort(np.random.default_rng(seed).choice(len(conts), size=n, replace=False))
    return [conts[i] for i in idx], True


def main():
    t0 = time.time()
    case = load_case(CASE)
    case, dropped = drop_stiff_phase_shifts(case)
    out = dict(
        case=CASE,
        n_bus=int(case["bus"].shape[0]),
        n_branch=int(case["branch"].shape[0]),
        total_load_mw=round(float(case["bus"][:, 2].sum()), 1),
        unrated_branches=int((case["branch"][case["branch"][:, 10] > 0, 5] <= 0).sum()),
        phase_shift_regularization=dict(
            branches=len(dropped), rows=dropped,
            rule="BR_SHIFT set to 0 on in-service branches with a nonzero shift and |BR_X| < 0.03 pu "
                 "(Power Grid Model 1.13 cannot solve ACTIVSg10k with them in service)"),
        n_sample=NS, n_rating=NR, chunk=CHUNK, seasons={},
        security_rule="no branch above its rating and every voltage inside the engine band (0.90, 1.10) pu",
    )
    t = time.perf_counter()
    base = Engine(case, rating_sample=(NR or None))
    out["build_seconds"] = time.perf_counter() - t
    out["ratings"] = base.ratings
    out["q_limits"] = base.q_limits
    conts_p1 = p1(base.branches)
    out["p1_count"] = len(conts_p1)
    out["n_engine_branches"] = len(base.branches)
    conts, sampled = sample(conts_p1, NS)
    out["p1_run"] = len(conts)
    out["p1_sampled"] = sampled
    os.makedirs("results", exist_ok=True)

    for season in SEASONS:
        eng = Engine(apply_season(base.case, season))     # ratings are already written back into base.case
        b = eng.base_case()
        r = eng.contingency_analysis(conts, chunk=CHUNK)
        ok = r["converged"]
        out["seasons"][season] = dict(
            n=r["n"], secure=int(r["secure"].sum()), converged=int(ok.sum()),
            secure_share=round(float(r["secure"].mean()), 4) if r["n"] else None,
            seconds=round(r["seconds"], 2), ms_per_case=round(1000.0 * r["seconds"] / max(r["n"], 1), 2),
            overloaded_cases=int((r["max_loading"][ok] > 1.0 + 1e-9).sum()),
            low_voltage_cases=int((r["vmin"][ok] < eng.v_band[0]).sum()),
            high_voltage_cases=int((r["vmax"][ok] > eng.v_band[1]).sum()),
            base_case=dict(converged=bool(b["converged"][0]), vmin=float(b["vmin"][0]), vmax=float(b["vmax"][0]),
                           max_loading=float(b["max_loading"][0])),
        )
        json.dump(out, open(OUT, "w"), indent=1)
        s = out["seasons"][season]
        print(season, s["n"], "cases", s["secure"], "secure", s["ms_per_case"], "ms/case", flush=True)
    out["wall_seconds"] = round(time.time() - t0, 1)
    json.dump(out, open(OUT, "w"), indent=1)
    print("wrote", OUT, "in", out["wall_seconds"], "s", flush=True)


if __name__ == "__main__":
    main()
