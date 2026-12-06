"""Capacity study on one grid: (A) hosting-capacity map for new generation and new load at every bus, per season,
with no outages (N-0) and under every single outage (P1); (B) clusters of nearby requests per season: each request
alone, the cluster scaled together, the best all-or-nothing subset (exact cluster decision), largest-first admission
and first-come admission (random queue order). Violations that exist before any request is added are not charged
to the requests (see CapacityStudy._ok), under P1 and under P1 + P7.

Usage: python bench/capacity_study.py case118 [n_clusters] [nproc] -> results/capacity_<case>.json

Optional flags (every one off by default, so the earlier runs are unchanged):
  --buses=N       sample N buses for the map instead of every bus of the grid
  --queue=1       cluster sizes and placement from PJM's active queue (bench/queue_requests.py): MW capped and scaled,
                  bus within a few hops of a random centre, 5 to 8 requests, about 30% loads
  --screen=1      screened mode (gridengine.capacity.Screen): most-at-risk cases first, same decisions
  --season=S      one season only (repeatable), for splitting a large study across machines
  --sets=P1       contingency sets for the clusters (default P1,P1+P7)
  --seed=N        seed for the bus sample and the clusters (default 0)
  --budget=S      stop after S seconds and write what is done, marked partial
  --resume=1      pick up an existing results file and skip whatever it already holds
  --out=PATH      output file (default results/capacity_<case>.json)
  --kmin=5 --kmax=8   cluster size range (default 5 to 8); the exact search takes up to 2^K checks
  --mapcap=MW     cap of the bus map (default 15% of the grid's load)
  --nomap=1       clusters only (skip the bus map)
  --recheck=1     re-check every cluster answer (best subset, largest first, first come, joint) on the FULL
                  contingency set in AC with a fresh, unscreened, uncached study; stored as `recheck` per set

Before any request is added, the outages the grid as it is cannot pass are dropped from the set
(`gridengine.capacity.usable_contingencies`): either their AC power flow has no solution, or it converges with a
violation. No admitted set can be blamed for what is already there, and keeping them zeroes almost every project on
the grid (IEEE 300 summer has 16 single outages with no solution and 33 more already insecure). How many were
dropped, by reason and which, is in the `dropped_contingencies` field of the JSON, per season and set; everything
reported is checked against what is left.
"""
import json, os, sys, time, multiprocessing as mp
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, load_case, apply_season, SEASONS, p1, p7
from gridengine.contingencies import p2, p4_sample
from gridengine.capacity import CapacityStudy, Screen, usable_contingencies
import networkx as nx
import queue_requests as qr


def flag(name, default=None, cast=str):
    for a in sys.argv[1:]:
        if a.split("=", 1)[0] == "--" + name:
            return cast(a.split("=", 1)[1]) if "=" in a else cast(True)
    return default


POS = [a for a in sys.argv[1:] if not a.startswith("--")]
CASE = POS[0] if POS else "case118"
NCL = int(POS[1]) if len(POS) > 1 else 30
NPROC = int(POS[2]) if len(POS) > 2 else (os.cpu_count() or 2)
NBUS = flag("buses", None, int)
QUEUE = bool(flag("queue", 0, int))
SCREEN = bool(flag("screen", 0, int))
SEASONS_RUN = flag("season", None, lambda v: v.split(","))
SETS = flag("sets", ["P1", "P1+P7"], lambda v: [x for x in v.split(",") if x])
MAPSET = flag("mapset", "P1")   # outage set for the bus map: P1 (default) or P1+P2+P4 (bus faults and a seeded sample of stuck-breaker pairs)
SEED = flag("seed", 0, int)
BUDGET = flag("budget", None, float)
RESUME = bool(flag("resume", 0, int))
OUT = flag("out", f"results/capacity_{CASE}.json")
KMIN = flag("kmin", 5, int)
KMAX = flag("kmax", 8, int)
MAPCAP = flag("mapcap", None, float)
TOLMW = flag("tolmw", None, float)   # map resolution in MW (bisection tolerance = tolmw / mw_max); default 2% of mw_max
NOMAP = bool(flag("nomap", 0, int))
RECHECK = bool(flag("recheck", 0, int))
# 1 = drop outages the grid already fails without any request (the rule of the 2026-11-30 to 12-02 runs); 0 = keep
# them and charge a request only if it worsens them (the IEEE 118 rule, and the library default)
DROP_INSECURE = bool(flag("dropinsecure", 0, int))
_E = {}


