"""Two-minute live demo: a queue of interconnection requests goes in, each one comes out certified or deferred.

    python bench/demo.py [--n 12] [--seed 1] [--delta 0.05] [--live-ac 1]

What it does, on IEEE 118 in the summer peak season:
  1. Calibrate. The screen's factor `a` is the split-conformal lower bound of (AC capacity / DC capacity) at level delta,
     computed from the AC capacity map of the OTHER two seasons (winter peak, light load). The test season is never
     seen, which is exactly how a new queue cycle looks to a planner.
  2. Screen. Each request gets its DC capacity x in milliseconds; it is certified if a * x >= its MW, else deferred.
  3. Study. Deferred requests go to the full AC capacity study (every single-line outage), run live.
  4. Check. Certified requests are checked against the full AC answer too, so the audience can see whether any
     certificate was wrong. With --live-ac 0 the certified ones are checked against the precomputed AC map instead.
Request sizes come from PJM's public queue, scaled to the grid. Writes results/demo_queue.csv and results/demo.html.
Public test grid only; the guarantee is statistical (at most about delta of certified requests wrong on average)."""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gridengine import Engine, apply_season, load_case, p1                     # noqa: E402
from gridengine.capacity import CapacityStudy, usable_contingencies           # noqa: E402
from gridengine.dc import Lodf                                                # noqa: E402
import queue_requests as qr                                                    # noqa: E402

MAP = "results/capacity_case118.json"
TEST, CAL = "summer_peak", ("winter_peak", "light_load")


def conformal_lower(ratios, delta):
    r = np.sort(np.asarray(ratios, float)); k = int(np.floor(delta * (len(r) + 1)))
    return 0.0 if k < 1 else float(r[k - 1])


def season_engine(base, s):
    E = Engine(apply_season(base.case, s))
    keep = usable_contingencies(CapacityStudy(E, [0], share_baseline=True), p1(E.branches))[0]
    return E, keep, Lodf(E.case, keep)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--n", type=int, default=12); ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--delta", type=float, default=0.05); ap.add_argument("--live-ac", type=int, default=1)
    a = ap.parse_args(argv)
    m = json.load(open(MAP)); cap = float(m["map_cap_mw"])
    truth = {(r["season"], r["bus"], r["kind"]): float(r["P1"]["mw"]) for r in m["map"]}
    base = Engine(load_case("case118"))

    print("1. Calibrating on", " and ".join(CAL), "(the test season is never seen)...", flush=True)
    ratios = []
    for s in CAL:
        _, _, L = season_engine(base, s)
        for (ss, b, k), y in truth.items():
            if ss != s: continue
            x = L.capacity(b, k, cap)
            if x > 0: ratios.append(y / x)
    alpha = conformal_lower(ratios, a.delta)
    print(f"   {len(ratios)} calibration studies, factor a = {alpha:.3f} at delta = {a.delta}", flush=True)

    E, keep, L = season_engine(base, TEST)
    rng = np.random.default_rng(a.seed); pool, _ = qr.sizes(); sc = qr.scale(float(base.case["bus"][:, 2].sum()))
    nb = E.case["bus"].shape[0]; busnum = E.case["bus"][:, 0].astype(int)
    reqs = []
    for i in range(a.n):
        b = int(rng.integers(nb)); kind = "gen" if rng.random() < 0.7 else "load"
        reqs.append(dict(name=f"Q{i + 1:02d}", bus=b, mw=float(round(min(rng.choice(pool) * sc, cap), 1)), kind=kind))
    os.makedirs("results", exist_ok=True)
    with open("results/demo_queue.csv", "w", newline="") as fh:
        w = csv.writer(fh); w.writerow(["name", "bus", "mw", "kind"])
        for r in reqs: w.writerow([r["name"], int(busnum[r["bus"]]), r["mw"], r["kind"]])

    print(f"2. Screening {len(reqs)} requests (summer peak, {len(keep)} outages)...", flush=True)
    t = time.time()
    for r in reqs:
        r["dc"] = float(L.capacity(r["bus"], r["kind"], cap)); r["certified"] = alpha * r["dc"] >= r["mw"]
    screen_ms = (time.time() - t) * 1e3
    nc = sum(r["certified"] for r in reqs)
    print(f"   {nc} certified, {len(reqs) - nc} deferred, in {screen_ms:.0f} ms", flush=True)

    print("3. Full AC study for every request (deferred ones need it; certified ones are checked)...", flush=True)
    t = time.time(); solves = 0
    for r in reqs:
        if a.live_ac or not r["certified"]:
            cs = CapacityStudy(E, [r["bus"]]); res = cs.individual([dict(bus=r["bus"], mw=r["mw"], kind=r["kind"])], keep)[0]
            r["ac"] = float(res["capacity_mw"]); solves += cs.solves; r["source"] = "live"
        else:
            r["ac"] = truth[(TEST, r["bus"], r["kind"])]; r["source"] = "map"
        r["fits"] = r["mw"] <= r["ac"] + 1e-6
    ac_s = time.time() - t
    wrong = [r for r in reqs if r["certified"] and not r["fits"]]
    print(f"   {solves} AC power flows in {ac_s:.1f} s. Wrongly certified: {len(wrong)}", flush=True)

    rows = "".join(
        f"<tr><td>{r['name']}</td><td>{busnum[r['bus']]}</td><td>{r['kind']}</td><td>{r['mw']:.0f}</td><td>{r['dc']:.0f}</td>"
        f"<td class={'c' if r['certified'] else 'd'}>{'certified' if r['certified'] else 'deferred'}</td>"
        f"<td>{r['ac']:.0f}</td><td>{'fits' if r['fits'] else 'does not fit'}</td>"
        f"<td>{'<b>wrong</b>' if r['certified'] and not r['fits'] else ('right' if r['certified'] else 'studied')}</td></tr>" for r in reqs)
    page = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Certify or defer, live demo</title><style>
