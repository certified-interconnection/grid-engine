"""Sensitivity of the Step 2 headlines to stated operating assumptions (Y4-realism, part 1).

Each cell changes one assumption from Step 2's own settings. The default cell ("base") is exactly the code path the
committed Step 2 study uses (pro-rata balancing, unity power factor for every request, no generator reactive limits),
and the study re-runs it so the reproduction can be checked against results/capacity_<case>.json.

Cells (one factor at a time):
  base         keys: pro rata balancing, unity power factor, no reactive limits          (Step 2 settings)
  pf_load_095  requests: new load at 0.95 lagging (Q = P tan(acos 0.95)), generation unity
  pf_load_090  requests: new load at 0.90 lagging, generation unity
  pf_gen_095   requests: new generation at 0.95 lagging (the unit supplies Q), new load unity
  pf_both_095  requests: new load at 0.95 lagging and new generation at 0.95 lagging
  slack        all new imbalance balanced by the slack bus alone
  merit        merit-order redispatch by marginal cost from the MATPOWER gencost table within PMIN/PMAX
  q_limits     generator reactive limits enforced (MATPOWER outer loop, Engine q_limits)

Power factor applies to the requested injection only (gridengine/capacity.py: pf_load / pf_gen), not to the existing
loads. DC picks ignore reactive power by construction (DC has no Q); the AC check of the DC pick uses the cell's pf.

Headlines, per cell, per season, per contingency set (P1 and P1+P7), checked against the FULL contingency set:
  map       median MW of new generation and of new load that a bus can take with no outages (N0) and under P1 and
            P1+P7, and the median share of that capacity each set removes
  clusters  best-subset MW, first-come MW, gain of the best subset over first come,
            share of clusters where the best subset beats first come,
            DC (linear) pick MW, and the share of clusters where the DC pick is not AC-secure

Samples (stated, fixed across cells so cells are comparable):
  - map: a seeded random sample of buses (`--buses`, default 30), the same buses in every cell and season
  - clusters: the first `--clusters` seeds (default 5) of the Step 2 cluster generator per season, regenerated here
    with the same rule as bench/capacity_study.cluster_job and checked against the committed requests for IEEE 118.
    The first-come queue is the same draw in every cell, and the P1+P7 column uses Step 2's second draw, so the base
    cell reproduces the committed first-come totals.
Part 2 (P2, P4) is in bench/breaker_study.py.

Usage:
  python bench/sensitivity_study.py <case> [map|clusters|all] [--buses N] [--clusters N] [--nproc N] [--cells a,b]
Writes results/sensitivity_<case>[_<part>].json (raw records plus a summary with 95% intervals).
"""
import argparse
import json
import os
import sys
import time
import multiprocessing as mp

import networkx as nx
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, load_case, apply_season, SEASONS, p1, p7, dc
from gridengine.capacity import CapacityStudy

CELLS = {
    "base": dict(balance="gens", pf_load=None, pf_gen=None, q_limits=False),
    "pf_load_095": dict(balance="gens", pf_load=0.95, pf_gen=None, q_limits=False),
    "pf_load_090": dict(balance="gens", pf_load=0.90, pf_gen=None, q_limits=False),
    "pf_gen_095": dict(balance="gens", pf_load=None, pf_gen=0.95, q_limits=False),
    "pf_both_095": dict(balance="gens", pf_load=0.95, pf_gen=0.95, q_limits=False),
    "slack": dict(balance="slack", pf_load=None, pf_gen=None, q_limits=False),
    "merit": dict(balance="merit", pf_load=None, pf_gen=None, q_limits=False),
    "q_limits": dict(balance="gens", pf_load=None, pf_gen=None, q_limits=True),
}
CELL_ORDER = list(CELLS)
_E = {}


def engine(case, season, q_limits):
    """Season engine for one (season, reactive-limits) combination, built the way bench/capacity_study.py builds it:
    the base case first (which writes the synthetic ratings back into the case), then the season variant."""
    key = (season, bool(q_limits))
    if key not in _E:
        if "case" not in _E:
            _E["case"] = load_case(case)
            _E["base"] = Engine(_E["case"])
            _E["case"] = _E["base"].case
        _E[key] = Engine(apply_season(_E["case"], season), q_limits=bool(q_limits))
    return _E[key]