def engines():
    if not _E:
        base = Engine(load_case(CASE))
        _E["base"] = base
        for s in SEASONS:
            _E[s] = Engine(apply_season(base.case, s))
        _E["sizes"] = qr.sizes()     # PJM queue, read once per process (only used with --queue=1)
    return _E


def sets_for(E):
    s = {"P1": p1(E.branches), "P1+P7": p1(E.branches) + p7(E.branches)}
    if MAPSET == "P1+P2+P4":
        s["P1+P2+P4"] = p1(E.branches) + p2(E.branches) + p4_sample(E.branches, n=200, seed=0)
    return s


_U = {}


def usable(season, names=("P1", "P1+P7")):
    """Usable sets of one season (see usable_contingencies), cached per process on the engine's shared baseline."""
    got = _U.setdefault(season, {})
    E = engines()[season]
    for name in names:
        if name not in got:
            cs = CapacityStudy(E, [0], share_baseline=True, cache_cases=True, drop_insecure=DROP_INSECURE)
            got[name] = usable_contingencies(cs, sets_for(E)[name])
    return {k: got[k] for k in names}


def map_job(a):
    """One map row. The main process passes the season's kept P1 set and the season's total load, so a worker can
    neither measure against another season's outage list nor run on another season's grid without it being recorded:
    `keep_mismatch` / `season_mismatch` flag any row where the worker's own view disagrees (the main list is used)."""
    if len(a) == 6:
        season, bus, kind, mw_max, main_keep, main_load = a
    else:
        season, bus, kind, mw_max = a
        main_keep, main_load = None, None
    E = engines()[season]
    cs = CapacityStudy(E, [bus], share_baseline=SCREEN, cache_cases=SCREEN, drop_insecure=DROP_INSECURE)
    own_keep = usable(season, (MAPSET,))[MAPSET][0]
    p1_keep = [tuple(c) for c in main_keep] if main_keep is not None else own_keep
    flags = {}
    if main_keep is not None:
        flags["keep_mismatch"] = sorted(map(tuple, own_keep)) != sorted(p1_keep)
        if flags["keep_mismatch"]:
            # record which outages flip, so a borderline (numerical) disagreement can be told apart from a logic bug
            om, ow = set(map(tuple, p1_keep)), set(map(tuple, own_keep))
            flags["keep_diff"] = dict(only_main=[[int(x) for x in c] for c in sorted(om - ow)],
                                      only_worker=[[int(x) for x in c] for c in sorted(ow - om)])
        flags["season_mismatch"] = abs(float(E.case["bus"][:, 2].sum()) - main_load) > 1e-6
    out = {}
    for name, conts in (("N0", []), (MAPSET, p1_keep)):
        req = [dict(bus=bus, mw=mw_max, kind=kind)]
        tol = min(0.02, TOLMW / mw_max) if TOLMW else 0.02
        c = (cs.capacity_screened(req, conts, tol=tol) if SCREEN and name == MAPSET
             else cs.capacity(req, conts, tol=tol))
        out[name] = dict(mw=c["mw"], capped=bool(c.get("censored")), binding=c["binding"])
    # n_kept: the outages this row was measured against (the report audits every row against it)
    return dict(season=season, bus=bus, kind=kind, n_kept=len(p1_keep), **flags, **out)


