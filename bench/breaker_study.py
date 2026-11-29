"""Breaker-failure and bus-fault sets (bus-branch approximations, see gridengine/contingencies.py) next to P1 and P7:
AC security counts per season and the cases a DC (linear) security check calls secure while full AC does not.
Reactive limits off unless GE_QLIM=1. P4 is a seeded sample of 500 pairs (seed 0), the same sample in every season.
Usage: python bench/breaker_study.py <case> -> results/breaker_<case>.json"""
import json, os, sys, time
import numpy as np
import networkx as nx
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, load_case, apply_season, SEASONS, p1, p7, p2, p2_buses, p4_sample, dc
from gridengine.contingencies import p4_candidates

CASE = sys.argv[1]
N_P4 = 500
t0 = time.time()
base = Engine(load_case(CASE))
br = base.branches
ref = int(base.input["source"]["node"][0])
G = nx.Graph([(b["f"], b["t"]) for b in br])
sets = dict(P1=p1(br), P2=p2(br, ref), P4=p4_sample(br, n=N_P4, seed=0), P7=p7(br))
out = dict(case=CASE, ratings=base.ratings, q_limits=base.q_limits, p4_sample_n=N_P4, p4_seed=0,
           set_sizes={k: len(v) for k, v in sets.items()},
           p2_skipped=dict(buses=G.number_of_nodes(), articulation_points=len(set(nx.articulation_points(G))),
                           slack=1, kept=len(sets["P2"])),
           p4_candidates=len(p4_candidates(br)), seasons={})
p2b = p2_buses(br, ref)
for season in SEASONS:
    eng = Engine(apply_season(base.case, season))
    S = out["seasons"][season] = {}
    for name, cs in sets.items():
        if not cs:
            continue
        ac = eng.contingency_analysis(cs)
        d = dc.security(eng.case, cs)
        conv = ac["converged"]; th = conv & (ac["max_loading"] <= 1 + 1e-9); sec = ac["secure"]; dcs = d["secure"]
        rec = dict(n=len(cs), ac_converged=int(conv.sum()), ac_secure=int(sec.sum()), ac_insecure=int((~sec).sum()),
                   ac_insecure_by_reason=dict(thermal=int((conv & ~th).sum()), voltage_only=int((th & ~sec).sum()),
                                              diverged=int((~conv).sum())),
                   dc_secure=int(dcs.sum()), dc_secure_ac_insecure=int((dcs & ~sec).sum()),
                   dc_secure_ac_insecure_by_reason=dict(thermal=int((dcs & conv & ~th).sum()),
                                                        voltage_only=int((dcs & th & ~sec).sum()),
                                                        diverged=int((dcs & ~conv).sum())),
                   dc_insecure_ac_secure=int((~dcs & sec).sum()),
                   seconds=float(ac["seconds"]))
        if name == "P2":
            lost = eng.case["bus"][p2b, 2]
            rec["load_lost_mw_median"] = float(np.median(lost))
        S[name] = rec
        print(season, name, rec["n"], rec["ac_secure"], rec["dc_secure_ac_insecure"], flush=True)
out["wall_seconds"] = time.time() - t0
os.makedirs("results", exist_ok=True)
json.dump(out, open(f"results/breaker_{CASE}.json", "w"), indent=1)
print("wrote", out["wall_seconds"])
