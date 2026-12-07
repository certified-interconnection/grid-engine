"""Top-K hybrid screen for breaker and bus-fault outage sets (P1+P2+P4).

The plain DC/LODF screen fails when bus faults and stuck breakers are in the outage set (docs/RESULT_P2P4.md): the
0.95 screen is wrong on 12-28% of approvals and the calibrated global factor collapses to 0. Here the DC screen is only
used to RANK outages. For each request:
  1. DC capacity under every outage separately (milliseconds), keep the K outages with the smallest DC capacity.
  2. Full AC capacity under base case + those K outages only (x_K). Fewer constraints, so x_K >= the true AC capacity y.
  3. Certify-or-defer on x_K: certify if a * x_K >= R, a = split-conformal lower bound of y / x_K (leave one season out).
Compared with: linear DC, 0.95 DC, certify-or-defer on DC (the earlier result), and x_K uncalibrated.
Cost is reported as AC power flows per request (K outages vs every outage).

    GE_MAPS=results/capacity_case118_p2p4.json python bench/topk_screen.py [K=10] [delta=0.05] [draws=5] [max_rows=0]
"""
from __future__ import annotations

import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gridengine import Engine, apply_season, load_case, p1, SEASONS            # noqa: E402
from gridengine.capacity import CapacityStudy, usable_contingencies           # noqa: E402
from gridengine.contingencies import p2, p4_sample                            # noqa: E402
from gridengine.dc import Lodf                                                # noqa: E402
import queue_requests as qr                                                    # noqa: E402

K = int(sys.argv[1]) if len(sys.argv) > 1 else 10
DELTA = float(sys.argv[2]) if len(sys.argv) > 2 else 0.05
DRAWS = int(sys.argv[3]) if len(sys.argv) > 3 else 5
MAXR = int(sys.argv[4]) if len(sys.argv) > 4 else 0
MAPF = os.environ.get("GE_MAPS", "results/capacity_case118_p2p4.json")
GRID = os.environ.get("GE_GRID", "case118")
TRUTH = "P1+P2+P4"


def conformal_lower(ratios, delta):
    r = np.sort(np.asarray(ratios, float)); k = int(np.floor(delta * (len(r) + 1)))
    return 0.0 if k < 1 else float(r[k - 1])


def per_case_dc(L, bus, kind, cap):
    """DC capacity under each case separately (index 0 = base case)."""
    from gridengine.dc import _direction
    v = _direction(L.d, int(bus), kind)
    df = L._incr_post(v[:, None])[:, :, 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        up = np.where(df > 1e-12, (L.lim - L.F0) / df, np.inf)
        dn = np.where(df < -1e-12, (-L.lim - L.F0) / df, np.inf)
    return np.minimum(np.min(np.minimum(up, dn), axis=0), cap)


def rows_for():
    d = json.load(open(MAPF)); cap = float(d["map_cap_mw"])
    base = Engine(load_case(GRID)); out = []
    for s in SEASONS:
        E = Engine(apply_season(base.case, s))
        conts = p1(E.branches) + p2(E.branches) + p4_sample(E.branches, n=200, seed=0)
        keep = usable_contingencies(CapacityStudy(E, [0], share_baseline=True, drop_insecure=True), conts)[0]
        L = Lodf(E.case, keep)
        rows = [r for r in d["map"] if r["season"] == s]
        if MAXR: rows = rows[:MAXR]
        t = time.time(); solves = 0
        for r in rows:
            c = per_case_dc(L, r["bus"], r["kind"], cap)
            x = max(float(c.min()), 0.0)
            order = np.argsort(c[1:])[:K]
            sub = [keep[i] for i in order]
            cs = CapacityStudy(E, [r["bus"]])
            xk = float(cs.capacity([dict(bus=r["bus"], mw=cap, kind=r["kind"])], sub)["mw"])
            solves += cs.solves
            out.append(dict(season=s, bus=r["bus"], kind=r["kind"], x=x, xk=xk, y=float(r[TRUTH]["mw"]), solves=cs.solves))
        print(GRID, s, len(rows), "rows,", len(keep), "outages, AC solves/request", round(solves / max(len(rows), 1), 1),
              "time", round(time.time() - t, 1), "s", flush=True)
    return out, cap, float(base.case["bus"][:, 2].sum()), d


def evaluate(tst, R, f):
    x = np.array([r[f[0]] for r in tst]); y = np.array([r["y"] for r in tst])
    cert = f[1] * x >= R; fail = R > y + 1e-9
    return dict(certified=float(cert.mean()), false_certify_all=float((cert & fail).mean()),
                false_certify_among_certified=float((cert & fail).sum() / max(cert.sum(), 1)), fits_share=float((~fail).mean()))


def main():
    rows, cap, total, d = rows_for()
    rng = np.random.default_rng(0); pool, _ = qr.sizes(); sc = qr.scale(total)
    rr = [dict(r, R=float(min(rng.choice(pool) * sc, cap))) for r in rows for _ in range(DRAWS)]
    folds = {}
    for test in SEASONS:
        cal = [r for r in rr if r["season"] != test]; tst = [r for r in rr if r["season"] == test]
        if not tst: continue
        R = np.array([r["R"] for r in tst])
        a_dc = conformal_lower([r["y"] / r["x"] for r in cal if r["x"] > 0], DELTA)
        a_k = conformal_lower([r["y"] / r["xk"] for r in cal if r["xk"] > 0], DELTA)
        m = dict(linear=evaluate(tst, R, ("x", 1.0)), scaled_095=evaluate(tst, R, ("x", 0.95)),
                 cod_dc=evaluate(tst, R, ("x", a_dc)), topk_raw=evaluate(tst, R, ("xk", 1.0)),
                 topk_cod=evaluate(tst, R, ("xk", a_k)))
        m["cod_dc"]["a"] = a_dc; m["topk_cod"]["a"] = a_k
        folds[test] = m
        print("test", test, {k: (round(v["certified"], 3), round(v["false_certify_among_certified"], 3)) for k, v in m.items()}, flush=True)
    full_solves = d.get("ac_solves_per_request")
    res = dict(grid=GRID, K=K, delta=DELTA, draws=DRAWS, rows=len(rows), cap_mw=cap,
               ac_solves_per_request_topk=float(np.mean([r["solves"] for r in rows])), folds=folds)
    os.makedirs("results", exist_ok=True)
    out = f"results/topk_screen_{GRID}_K{K}.json"
    json.dump(res, open(out, "w"), indent=1); print("wrote", out)


if __name__ == "__main__":
    main()