def cluster_requests(seed, season, total_load):
    """The cluster's requests: PJM queue sizes and co-location with --queue=1, the lognormal draw otherwise."""
    rng = np.random.default_rng(1000 + seed)
    E = engines()[season]
    if QUEUE:
        _E.setdefault("graph", qr.graph(E.branches))
        cl = qr.cluster_requests(_E["graph"], rng, _E["sizes"], qr.scale(total_load), kmin=KMIN, kmax=KMAX)
        return cl, rng
    G = nx.Graph([(b["f"], b["t"]) for b in E.branches])
    center = int(rng.choice(list(G.nodes)))
    near = sorted(nx.single_source_shortest_path_length(G, center, cutoff=2))
    K = int(rng.integers(KMIN, KMAX + 1))
    buses = rng.choice(near, size=min(K, len(near)), replace=len(near) < K)
    reqs = []
    for b in buses:
        kind = "load" if rng.random() < 0.3 else "gen"     # about 30% large loads (data centers), 70% generation
        mw = float(np.clip(rng.lognormal(np.log(0.02 * total_load), 0.6), 5, 0.08 * total_load))
        reqs.append(dict(bus=int(b), mw=round(mw, 1), kind=kind))
    return dict(center=center, requests=reqs), rng


def recheck(E, reqs, conts, cl, lf, q, t):
    """Every final cluster answer through a fresh study (no screen, no cache, own baseline) on the full set."""
    fresh = CapacityStudy(E, sorted({r["bus"] for r in reqs}), drop_insecure=DROP_INSECURE)
    out = {}
    for key, adm in (("cluster", cl["admitted"]), ("largest_first", lf["admitted"]), ("queue", q["admitted"])):
        a = np.zeros(len(reqs)); a[adm] = 1
        out[key] = bool(fresh.secure(reqs, a, conts)[0]) if adm else True
    out["joint"] = bool(fresh.secure(reqs, t * np.ones(len(reqs)), conts)[0]) if t > 0 else True
    out["cases"] = 1 + len(conts)
    return out


def cluster_job(a):
    seed, season = a
    t0 = time.time()
    E = engines()[season]
    total_load = E.case["bus"][:, 2].sum()
    spec, rng = cluster_requests(seed, season, total_load)
    reqs = spec["requests"]
    cs = CapacityStudy(E, sorted({r["bus"] for r in reqs}), share_baseline=SCREEN, cache_cases=SCREEN, drop_insecure=DROP_INSECURE)
    mk = max(10, len(reqs))
    res = dict(seed=seed, season=season, center=spec["center"], requests=reqs, requested_mw=float(sum(r["mw"] for r in reqs)))
    if "sizes_pjm" in spec:
        res["sizes_pjm"] = spec["sizes_pjm"]
        res["max_hops"] = spec["max_hops"]
    for name in SETS:
        conts = usable(season)[name][0]
        res.setdefault("n_kept", {})[name] = len(conts)
        if SCREEN:
            scr = Screen(cs.dc_rank(reqs, conts))
            ind = cs.individual_screened(reqs, conts, screen=scr)
            jt = cs.capacity_screened(reqs, conts, screen=scr)
            cl = cs.best_subset(reqs, conts, max_k=mk, screen=scr)
            lf = cs.admit(reqs, conts, screen=scr)
            q = cs.admit(reqs, conts, order=list(rng.permutation(len(reqs))), screen=scr)
        else:
            ind = cs.individual(reqs, conts)
            jt = cs.joint(reqs, conts)
            cl = cs.best_subset(reqs, conts, max_k=mk)
            lf = cs.admit(reqs, conts)
            q = cs.admit(reqs, conts, order=list(rng.permutation(len(reqs))))
        res[name] = dict(individual=ind, joint_mw=jt["mw"], joint_t=jt["t"], joint_binding=jt["binding"],
                         baseline=cs.baseline_stats(conts),
                         cluster=cl, largest_first=lf, queue=q, sum_individual_mw=float(sum(i["capacity_mw"] for i in ind)),
                         fits_alone_mw=float(sum(r["mw"] for r, i in zip(reqs, ind) if i["fits"])))
        if RECHECK:
            res[name]["recheck"] = recheck(E, reqs, conts, cl, lf, q, jt["t"])
    res["solves"] = cs.solves
    res["seconds"] = time.time() - t0
    return res