body{{font-family:Helvetica,Arial,sans-serif;max-width:980px;margin:30px auto;color:#111}} table{{border-collapse:collapse;width:100%}}
td,th{{border-bottom:1px solid #ddd;padding:6px 8px;text-align:right}} th{{text-align:right;border-bottom:2px solid #111}}
td:nth-child(1),th:nth-child(1),td:nth-child(3),th:nth-child(3){{text-align:left}} .c{{color:#2e8b3a;font-weight:bold}} .d{{color:#2f4fb5;font-weight:bold}}
.k{{display:flex;gap:28px;margin:18px 0}} .k div{{font-size:13px;color:#444}} .k b{{display:block;font-size:26px;color:#111}}</style></head><body>
<h1>Certify or defer, on a queue it has never seen</h1>
<p>IEEE 118 test grid, summer peak, every single-line outage ({len(keep)}). The factor a = {alpha:.3f} was calibrated on winter
peak and light load only (delta = {a.delta}). Request sizes are drawn from PJM's public queue, scaled to the grid.</p>
<div class="k"><div><b>{nc} of {len(reqs)}</b>certified with no AC study</div><div><b>{screen_ms:.0f} ms</b>to screen the whole queue</div>
<div><b>{len(wrong)}</b>certified requests that did not fit</div><div><b>{ac_s:.0f} s</b>of full AC study ({solves} power flows)</div></div>
<table><tr><th>Request</th><th>Bus</th><th>Kind</th><th>MW asked</th><th>DC capacity</th><th>Screen</th><th>AC capacity</th><th>Truth</th><th>Verdict</th></tr>{rows}</table>
<p style="color:#555;font-size:13px">The guarantee is statistical: with calibration and new requests exchangeable, at most about delta of
requests are wrongly certified on average. Public test grid only. Code: github.com/certified-interconnection/grid-engine</p></body></html>"""
    open("results/demo.html", "w", encoding="utf-8").write(page)
    print("Wrote results/demo.html and results/demo_queue.csv")


if __name__ == "__main__":
    main()