def study(eng, buses, cell):
    c = CELLS[cell]
    return CapacityStudy(eng, buses, balance=c["balance"], pf_load=c["pf_load"], pf_gen=c["pf_gen"])


def conts_for(eng, name):
    return p1(eng.branches) if name == "P1" else p1(eng.branches) + p7(eng.branches)


def make_cluster(eng, seed):
    """The cluster generator of bench/capacity_study.cluster_job, replayed from its seed (same rule, same numbers),
    with the first-come queue order drawn at the same point in the random stream as in Step 2."""
    rng = np.random.default_rng(1000 + seed)
    G = nx.Graph([(b["f"], b["t"]) for b in eng.branches])
    center = int(rng.choice(list(G.nodes)))
    near = sorted(nx.single_source_shortest_path_length(G, center, cutoff=2))
    K = int(rng.integers(5, 9))
    buses = rng.choice(near, size=min(K, len(near)), replace=len(near) < K)
    total_load = eng.case["bus"][:, 2].sum()
    reqs = []
    for b in buses:
        kind = "load" if rng.random() < 0.3 else "gen"
        mw = float(np.clip(rng.lognormal(np.log(0.02 * total_load), 0.6), 5, 0.08 * total_load))
        reqs.append(dict(bus=int(b), mw=round(mw, 1), kind=kind))
    queue = [int(j) for j in rng.permutation(len(reqs))]
    # Step 2 draws a fresh queue inside each contingency-set block, so the P1+P7 column uses a second draw.
    # Keeping both draws makes the base cell reproduce the committed first-come totals exactly.
    queue_p7 = [int(j) for j in rng.permutation(len(reqs))]
    return dict(center=center, requests=reqs, queue=queue, queue_p7=queue_p7)


# ----------------------------------------------------------------------------------------- jobs (run in worker processes)
def map_job(a):
    case, cell, season, kind, bus, mw_max = a
    c = CELLS[cell]
    eng = engine(case, season, c["q_limits"])
    st = study(eng, [bus], cell)
    out = dict(cell=cell, season=season, kind=kind, bus=bus)
    for name, cs in (("N0", []), ("P1", p1(eng.branches)), ("P1+P7", conts_for(eng, "P1+P7"))):
        r = st.capacity([dict(bus=bus, mw=mw_max, kind=kind)], cs, tol=0.02)
        out[name] = dict(mw=r["mw"], capped=bool(r.get("censored")), binding=r["binding"])
    return out


def cluster_job(a):
    case, cell, season, seed = a
    c = CELLS[cell]
    eng = engine(case, season, c["q_limits"])
    t0 = time.time()
    cl = make_cluster(eng, seed)
    reqs = cl["requests"]
    st = study(eng, sorted(set(r["bus"] for r in reqs)), cell)
    out = dict(cell=cell, season=season, seed=seed, center=cl["center"], requests=reqs, queue=cl["queue"],
               queue_p7=cl["queue_p7"], requested_mw=float(sum(r["mw"] for r in reqs)))
    for name in ("P1", "P1+P7"):
        cs = conts_for(eng, name)
        best = st.best_subset(reqs, cs)
        first = st.admit(reqs, cs, order=cl["queue"] if name == "P1" else cl["queue_p7"])
        pick = dc.best_subset(eng.case, reqs, cs, balance=c["balance"])
        a_ = np.zeros(len(reqs)); a_[pick["admitted"]] = 1
        ac_ok = st.secure(reqs, a_, cs)[0] if pick["admitted"] else True
        out[name] = dict(best_mw=best["mw"], best_admitted=best["admitted"], best_checks=best["checks"],
                         first_mw=first["mw"], first_admitted=first["admitted"],
                         dc_mw=pick["mw"], dc_admitted=pick["admitted"], dc_ac_secure=bool(ac_ok))
    out["seconds"] = time.time() - t0
    return out


