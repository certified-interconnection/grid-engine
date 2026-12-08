"""PJM study reports vs the engine, project by project, on a comparable grid.

For the 11 parsed PJM study reports that list thermal overloads (data/pjm_reports/extract.csv), take the project's MW
from PJM's queue file, scale it to the synthetic 2,000-bus Texas grid by system load (bench/queue_requests.scale),
place it at N sampled buses, and run the full AC contingency analysis (every non-islanding single-branch outage). Count
the distinct facilities the request overloads, two ways:
  any        loading > 100% in some outage and higher than without the request (what the engine charges today)
  dfax5      as `any`, but only where the request adds at least 5% of its MW to that facility's flow, the PJM-style
             distribution-factor cutoff for assigning an overload to a project
and compare with the number of overloaded facilities in the PJM report. Different grids, so this is a check on scale
and shape, not a match claim.

    python bench/pjm_compare.py [n_buses=25] [seed=0]   ->  results/pjm_compare.json
"""
from __future__ import annotations

import csv
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gridengine import Engine, apply_season, load_case, p1                    # noqa: E402
from gridengine.capacity import CapacityStudy, usable_contingencies          # noqa: E402
import gridengine.engine as ge                                                # noqa: E402
import queue_requests as qr                                                   # noqa: E402

NB = int(sys.argv[1]) if len(sys.argv) > 1 else 25
SEED = int(sys.argv[2]) if len(sys.argv) > 2 else 0

_orig = ge.Engine._summarize


def _summ(self, out, single, failed=None):
    d = _orig(self, out, single, failed)
    L = np.nan_to_num(out["generic_branch"]["loading"], nan=0.0)
    d["L"] = L[None, :] if single else L
    return d


ge.Engine._summarize = _summ


def main():
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    q = {r["project"]: r for r in csv.DictReader(open(os.path.join(here, "data/pjm_generation_requests.csv"), encoding="utf-8", errors="ignore"))}
    rep = [r for r in csv.DictReader(open(os.path.join(here, "data/pjm_reports/extract.csv"), encoding="utf-8"))
           if int(r["n_overloaded_facilities"] or 0) > 0]
    base = load_case(os.environ.get("GE_GRID", "case_ACTIVSg2000")); case = apply_season(base, "summer_peak"); E = Engine(case)
    conts = p1(E.branches)
    keep = usable_contingencies(CapacityStudy(E, [0], share_baseline=True, drop_insecure=True), conts)[0]
    allc = [()] + list(keep)
    sc = qr.scale(float(base["bus"][:, 2].sum()))
    rng = np.random.default_rng(SEED); nb = case["bus"].shape[0]
    buses = sorted(int(b) for b in rng.choice(nb, size=NB, replace=False))
    print("outages", len(keep), "buses", NB, "scale", round(sc, 3), flush=True)
    cs0 = CapacityStudy(E, buses, share_baseline=True)
    z = cs0._baseline(allc)
    Lz = z["L"]
    rate = np.asarray(case["branch"][:, 5], float)
    rate = np.where(rate > 0, rate, np.inf)
    if Lz.shape[1] != len(rate):
        print("branch count mismatch", Lz.shape, len(rate)); rate = np.full(Lz.shape[1], np.inf)
    out = []
    for r in rep:
        proj = q.get(r["project"])
        if not proj: continue
        mw = float(proj["mw"]) * sc; rows = []
        t = time.time()
        for b in buses:
            cs = CapacityStudy(E, [b], share_baseline=True)
            res = cs._evaluate([dict(bus=b, mw=mw, kind="gen")], np.ones(1), allc)
            L = res["L"]; conv = res["converged"] & z["converged"]
            worse = (L > 1.0 + 1e-9) & (L > Lz + 1e-4) & conv[:, None]
            dflow = (L - Lz) * np.where(np.isfinite(rate), rate, 0.0)[None, :]
            df5 = worse & (np.abs(dflow) >= 0.05 * mw)
            rows.append(dict(bus=b, any=int(worse.any(axis=0).sum()), dfax5=int(df5.any(axis=0).sum()),
                             max_loading=float(np.where(conv[:, None], L, 0).max()), diverged=int((~res["converged"] & z["converged"]).sum())))
        a = np.array([x["any"] for x in rows]); d = np.array([x["dfax5"] for x in rows])
        rec = dict(project=r["project"], doc_type=r["doc_type"], fuel=r["fuel"], pjm_mw=float(proj["mw"]), engine_mw=round(mw, 1),
                   pjm_overloaded_facilities=int(r["n_overloaded_facilities"]), pjm_status=proj["status"],
                   engine_any=dict(median=float(np.median(a)), q25=float(np.percentile(a, 25)), q75=float(np.percentile(a, 75)), share_zero=float((a == 0).mean())),
                   engine_dfax5=dict(median=float(np.median(d)), q25=float(np.percentile(d, 25)), q75=float(np.percentile(d, 75)), share_zero=float((d == 0).mean())),
                   rows=rows)
        out.append(rec)
        print(r["project"], proj["mw"], "->", round(mw), "MW | PJM", rec["pjm_overloaded_facilities"], "| engine any median", rec["engine_any"]["median"],
              "dfax5 median", rec["engine_dfax5"]["median"], round(time.time() - t), "s", flush=True)
    os.makedirs("results", exist_ok=True)
    json.dump(dict(grid=os.environ.get("GE_GRID", "case_ACTIVSg2000"), season="summer_peak", outages=len(keep), buses=buses, scale=sc, projects=out),
              open("results/pjm_compare.json", "w"), indent=1)
    print("wrote results/pjm_compare.json")


if __name__ == "__main__":
    main()