def main():
    t0 = time.time()
    E = engines()
    nb = E["base"].case["bus"].shape[0]
    total_load = E["base"].case["bus"][:, 2].sum()
    mw_max = MAPCAP if MAPCAP else round(0.15 * total_load, -1)
    seasons = SEASONS_RUN or list(SEASONS)
    rng = np.random.default_rng(SEED)
    buses = qr.sample_buses(rng, NBUS, nb) if NBUS else list(range(nb))
    dropped = {}
    for s in seasons:
        dropped[s] = {name: dict(n_kept=len(keep), n_dropped=len(dr),
                                 n_no_solution=sum(d["reason"].startswith("no solution") for d in dr),
                                 n_insecure=sum(d["reason"].startswith("already insecure") for d in dr),
                                 contingency=[d["contingency"] for d in dr],
                                 reason="dropped before any request: no AC solution or already insecure")
                      for name, (keep, dr) in usable(s).items()}
    out = dict()
    if RESUME and os.path.exists(OUT):
        out = json.load(open(OUT))
    out.update(case=CASE, n_bus=nb, total_load_mw=float(total_load), map_cap_mw=mw_max, map_resolution_mw=(min(0.02, TOLMW / mw_max) if TOLMW else 0.02) * mw_max, ratings=E["base"].ratings,
               q_limits=E["base"].q_limits,
               balance="new generation displaces existing generators pro rata; new load served pro rata",
               seasons=list(seasons), screened=SCREEN, map_set=MAPSET, bus_sample=buses, seed=SEED, sets=list(SETS),
               dropped_contingencies=dropped,
               queue_sizes=(dict(source="data/pjm_generation_requests.csv (PJM PlanningQueues.xml), active requests",
                                 cap_mw=qr.CAP_MW, grid_scale=qr.scale(total_load), placement="co-located: 3K nearest buses within 4 hops of a random seed bus",
                                 load_share=0.3) if QUEUE else None),
               k_range=[KMIN, KMAX], nproc=NPROC)
    out.setdefault("map", [])
    out.setdefault("clusters", [])
    seen_m = {(m["season"], m["bus"], m["kind"]) for m in out["map"]}
    seen_c = {(c["season"], c["seed"]) for c in out["clusters"]}

    def write(partial=True):
        out["partial"] = bool(partial)
        out["wall_seconds"] = time.time() - t0
        os.makedirs(os.path.dirname(OUT) or ".", exist_ok=True)
        json.dump(out, open(OUT, "w"), indent=1, default=float)

    def enough():
        return BUDGET is not None and time.time() - t0 > BUDGET

    ctx = mp.get_context("spawn")
    # seasons and kinds interleaved, so a run cut short by --budget still covers every season (same results)
    keep_main = {s: [tuple(int(x) for x in c) for c in usable(s, (MAPSET,))[MAPSET][0]] for s in seasons}
    load_main = {s: float(engines()[s].case["bus"][:, 2].sum()) for s in seasons}
    jobs_m = [] if NOMAP else [(s, b, k, mw_max, keep_main[s], load_main[s]) for b in buses for s in seasons
                               for k in ("gen", "load") if (s, b, k) not in seen_m]
    print(f"map jobs {len(jobs_m)}, cluster jobs {len(seasons) * NCL}", flush=True)
    with ctx.Pool(NPROC) as p:
        for i, r in enumerate(p.imap_unordered(map_job, jobs_m, chunksize=1), 1):
            out["map"].append(r)
            if i % 20 == 0:
                write()
                print("map", i, "/", len(jobs_m), round(time.time() - t0), "s", flush=True)
            if enough():
                p.terminate()
                write()
                print("budget reached in the map", flush=True)
                sys.exit(0)
        out["map"].sort(key=lambda m: (seasons.index(m["season"]), m["bus"], m["kind"]))
        print("map done", round(time.time() - t0), "s", flush=True)
        jobs_c = [(i, s) for i in range(NCL) for s in seasons if (s, i) not in seen_c]
        for i, r in enumerate(p.imap_unordered(cluster_job, jobs_c, chunksize=1), 1):
            out["clusters"].append(r)
            print("cluster", r["season"], r["seed"], r["P1"]["cluster"]["mw"], round(r["solves"]), "solves",
                  round(time.time() - t0), "s", flush=True)
            write()
            if enough():
                p.terminate()
                write()
                print("budget reached in the clusters", flush=True)
                sys.exit(0)
    out["clusters"].sort(key=lambda c: (seasons.index(c["season"]), c["seed"]))
    write(partial=False)
    print("wrote", OUT, round(time.time() - t0), flush=True)


if __name__ == "__main__":
    main()