# ----------------------------------------------------------------------------------------- summary with intervals
def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"),) * 2
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (c - h) / d, (c + h) / d


def _pct(v):
    return tuple(float(x) for x in np.percentile(v, [2.5, 97.5]))


def boot(f, *arrs, B=2000, seed=0):
    """Generic bootstrap over rows (kept for callers that pass an arbitrary statistic; slow for large B)."""
    rng = np.random.default_rng(seed)
    n = len(arrs[0])
    if n == 0:
        return (float("nan"),) * 2
    vals = [f(*[ar[i] for ar in arrs]) for i in [rng.integers(0, n, n) for _ in range(B)]]
    return _pct(vals)


def _idx(n, B, seed):
    return np.random.default_rng(seed).integers(0, n, (B, n))


def boot_median(x, B=2000, seed=0):
    x = np.asarray(x, float)
    if len(x) == 0:
        return (float("nan"),) * 2
    return _pct(np.median(x[_idx(len(x), B, seed)], axis=1))


def boot_ratio(a, b, B=2000, seed=0):
    """Bootstrap interval for sum(a) / sum(b) - 1 over the same resampled rows. A resample whose first-come total is
    zero (possible when a cluster admitted nothing) has no ratio, so it is dropped instead of turning the interval into
    nan. The number of draws used is not reported; any cell with such clusters has a wide interval anyway."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) == 0:
        return (float("nan"),) * 2
    i = _idx(len(a), B, seed)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.sum(a[i], axis=1) / np.sum(b[i], axis=1) - 1.0
    r = r[np.isfinite(r)]
    return _pct(r) if len(r) else (float("nan"),) * 2


def boot_sum_diff(a, b, B=2000, seed=0):
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) == 0:
        return (float("nan"),) * 2
    return _pct(np.sum((a - b)[_idx(len(a), B, seed)], axis=1))


def summarize_map(rows, cells):
    """Per cell, kind and season: the median N0 capacity, and for each contingency set the median capacity left and
    the median share of the N0 capacity it removes, with bootstrap 95% intervals over buses."""
    out = {}
    for cell in cells:
        out[cell] = {}
        for kind in ("gen", "load"):
            out[cell][kind] = {}
            for season in SEASONS:
                m = [r for r in rows if r["cell"] == cell and r["kind"] == kind and r["season"] == season]
                if not m:
                    continue
                n0 = np.array([r["N0"]["mw"] for r in m])
                keep = n0 > 1e-6
                lo0, hi0 = boot_median(n0)
                d = dict(n=len(m), n0=dict(mw=float(np.median(n0)), ci=[lo0, hi0]), sets={})
                for name in ("P1", "P1+P7"):
                    v = np.array([r[name]["mw"] for r in m])
                    lo, hi = boot_median(v)
                    loss = 1 - v[keep] / n0[keep]
                    ll, lh = boot_median(loss)
                    reasons = {}
                    for r in m:
                        if r[name]["binding"]:
                            k = r[name]["binding"]["reason"]
                            reasons[k] = reasons.get(k, 0) + 1
                    d["sets"][name] = dict(mw=float(np.median(v)), ci=[lo, hi],
                                            loss=float(np.median(loss)) if len(loss) else float("nan"),
                                            loss_ci=[ll, lh],
                                            share_capped=float(np.mean([r[name]["capped"] for r in m])),
                                            binding_reasons=reasons)
                out[cell][kind][season] = d
    return out


def _cluster_stats(r, name):
    """Pooled (or per-season) cluster statistics for one contingency set `name`."""
    best = np.array([x[name]["best_mw"] for x in r])
    first = np.array([x[name]["first_mw"] for x in r])
    dcmw = np.array([x[name]["dc_mw"] for x in r])
    dcsec = np.array([x[name]["dc_ac_secure"] for x in r])
    better = best > first + 1e-6
    lo, hi = boot_ratio(best, first)
    lob, hib = boot_sum_diff(best, first)
    k, n = int(better.sum()), len(r)
    wl, wh = wilson(k, n)
    kd = int((~dcsec).sum())
    wdl, wdh = wilson(kd, n)
    return dict(
        n=n, requested_mw=float(sum(x["requested_mw"] for x in r)),
        best_mw=float(best.sum()), first_mw=float(first.sum()), dc_mw=float(dcmw.sum()),
        gain_mw=float((best - first).sum()), gain_mw_ci=[lob, hib],
        gain_share=float(best.sum() / first.sum() - 1.0), gain_share_ci=[lo, hi],
        best_beats_first=k, share_best_beats_first=k / n, share_best_beats_first_ci=[wl, wh],
        dc_ac_insecure=kd, share_dc_ac_insecure=kd / n, share_dc_ac_insecure_ci=[wdl, wdh],
        dc_below_best=int((dcmw < best - 1e-6).sum()))


def summarize_clusters(rows, cells):
    """Per cell and contingency set: the pooled numbers over the sampled clusters, plus the same numbers per season
    (n is the seed count per season, so the per-season shares have wide Wilson intervals by construction)."""
    out = {}
    for cell in cells:
        out[cell] = {}
        r = [x for x in rows if x["cell"] == cell]
        if not r:
            continue
        for name in ("P1", "P1+P7"):
            sub = [x for x in r if name in x]
            if not sub:
                continue
            d = _cluster_stats(sub, name)
            d["by_season"] = {s: _cluster_stats([x for x in sub if x["season"] == s], name)
                              for s in SEASONS if any(x["season"] == s for x in sub)}
            out[cell][name] = d
    return out


def _verdict(series, positive, ci_ok):
    """Three levels: every series has the right sign and an interval excluding zero (robust); every series has the
    right sign but some interval includes zero (direction only); some series has the wrong sign (not robust)."""
    if series == 0:
        return "no data"
    if ci_ok == series:
        return "robust"
    return "direction only" if positive == series else "not robust"


def collect(fn, jobs, path, fields, slots, nproc, label):
    """Run jobs in a pool, appending each finished record to `path` (JSON lines) and resuming from it on a rerun,
    so a kernel that is stopped part way keeps everything it finished. Records and job tuples carry the same key
    under different shapes: a dict with `fields`, a tuple with the indices in `slots`."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    done = [json.loads(x) for x in open(path)] if os.path.exists(path) else []
    key = lambda o: tuple(o[f] for f in fields) if isinstance(o, dict) else tuple(o[i] for i in slots)
    have = {key(j) for j in done}
    todo = [j for j in jobs if key(j) not in have]
    print(f"{label}: {len(done)} cached, {len(todo)} to run", flush=True)
    out = list(done)
    if todo:
        with mp.get_context("spawn").Pool(nproc) as p:
            with open(path, "a") as f:
                for i, r in enumerate(p.imap_unordered(fn, todo, chunksize=1), 1):
                    out.append(r)
                    f.write(json.dumps(r, default=float) + "\n")
                    f.flush()
                    if i % 10 == 0 or i == len(todo):
                        print(f"{label} {i}/{len(todo)}", flush=True)
    return out


