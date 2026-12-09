"""One command for a planner's own data: network + authorized contingency list + queue requests -> capacities,
the cluster answer, a full AC re-check, and the measured speed-up over studying the requests one at a time.

    python bench/utility_study.py --network model.raw --con authorized.con --requests queue.csv [--season summer_peak]
                                  [--qlim 1] [--out results/utility_study.json]

Inputs (see gridengine/utility_io.py): PSS/E RAW, CGMES, UCTE, PowerFactory or MATPOWER for the network; a PSS/E .con
or CSV for the contingencies (if none is given, every non-islanding single branch outage is used, and the report says
so); a CSV of requests (name, bus, mw, kind) with the planner's own bus numbers.

What is compared, on the same inputs and the same contingency list:
  serial   the way a queue is studied today: requests in queue order, each one studied against every authorized
           contingency on the grid as left by the requests admitted before it, admitted in full or not at all
  cluster  the engine: each request's own capacity, the best subset of the whole cluster (DC-ranked screen, every
           final answer re-checked in full AC against every authorized contingency)
Both report MW admitted, AC power-flow solves and wall time. The speed-up is compute, not calendar months: how long a
real study takes also depends on people, data requests and restudies, which this does not model."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gridengine import Engine, apply_season, p1                               # noqa: E402
from gridengine.capacity import CapacityStudy, Screen, usable_contingencies   # noqa: E402
from gridengine.utility_io import load_network, read_contingencies, read_requests  # noqa: E402


def _conformal_lower(ratios, delta):
    r = np.sort(np.asarray(ratios, float)); k = int(np.floor(delta * (len(r) + 1)))
    return 0.0 if k < 1 else float(r[k - 1])


def certify_or_defer(a, E, keep, reqs):
    """Screen each request: certify "fits" with no AC study when a * (DC capacity) >= its MW, else defer it to the
    full AC capacity study. `a` is a split-conformal lower bound on AC/DC capacity ratios, per group (kind x DC tercile),
    from calibration rows on THIS network (a calibration never transfers across networks). With an exchangeable new
    request, P(AC capacity < a * DC capacity) <= delta, so at most about delta of requests are overpromised."""
    from gridengine.dc import Lodf
    # the screen's DC number uses the outages that are secure before any request: an outage the grid already fails
    # leaves DC only its tolerance band and swamps every request. The AC truth (calibration and deferred studies) is
    # always the full authorized list; conformal validity only needs calibration and screening to use the same DC rule.
    secure = usable_contingencies(CapacityStudy(E, [0], share_baseline=True, drop_insecure=True), keep)[0]
    L = Lodf(E.case, secure)
    cap = float(max(r["mw"] for r in reqs)) * 4.0
    if a.calibrate:
        rng = np.random.default_rng(0)
        nb = E.case["bus"].shape[0]
        rows, t = [], time.time()
        for b in rng.choice(nb, size=min(a.calibrate, nb), replace=False):
            for kind in ("gen", "load"):
                cs = CapacityStudy(E, [int(b)])
                y = cs.capacity([dict(bus=int(b), mw=cap, kind=kind)], keep, tol=0.02)["mw"]
                x = L.capacity(int(b), kind, cap)
                rows.append(dict(bus=int(b), kind=kind, x=float(x), y=float(y), solves=int(cs.solves)))
        rows = [r for r in rows if r["x"] > 0]
        edges = [float(e) for e in np.quantile([r["x"] for r in rows], [1 / 3, 2 / 3])]
        grp = lambda r: f"{r['kind']}-t{int(np.searchsorted(edges, r['x']))}"
        # a group needs at least ceil(1/delta) - 1 rows for a nonzero conformal bound; smaller groups use the pooled one
        need = int(np.ceil(1 / a.delta)) - 1
        pooled = _conformal_lower([r["y"] / r["x"] for r in rows], a.delta)
        alpha = {}
        for g in {grp(r) for r in rows}:
            rg = [r["y"] / r["x"] for r in rows if grp(r) == g]
            alpha[g] = _conformal_lower(rg, a.delta) if len(rg) >= need else pooled
        cal = dict(delta=a.delta, edges=edges, alpha=alpha, pooled_alpha=pooled, n_rows=len(rows), cap_mw=cap,
                   ac_seconds=round(time.time() - t, 1), ac_solves_per_study=float(np.mean([r["solves"] for r in rows])))
        if a.cod:
            json.dump(cal, open(a.cod, "w"), indent=1)
    else:
        cal = json.load(open(a.cod))
    edges, alpha = cal["edges"], cal["alpha"]
    t = time.time(); dec = []
    for r in reqs:
        x = L.capacity(r["bus"], r["kind"], cap)
        g = f"{r['kind']}-t{int(np.searchsorted(edges, x))}"
        dec.append(dict(name=r["name"], dc_mw=round(float(x), 1), alpha=alpha.get(g, 0.0),
                        verdict="certified" if alpha.get(g, 0.0) * x >= r["mw"] else "deferred"))
    screen_ms = (time.time() - t) * 1e3
    deferred = [i for i, d in enumerate(dec) if d["verdict"] == "deferred"]
    t = time.time(); cs = CapacityStudy(E, sorted({reqs[i]["bus"] for i in deferred}) or [0])
    ac = cs.individual([reqs[i] for i in deferred], keep) if deferred else []
    for i, res in zip(deferred, ac):
        dec[i]["ac_capacity_mw"] = round(res["capacity_mw"], 1); dec[i]["fits"] = bool(res["fits"])
    return dict(calibration=dict((k, cal[k]) for k in ("delta", "alpha", "n_rows", "ac_solves_per_study") if k in cal),
                decisions=dec, certified=len(reqs) - len(deferred), deferred=len(deferred), screen_ms=round(screen_ms, 1),
                deferred_ac_solves=int(cs.solves), deferred_ac_seconds=round(time.time() - t, 1))


def _say(msg, t0=[time.time()]):
    """Progress on stderr, so a planner can see a long study is moving (the JSON summary stays on stdout)."""
    print(f"[{time.time() - t0[0]:7.0f} s] {msg}", file=sys.stderr, flush=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--network", required=True)
    ap.add_argument("--con", default=None, help="authorized contingency list (.con or .csv)")
    ap.add_argument("--requests", required=True)
    ap.add_argument("--season", default=None, help="optional: summer_peak, winter_peak or light_load scaling")
    ap.add_argument("--qlim", type=int, default=0, help="1 = enforce generator reactive limits")
    ap.add_argument("--max-k", type=int, default=12, help="largest cluster the exact best subset searches")
    ap.add_argument("--out", default="results/utility_study.json")
    ap.add_argument("--calibrate", type=int, default=0,
                    help="certify-or-defer: run N sampled buses x {gen, load} through full AC and DC and save the calibration")
    ap.add_argument("--cod", default=None, help="certify-or-defer calibration file (written by --calibrate, or to write to)")
    ap.add_argument("--delta", type=float, default=0.05, help="allowed share of overpromised requests (conformal level)")
    a = ap.parse_args(argv)

    t0 = time.time()
    case = load_network(a.network)
    if a.season:
        case = apply_season(case, a.season)
    E = Engine(case, q_limits=bool(a.qlim))
    reqs = read_requests(a.requests, case)
    if a.con:
        cr = read_contingencies(a.con, case)
        conts, names = cr["contingencies"], cr["names"]
        con_note = dict(file=os.path.basename(a.con), read=len(conts), unsupported=cr["unsupported"][:50],
                        n_unsupported=len(cr["unsupported"]), errors=cr["errors"][:50], n_errors=len(cr["errors"]))
    else:
        conts = p1(E.branches); names = [f"P1-{i}" for i in range(len(conts))]
        con_note = dict(file=None, read=len(conts), note="no contingency file given: every non-islanding single branch outage")
    probe = CapacityStudy(E, [reqs[0]["bus"]], share_baseline=True)
    _say(f"network {case['bus'].shape[0]} buses, {len(reqs)} requests, {len(conts)} contingencies read; checking which solve")
    keep, dropped = usable_contingencies(probe, conts)
    _say(f"{len(keep)} contingencies kept, {len(dropped)} dropped (no base solution)")
    con_note.update(kept=len(keep), dropped_no_solution=len(dropped))
    load_s = time.time() - t0
    buses = sorted({r["bus"] for r in reqs})
    cod_out = None
    if a.calibrate or a.cod:
        cod_out = certify_or_defer(a, E, keep, reqs)

    # serial: queue order, full studies, no screen and no shared cache
    _say(f"serial study: {len(reqs)} requests one at a time against {len(keep)} contingencies (the slow, conventional way)")
    t = time.time()
    ser = CapacityStudy(E, buses)
    serial = ser.admit(reqs, keep, order=list(range(len(reqs))))
    serial_s, serial_solves = time.time() - t, ser.solves

    _say(f"serial done: {serial_solves} AC solves in {serial_s:.0f} s; cluster study starting")
    # cluster: the engine
    t = time.time()
    cs = CapacityStudy(E, buses, share_baseline=True, cache_cases=True)
    scr = Screen(cs.dc_rank(reqs, keep))
    ind = cs.individual_screened(reqs, keep, screen=scr)
    best = cs.best_subset(reqs, keep, max_k=a.max_k, screen=scr)
    cluster_s, cluster_solves = time.time() - t, cs.solves

    _say(f"cluster done: {cluster_solves} AC solves in {cluster_s:.0f} s; full AC re-check of both answers")
    # full AC re-check of both answers against every kept authorized contingency, in a fresh study
    fresh = CapacityStudy(E, buses)
    def check(adm):
        x = np.zeros(len(reqs)); x[list(adm)] = 1.0
        return bool(fresh.secure(reqs, x, keep)[0]) if len(adm) else True
    rc = dict(serial=check(serial["admitted"]), cluster=check(best["admitted"]), cases=1 + len(keep))

    mw = lambda adm: float(sum(reqs[i]["mw"] for i in adm))
    num = case["bus_numbers"]
    out = dict(network=os.path.basename(a.network), n_bus=int(case["bus"].shape[0]), n_branch=len(E.branches),
               season=a.season, q_limits=bool(a.qlim), ratings=E.ratings, contingencies=con_note,
               requests=[dict(name=r["name"], bus=num[r["bus"]], mw=r["mw"], kind=r["kind"]) for r in reqs],
               individual=[dict(name=r["name"], capacity_mw=round(i["capacity_mw"], 1), fits=bool(i["fits"]))
                           for r, i in zip(reqs, ind)],
               serial=dict(admitted=[reqs[i]["name"] for i in serial["admitted"]], mw=mw(serial["admitted"]),
                           ac_solves=int(serial_solves), seconds=round(serial_s, 1)),
               cluster=dict(admitted=[reqs[i]["name"] for i in best["admitted"]], mw=mw(best["admitted"]),
                            ac_solves=int(cluster_solves), seconds=round(cluster_s, 1)),
               recheck=rc, load_seconds=round(load_s, 1))
    if cod_out:
        out["certify_or_defer"] = cod_out
    out["speedup"] = dict(ac_solves=round(serial_solves / max(cluster_solves, 1), 2), wall=round(serial_s / max(cluster_s, 1e-9), 2))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(out, open(a.out, "w"), indent=1)
    print(json.dumps({k: out[k] for k in ("network", "contingencies", "serial", "cluster", "recheck", "speedup", "certify_or_defer") if k in out}, indent=1))
    return out


if __name__ == "__main__":
    main()
