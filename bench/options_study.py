"""Step 3: ways to make room. For every cluster in results/capacity_<case>.json (same requests, seasons and P1 set),
the plain best subset and each option (gridengine/options.py): flexible loads keep 0.5 and 0.0, storage 25% and 50%
of each load, generation on a remedial action scheme keep 0.0, the best single switch, partial MW.

Usage: python bench/options_study.py case118 [nproc] [first] [count] -> results/options_<case>.json

Optional flags (off by default, so the earlier run is unchanged):
  --screen=1   screened mode (OptionsStudy(screen=True)): most-at-risk cases first, same answers
  --season=S   one season only (repeatable)
  --budget=S   stop after S seconds and write what is done, marked partial
  --resume=1   pick up an existing results file and skip the clusters it already holds
  --out=PATH   output file
  --src=PATH   Step 2 file to read (default results/capacity_<case>.json)
  --top=N      switching candidates per cluster (default 20)
"""
import json, os, sys, time, multiprocessing as mp
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, load_case, apply_season, SEASONS, p1
from gridengine.capacity import CapacityStudy, usable_contingencies
from gridengine.options import OptionsStudy

POS = [a for a in sys.argv[1:] if not a.startswith("--")]


def flag(name, default=None, cast=str):
    for a in sys.argv[1:]:
        if a.split("=", 1)[0] == "--" + name:
            return cast(a.split("=", 1)[1]) if "=" in a else cast(True)
    return default


CASE = POS[0] if POS else "case118"
NPROC = int(POS[1]) if len(POS) > 1 else (os.cpu_count() or 2)
FIRST = int(POS[2]) if len(POS) > 2 else 0
COUNT = int(POS[3]) if len(POS) > 3 else None
SCREEN = bool(flag("screen", 0, int))
DROP_INSECURE = bool(flag("dropinsecure", 0, int))   # see capacity_study.py
SEASONS_RUN = flag("season", None, lambda v: v.split(","))
BUDGET = flag("budget", None, float)
RESUME = bool(flag("resume", 0, int))
OUT = flag("out", f"results/options_{CASE}.json" if COUNT is None and FIRST == 0
           else f"results/options_{CASE}_{FIRST}_{COUNT}.json")
SRC = flag("src", f"results/capacity_{CASE}.json")
TOP = flag("top", 20, int)
OPTIONS = ["flex_load_50", "flex_load_0", "storage_25", "storage_50", "ras_gen_0", "switch", "partial"]
_E = {}


def engines():
    if not _E:
        base = Engine(load_case(CASE))      # same construction as bench/capacity_study.py
        _E["base"] = base
        for s in SEASONS:
            _E[s] = Engine(apply_season(base.case, s))
    return _E


_U = {}


def usable(season):
    """P1 as Step 2 used it: the same single outages, minus the ones with no solution before any request."""
    if season not in _U:
        E = engines()[season]
        cs = CapacityStudy(E, [0], share_baseline=True, cache_cases=True, drop_insecure=DROP_INSECURE)
        _U[season] = usable_contingencies(cs, p1(E.branches))[0]
    return _U[season]


def job(c):
    t0 = time.time()
    E = engines()[c["season"]]
    o = OptionsStudy(E, c["requests"], usable(c["season"]), screen=SCREEN)
    rec = o.record(top=TOP)
    rec.update(seed=c["seed"], season=c["season"], center=c["center"], requests=c["requests"],
               plain_mw_step2=float(c["P1"]["cluster"]["mw"]), seconds=time.time() - t0)
    print(c["season"], c["seed"], "plain", rec["plain"]["mw"], {k: round(v["gain_mw"], 1) for k, v in rec["options"].items()},
          round(rec["seconds"]), flush=True)
    return rec


def summarize(recs):
    s = dict(n_clusters=len(recs), n_not_fit=int(sum(not r["fits"] for r in recs)),
             plain_mw=float(sum(r["plain"]["mw"] for r in recs)), requested_mw=float(sum(r["total_mw"] for r in recs)),
             plain_matches_step2=int(sum(abs(r["plain"]["mw"] - r["plain_mw_step2"]) < 1e-6 for r in recs)),
             all_rechecks_pass=bool(all(r["plain"]["recheck"] and all(v["recheck"] for v in r["options"].values())
                                        for r in recs)),
             options={})
    nf = [r for r in recs if not r["fits"]]
    for k in OPTIONS:
        g = np.array([r["options"][k]["gain_mw"] for r in recs])
        gnf = np.array([r["options"][k]["gain_mw"] for r in nf]) if nf else np.zeros(0)
        s["options"][k] = dict(total_mw=float(sum(r["options"][k]["mw"] for r in recs)), gain_mw=float(g.sum()),
                               clusters_with_gain=int((g > 1e-6).sum()), share_all=float((g > 1e-6).mean()),
                               share_not_fit=float((gnf > 1e-6).mean()) if len(gnf) else 0.0,
                               rechecks_failed=int(sum(not r["options"][k]["recheck"] for r in recs)),
                               below_plain=int((g < -1e-6).sum()))
    s["clusters_with_loads_not_fit"] = int(sum(any(q["kind"] == "load" for q in r["requests"]) for r in nf))
    return s


def main():
    t0 = time.time()
    cap = json.load(open(SRC))
    clusters = cap["clusters"][FIRST:None if COUNT is None else FIRST + COUNT]
    if SEASONS_RUN:
        clusters = [c for c in clusters if c["season"] in SEASONS_RUN]
    E = engines()
    out = json.load(open(OUT)) if RESUME and os.path.exists(OUT) else {}
    done = {(c["season"], c["seed"]) for c in out.get("clusters", [])}
    jobs = [c for c in clusters if (c["season"], c["seed"]) not in done]
    out.update(case=CASE, contingencies="P1", ratings=E["base"].ratings, q_limits=E["base"].q_limits,
               source=SRC, switch_candidates=TOP, options=OPTIONS, screened=SCREEN, nproc=NPROC)
    out.setdefault("clusters", [])
    print(f"{len(jobs)} clusters to run ({len(done)} already done)", flush=True)
    with mp.get_context("spawn").Pool(NPROC) as p:
        try:
            for i, r in enumerate(p.imap_unordered(job, jobs, chunksize=1), 1):
                out["clusters"].append(r)
                out["summary"] = summarize(out["clusters"])
                out["partial"] = True
                out["wall_seconds"] = time.time() - t0
                json.dump(out, open(OUT, "w"), indent=1, default=float)
                if BUDGET is not None and time.time() - t0 > BUDGET:
                    p.terminate()
                    print("budget reached", flush=True)
                    break
        finally:
            if out["clusters"]:
                out["summary"] = summarize(out["clusters"])
                out["partial"] = len(out["clusters"]) < len(clusters)
                out["wall_seconds"] = time.time() - t0
                json.dump(out, open(OUT, "w"), indent=1, default=float)
    print("wrote", OUT, round(time.time() - t0), flush=True)


if __name__ == "__main__":
    main()