def robustness(summary_map, summary_clusters, cells):
    """Which Step 2 conclusions survive every assumption. Each rule is stated; intervals are the ones above."""
    out = {}
    # R1: single outages cut the capacity a bus can offer, in every season, kind, contingency set and cell.
    ser = [(c, k, s, nm, v["sets"][nm]) for c in cells for k in ("gen", "load")
           for s, v in summary_map.get(c, {}).get(k, {}).items() for nm in ("P1", "P1+P7")]
    pos = [x for x in ser if x[4]["loss"] > 0]
    ci = [x for x in ser if x[4]["loss_ci"][0] > 0]
    worst = min(ser, key=lambda x: x[4]["loss"]) if ser else None
    out["R1_capacity_cut_by_single_outages"] = dict(
        rule="median share of bus capacity lost from N0 to the contingency set > 0, with the bootstrap lower bound "
             "above zero, in every cell, season, kind and set (P1 and P1+P7)", series=len(ser), positive=len(pos),
        ci_excludes_zero=len(ci),
        failing_ci=[f"{c}/{k}/{s}/{nm}" for c, k, s, nm, v in ser if v["loss_ci"][0] <= 0],
        verdict=_verdict(len(ser), len(pos), len(ci)),
        range=[min(v["loss"] for *_, v in ser), max(v["loss"] for *_, v in ser)] if ser else None,
        weakest=dict(cell=worst[0], kind=worst[1], season=worst[2], set=worst[3], median_loss=worst[4]["loss"],
                     ci=worst[4]["loss_ci"]) if worst else None)
    # R2: deciding over the whole cluster admits more MW than first come, in every season.
    ser2 = [(c, n, s, v) for c in cells for n, d in summary_clusters.get(c, {}).items()
            for s, v in d.get("by_season", {}).items()]
    pos2 = [x for x in ser2 if x[3]["gain_mw"] > 0]
    ci2 = [x for x in ser2 if x[3]["gain_mw_ci"][0] > 0]
    worst2 = min(ser2, key=lambda x: x[3]["gain_share"]) if ser2 else None
    out["R2_best_subset_beats_first_come"] = dict(
        rule="best-subset MW > first-come MW, with the bootstrap lower bound of the gain above zero, in every cell, "
             "season and contingency set", series=len(ser2), positive=len(pos2), ci_excludes_zero=len(ci2),
        failing_ci=[f"{c}/{n}/{s}" for c, n, s, v in ser2 if v["gain_mw_ci"][0] <= 0],
        verdict=_verdict(len(ser2), len(pos2), len(ci2)),
        gain_share_range=[min(v["gain_share"] for *_, v in ser2), max(v["gain_share"] for *_, v in ser2)] if ser2 else None,
        weakest=dict(cell=worst2[0], set=worst2[1], season=worst2[2], gain_share=worst2[3]["gain_share"],
                     ci=worst2[3]["gain_share_ci"]) if worst2 else None)
    # R3: the DC pick is not always AC-secure (a linear screen cannot certify on its own), in every season.
    ser3 = ser2
    pos3 = [x for x in ser3 if x[3]["dc_ac_insecure"] > 0]
    ci3 = [x for x in ser3 if x[3]["share_dc_ac_insecure_ci"][0] > 0]
    out["R3_dc_pick_not_always_ac_secure"] = dict(
        rule="the DC pick is AC-insecure in at least one cluster, with the Wilson lower bound on its share above zero, "
             "in every cell, season and contingency set",
        series=len(ser3), positive=len(pos3), ci_excludes_zero=len(ci3),
        failing_ci=[f"{c}/{n}/{s}" for c, n, s, v in ser3 if v["share_dc_ac_insecure_ci"][0] <= 0],
        verdict=_verdict(len(ser3), len(pos3), len(ci3)),
        share_range=[min(v["share_dc_ac_insecure"] for *_, v in ser3),
                     max(v["share_dc_ac_insecure"] for *_, v in ser3)] if ser3 else None)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case")
    ap.add_argument("part", nargs="?", default="all", choices=["map", "clusters", "all"])
    ap.add_argument("--buses", type=int, default=30)
    ap.add_argument("--clusters", type=int, default=5, help="cluster seeds per season (0 to %d available)" % 30)
    ap.add_argument("--nproc", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--cells", default=",".join(CELL_ORDER))
    a = ap.parse_args()
    cells = [c.strip() for c in a.cells.split(",") if c.strip()]
    for c in cells:
        if c not in CELLS:
            raise SystemExit(f"unknown cell {c!r}; choose from {CELL_ORDER}")

    t0 = time.time()
    base = load_case(a.case)
    E = Engine(base)
    nb = E.case["bus"].shape[0]
    mw_max = round(0.15 * E.case["bus"][:, 2].sum(), -1)
    rng = np.random.default_rng(0)
    buses = sorted(int(b) for b in rng.choice(nb, size=min(a.buses, nb), replace=False))
    out = dict(case=a.case, n_bus=nb, map_cap_mw=mw_max, cells={c: CELLS[c] for c in cells}, cell_order=cells,
               bus_sample=buses, bus_sample_rule=f"numpy default_rng(0).choice({nb}, {len(buses)}, replace=False), sorted",
               clusters_per_season=a.clusters, seasons=list(SEASONS), sets=["P1", "P1+P7"], ratings=E.ratings,
               nproc=a.nproc, source="bench/sensitivity_study.py")
    _E["case"] = base
    jobs_map = [(a.case, c, s, k, b, mw_max) for c in cells for s in SEASONS for k in ("gen", "load") for b in buses]
    jobs_cl = [(a.case, c, s, i) for c in cells for s in SEASONS for i in range(a.clusters)]
    if a.part in ("map", "all"):
        out["map"] = collect(map_job, jobs_map, f"results/partial_sensitivity_{a.case}_map.jsonl",
                             ("cell", "season", "kind", "bus"), (1, 2, 3, 4), a.nproc, "map")
        print("map done", len(out["map"]), round(time.time() - t0), flush=True)
    if a.part in ("clusters", "all"):
        out["clusters"] = collect(cluster_job, jobs_cl, f"results/partial_sensitivity_{a.case}_clusters.jsonl",
                                  ("cell", "season", "seed"), (1, 2, 3), a.nproc, "clusters")
        print("clusters done", len(out["clusters"]), round(time.time() - t0), flush=True)

    # reproduction: the default cell must reproduce the committed Step 2 numbers for the same buses and seeds
    rep = {}
    cap_file = f"results/capacity_{a.case}.json"
    if a.part in ("map", "all") and "base" in cells and os.path.exists(cap_file):
        C = json.load(open(cap_file))
        diffs = []
        for r in out["map"]:
            if r["cell"] != "base":
                continue
            m = next((x for x in C["map"] if x["season"] == r["season"] and x["bus"] == r["bus"] and x["kind"] == r["kind"]), None)
            if m is not None:
                diffs.append(abs(r["P1"]["mw"] - m["P1"]["mw"]))
                diffs.append(abs(r["N0"]["mw"] - m["N0"]["mw"]))
        rep["map_max_abs_diff_vs_capacity_file_mw"] = float(max(diffs)) if diffs else None
        rep["map_buses_compared"] = len(diffs) // 2
    if a.part in ("clusters", "all") and "base" in cells and os.path.exists(cap_file):
        C = json.load(open(cap_file))
        req_bad, best_bad, first_bad = 0, 0, 0
        for r in out["clusters"]:
            if r["cell"] != "base":
                continue
            m = next((x for x in C["clusters"] if x["season"] == r["season"] and x["seed"] == r["seed"]), None)
            if m is None:
                continue
            req_bad += int(m["requests"] != r["requests"])
            for name, key in (("P1", "cluster"), ("P1+P7", "cluster")):
                mm = next((x for x in C["clusters"] if x["season"] == r["season"] and x["seed"] == r["seed"]), None)
                best_bad += int(abs(mm[name][key]["mw"] - r[name]["best_mw"]) > 1e-6)
                first_bad += int(abs(mm[name]["queue"]["mw"] - r[name]["first_mw"]) > 1e-6)
        rep["cluster_requests_mismatch"] = req_bad
        rep["cluster_best_mw_mismatch"] = best_bad
        rep["cluster_first_come_mw_mismatch"] = first_bad
    out["reproduction"] = rep

    if a.part in ("map", "all"):
        out["summary_map"] = summarize_map(out["map"], cells)
    if a.part in ("clusters", "all"):
        out["summary_clusters"] = summarize_clusters(out["clusters"], cells)
    if a.part == "all":
        out["robustness"] = robustness(out["summary_map"], out["summary_clusters"], cells)
    out["wall_seconds"] = time.time() - t0
    os.makedirs("results", exist_ok=True)
    name = f"results/sensitivity_{a.case}.json" if a.part == "all" else f"results/sensitivity_{a.case}_{a.part}.json"
    json.dump(out, open(name, "w"), indent=1, default=float)
    print("wrote", name, round(out["wall_seconds"]), flush=True)


if __name__ == "__main__":
    main()
