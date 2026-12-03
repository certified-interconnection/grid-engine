"""Step 2 baselines on the clusters of results/capacity_<case>.json (same requests, seasons and contingency sets):
  - DC (linear) capacity of each request vs the AC capacity already computed: over- and under-estimates
  - the linear cluster pick (best DC subset, what a DFAX-style screen admits) and whether it is AC-secure
  - DC capacity at every bus vs the AC capacity map
DC is solved through line outage distribution factors (gridengine.dc.Lodf, exact in DC for single outages), which
gives the same numbers as the full-solve dc.capacity / dc.best_subset and takes seconds on a 2,000-bus grid.

Usage: python bench/cluster_baselines.py case118 [nproc] -> results/baselines_<case>.json

Optional flags (off by default, so the earlier run is unchanged):
  --screen=1   screened mode for the AC check of the DC pick (same verdict, most-at-risk cases first)
  --season=S   one season only (repeatable)
  --out=PATH   output file
  --src=PATH   Step 2 file to read (default results/capacity_<case>.json)
"""
import json, os, sys, multiprocessing as mp
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, load_case, apply_season, SEASONS, p1, p7, dc
from gridengine.capacity import CapacityStudy, Screen, usable_contingencies

POS = [a for a in sys.argv[1:] if not a.startswith("--")]


def flag(name, default=None, cast=str):
    for a in sys.argv[1:]:
        if a.split("=", 1)[0] == "--" + name:
            return cast(a.split("=", 1)[1]) if "=" in a else cast(True)
    return default


CASE = POS[0] if POS else "case118"
NPROC = int(POS[1]) if len(POS) > 1 else (os.cpu_count() or 2)
SCREEN = bool(flag("screen", 0, int))
DROP_INSECURE = bool(flag("dropinsecure", 0, int))   # see capacity_study.py
SEASONS_RUN = flag("season", None, lambda v: v.split(","))
OUT = flag("out", f"results/baselines_{CASE}.json")
SRC = flag("src", f"results/capacity_{CASE}.json")
R = json.load(open(SRC))
_E = {}


def eng(season):
    if not _E:
        base = Engine(load_case(CASE))
        for s in SEASONS:
            _E[s] = Engine(apply_season(base.case, s))
    return _E[season]


def conts_for(E, name):
    return p1(E.branches) if name == "P1" else p1(E.branches) + p7(E.branches)


_U = {}


def usable(season, name):
    """The set a Step 2 run used: the same contingencies, minus the ones with no solution before any request."""
    key = (season, name)
    if key not in _U:
        E = eng(season)
        cs = CapacityStudy(E, [0], share_baseline=True, cache_cases=True, drop_insecure=DROP_INSECURE)
        _U[key] = usable_contingencies(cs, conts_for(E, name))[0]
    return _U[key]


def cluster_job(c):
    E = eng(c["season"]); reqs = c["requests"]
    out = dict(seed=c["seed"], season=c["season"])
    for name in [k for k in ("P1", "P1+P7") if k in c]:
        cs = usable(c["season"], name)
        L = dc.Lodf(E.case, cs)
        dc_ind = [L.capacity(r["bus"], r["kind"], r["mw"]) for r in reqs]
        pick = L.best_subset(reqs)
        st = CapacityStudy(E, sorted(set(r["bus"] for r in reqs)), share_baseline=SCREEN, cache_cases=SCREEN, drop_insecure=DROP_INSECURE)
        a = np.zeros(len(reqs)); a[pick["admitted"]] = 1
        if not pick["admitted"]:
            ac_ok = True
        elif SCREEN:
            ac_ok = st.secure_screened(reqs, a, cs, Screen(st.dc_rank(reqs, cs)))
        else:
            ac_ok = st.secure(reqs, a, cs)[0]
        out[name] = dict(dc_individual=dc_ind, ac_individual=[i["capacity_mw"] for i in c[name]["individual"]],
                         dc_pick=pick, dc_pick_ac_secure=bool(ac_ok), ac_best_mw=c[name]["cluster"]["mw"],
                         first_come_mw=c[name]["queue"]["mw"])
    return out


def map_job(m):
    E = eng(m["season"])
    res = {}
    names = [k for k in ("N0", "P1") if k in m]
    for name in names:
        cs = [] if name == "N0" else usable(m["season"], "P1")
        res[name] = dc.Lodf(E.case, cs).capacity(m["bus"], m["kind"], R["map_cap_mw"])
    return dict(season=m["season"], bus=m["bus"], kind=m["kind"], dc=res, ac={k: m[k]["mw"] for k in names})


if __name__ == "__main__":
    seasons = SEASONS_RUN or list(SEASONS)
    maps = [m for m in R["map"] if m["season"] in seasons]
    cls = [c for c in R["clusters"] if c["season"] in seasons]
    with mp.get_context("spawn").Pool(NPROC) as p:
        m = p.map(map_job, maps, chunksize=8)
        cl = p.map(cluster_job, cls, chunksize=1)
    json.dump(dict(case=CASE, screened=SCREEN, source=SRC, map=m, clusters=cl), open(OUT, "w"), indent=1)
    print("wrote", OUT, len(m), "map rows", len(cl), "clusters")
