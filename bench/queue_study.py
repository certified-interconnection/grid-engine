"""Queue impact study: calibrate on PJM's queue file, validate, run Manual 14H counterfactuals.

Writes results/queue_impact.json and two SVG figures. Every number in RESULT_QUEUE.md comes from that
JSON. Runs in well under 3 minutes on the laptop:

    PYTHONPATH=. python bench/queue_study.py
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gridengine import queue as q  # noqa: E402

OUT = "results/queue_impact.json"
SEEDS_MAIN = 50
SEEDS_FIT = 6
SEEDS_SENS = 20
RATE_YEARS = (2019, 2023)
TOL = dict(completion_pp=3.0, median_rel=0.10)     # stated validation tolerance

SCENARIOS = [
    q.Scenario("baseline"),
    q.Scenario("speed_2x", speedup=2.0),
    q.Scenario("speed_4.3x", speedup=4.3),
    q.Scenario("restudy_25pct_fewer", restudy_reduction=0.25),
    q.Scenario("restudy_50pct_fewer", restudy_reduction=0.50),
    q.Scenario("speculative_10pct_fewer", speculative_reduction=0.10),
    q.Scenario("speculative_25pct_fewer", speculative_reduction=0.25),
    q.Scenario("combined_conservative", speedup=2.0, restudy_reduction=0.25, speculative_reduction=0.10),
    q.Scenario("combined_certified", speedup=4.3, restudy_reduction=0.50, speculative_reduction=0.25),
]
SENS_SCEN = ["baseline", "speed_2x", "speed_4.3x", "restudy_50pct_fewer", "speculative_25pct_fewer",
             "combined_certified"]


def log(msg):
    print(msg, flush=True)


def hist_mean(p, h_in, hazard, seeds, cohorts):
    """Mean over seeds of snapshot-censored cohort statistics of the history replay."""
    acc = []
    for s in range(seeds):
        r = q.simulate_history(p, h_in, hazard, seed=s)
        acc.append(q.cohort_stats(r["event"], r["age"], r["year"], cohorts))
    out = {}
    for key in acc[0]:
        out[key] = {}
        for k in acc[0][key]:
            v = [a[key][k] for a in acc if a[key][k] is not None]
            out[key][k] = float(np.mean(v)) if v else None
            if v and k in ("completion_share", "median_cod_years", "median_withdrawal_years"):
                out[key][k + "_p05"] = float(np.percentile(v, 5))
                out[key][k + "_p95"] = float(np.percentile(v, 95))
    return out


def calibrate(df, hazard):
    """Fit study months and build spread to the 2008-2017 time-to-operation quartiles, then viable share
    to the completion share. Completion share is linear in viable share (viability is drawn
    independently), so it is fitted after the grid at viable_share = 1."""
    h_in = q.history_inputs(df)
    obs = q.observed_stats(df)["2008-2017"]
    tgt = [obs["p25_cod_years"], obs["median_cod_years"], obs["p75_cod_years"]]
    key = f"{q.MATURE[0]}-{q.MATURE[1]}"
    grid = []
    for sm in np.arange(0.0, 26.0, 2.0):
        for sg in [0.4, 0.6, 0.8, 1.0, 1.2, 1.4]:
            p = dict(q.PARAMS, hist_study_months=float(sm), build_sigma=sg, viable_share=1.0)
            st = hist_mean(p, h_in, hazard, SEEDS_FIT, [q.MATURE])[key]
            got = [st["p25_cod_years"], st["median_cod_years"], st["p75_cod_years"]]
            score = float(sum(abs(np.log(g / t)) for g, t in zip(got, tgt)))
            grid.append(dict(hist_study_months=float(sm), build_sigma=sg, p25=got[0], median=got[1],
                             p75=got[2], completion_if_all_viable=st["completion_share"], score=score))
    best = min(grid, key=lambda r: r["score"])
    viable = obs["completion_share"] / best["completion_if_all_viable"]
    return grid, best, float(viable), tgt


def validate(df, p, hazard):
    h_in = q.history_inputs(df)
    obs = q.observed_stats(df)
    sim = hist_mean(p, h_in, hazard, SEEDS_MAIN, q.COHORTS + [q.MATURE])
    rows = {}
    for key in sim:
        o, s = obs[key], sim[key]
        r = dict(n=o["n"])
        for k in ["completion_share", "median_cod_years", "p25_cod_years", "p75_cod_years",
                  "median_withdrawal_years", "withdrawn_share"]:
            r["observed_" + k] = o[k]
            r["simulated_" + k] = s[k]
            for suf in ("_p05", "_p95"):
                if k + suf in s:
                    r["simulated_" + k + suf] = s[k + suf]
        ok_c = abs(100 * (s["completion_share"] - o["completion_share"])) <= TOL["completion_pp"]
        ok_m = (o["median_cod_years"] is not None and s["median_cod_years"] is not None and
                abs(s["median_cod_years"] / o["median_cod_years"] - 1) <= TOL["median_rel"])
        ok_w = (o["median_withdrawal_years"] is not None and
                abs(s["median_withdrawal_years"] / o["median_withdrawal_years"] - 1) <= TOL["median_rel"])
        r["within_tolerance"] = dict(completion=bool(ok_c), median_cod=bool(ok_m), median_withdrawal=bool(ok_w))
        rows[key] = r
    return rows


def recent_regime(df, p, hazard):
    """Study months that reproduce the 2018-2020 cohort's completion share at the snapshot."""
    h_in = q.history_inputs(df)
    target = q.observed_stats(df)["2018-2020"]["completion_share"]
    rows = []
    for sm in np.arange(0.0, 72.0, 3.0):
        st = hist_mean(dict(p, hist_study_months=float(sm)), h_in, hazard, SEEDS_FIT, [(2018, 2020)])["2018-2020"]
        rows.append(dict(hist_study_months=float(sm), completion_share=st["completion_share"],
                         median_withdrawal_years=st["median_withdrawal_years"]))
    best = min(rows, key=lambda r: abs(r["completion_share"] - target))
    return dict(target_completion_share=target, grid=rows, fitted_study_months=best["hist_study_months"],
                fitted_completion_share=best["completion_share"])


def run_all(p, rate, pool, hazard, seeds, names=None):
    out = {}
    for sc in SCENARIOS:
        if names and sc.name not in names:
            continue
        out[sc.name] = q.run_seeds(p, rate, pool, hazard, sc, seeds=seeds)
    return out


def headline(res):
    base = res["baseline"]
    out = {}
    for name, r in res.items():
        h = {}
        for k in ["median_cod_years", "median_ia_years", "completion_share", "mw_per_year",
                  "cycle_period_months", "restudies_per_cycle", "median_withdrawal_years"]:
            h[k] = r[k]
        if name != "baseline":
            h["change_median_cod_pct"] = q.paired_change(base, r, "median_cod_years")
            h["change_median_ia_pct"] = q.paired_change(base, r, "median_ia_years")
            h["change_completion_pp"] = q.paired_change(base, r, "completion_share", rel=False)
            h["change_mw_per_year_pct"] = q.paired_change(base, r, "mw_per_year")
        out[name] = h
    return out


def sensitivity(p, rate, rate_alt, pool, hazard):
    variants = [
        ("analysis_share", 0.25), ("analysis_share", 1.0),
        ("restudy_analysis_share", 0.5), ("restudy_analysis_share", 1.0),
        ("p_restudy", 0.0), ("p_restudy", 1.0),
        ("restudy_days", 75.0),
        ("build_median_months", 21.0), ("build_median_months", 31.0),
        ("build_sigma", max(0.2, p["build_sigma"] - 0.2)), ("build_sigma", p["build_sigma"] + 0.2),
        ("viable_share", p["viable_share"] * 0.8), ("viable_share", min(1.0, p["viable_share"] * 1.2)),
        ("hazard_scale", 0.8), ("hazard_scale", 1.2),
        ("application_review_days", 180.0),
        ("deadline_notice_days", 365.0),
        ("phase_days_x1.5", 1.5),
        ("arrival_rate_2008_2017", rate_alt),
    ]
    rows = []
    for key, val in variants:
        pp, rr = dict(p), rate
        if key == "phase_days_x1.5":
            for k in ("phase1_days", "phase2_days", "phase3_days"):
                pp[k] = p[k] * val
        elif key == "arrival_rate_2008_2017":
            rr = val
        else:
            pp[key] = val
        res = run_all(pp, rr, pool, hazard, SEEDS_SENS, SENS_SCEN)
        hd = headline(res)
        row = dict(parameter=key, value=val, base_value=p.get(key, rate if "rate" in key else 1.0),
                   baseline_median_cod_years=hd["baseline"]["median_cod_years"]["mean"],
                   baseline_completion_share=hd["baseline"]["completion_share"]["mean"],
                   baseline_mw_per_year=hd["baseline"]["mw_per_year"]["mean"])
        for n in SENS_SCEN[1:]:
            row[n] = dict(median_cod_pct=hd[n]["change_median_cod_pct"]["mean"],
                          completion_pp=hd[n]["change_completion_pp"]["mean"],
                          mw_per_year_pct=hd[n]["change_mw_per_year_pct"]["mean"])
        rows.append(row)
        log(f"  sens {key}={val}: base COD {row['baseline_median_cod_years']:.2f} "
            f"cert COD {row['combined_certified']['median_cod_pct']:+.1f}%")
    return rows


def figures(df, hazard, p, val, head):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family": "monospace", "svg.fonttype": "none", "axes.facecolor": "none",
                         "figure.facecolor": "none", "savefig.transparent": True})
    # Figure 1: observed vs simulated time to operation, 2008-2017 cohorts (snapshot-censored)
    h_in = q.history_inputs(df)
    sel = (df.submitted_year >= q.MATURE[0]) & (df.submitted_year <= q.MATURE[1]) & (df.event == "service")
    obs = np.sort(df[sel].age_months.values / 12)
    r = q.simulate_history(p, h_in, hazard, seed=0)
    m = (r["year"] >= q.MATURE[0]) & (r["year"] <= q.MATURE[1]) & (r["event"] == "service")
    sim = np.sort(r["age"][m] / 12)
    fig, ax = plt.subplots(1, 2, figsize=(10, 4))
    ax[0].plot(obs, np.arange(1, len(obs) + 1) / len(obs), "k-", lw=1, label="PJM observed")
    ax[0].plot(sim, np.arange(1, len(sim) + 1) / len(sim), "k--", lw=1, label="model, seed 0")
    ax[0].set_xlabel("years from request to operation")
    ax[0].set_ylabel("cumulative share of served requests")
    ax[0].set_title("2008-2017 cohorts")
    ax[0].legend(frameon=False)
    keys = [k for k in val if k != "2008-2017"]
    x = np.arange(len(keys))
    ax[1].plot(x, [val[k]["observed_completion_share"] for k in keys], "kx-", lw=1, label="observed")
    ax[1].plot(x, [val[k]["simulated_completion_share"] for k in keys], "kx--", lw=1, label="model")
    ax[1].set_xticks(x, keys)
    ax[1].set_ylabel("completion share at 2026-11-24")
    ax[1].legend(frameon=False)
    for a in ax:
        a.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig("results/queue_calibration.svg")
    plt.close(fig)
    # Figure 2: change in median time to operation per counterfactual, p05-p95 over seeds
    names = [n for n in head if n != "baseline"]
    mean = [head[n]["change_median_cod_pct"]["mean"] for n in names]
    lo = [mean[i] - head[n]["change_median_cod_pct"]["p05"] for i, n in enumerate(names)]
    hi = [head[n]["change_median_cod_pct"]["p95"] - mean[i] for i, n in enumerate(names)]
    fig, ax = plt.subplots(figsize=(10, 4))
    ax.bar(np.arange(len(names)), mean, fill=False, hatch="///", edgecolor="k", lw=1)
    ax.errorbar(np.arange(len(names)), mean, yerr=[lo, hi], fmt="x", color="k", capsize=3, lw=1)
    ax.axhline(0, color="k", lw=0.8)
    ax.set_xticks(np.arange(len(names)), names, rotation=30, ha="right")
    ax.set_ylabel("median request-to-operation change (%)")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig("results/queue_impact.svg")
    plt.close(fig)


def main():
    df = q.load_requests()
    hazard, raw, atrisk, events, last = q.fit_hazard(df)
    log(f"hazard fitted to month {last} (>=30 at risk), carried forward after")

    grid, best, viable, tgt = calibrate(df, hazard)
    p = dict(q.PARAMS, hist_study_months=best["hist_study_months"], build_sigma=best["build_sigma"],
             viable_share=viable)
    log(f"calibrated: study {best['hist_study_months']} mo, sigma {best['build_sigma']}, viable {viable:.3f}; "
        f"COD quartiles sim {best['p25']:.2f}/{best['median']:.2f}/{best['p75']:.2f} vs obs "
        f"{tgt[0]:.2f}/{tgt[1]:.2f}/{tgt[2]:.2f}")
    val = validate(df, p, hazard)
    for k, v in val.items():
        log(f"  {k}: completion {v['observed_completion_share']:.3f} obs vs {v['simulated_completion_share']:.3f} sim; "
            f"wd {v['observed_median_withdrawal_years']} vs {v['simulated_median_withdrawal_years']}; "
            f"ok {v['within_tolerance']}")
    recent = recent_regime(df, p, hazard)
    log(f"2018-2020 regime: study months {recent['fitted_study_months']} reproduce completion "
        f"{recent['target_completion_share']:.3f}")

    sub = df[(df.submitted_year >= RATE_YEARS[0]) & (df.submitted_year <= RATE_YEARS[1])]
    rate = float(len(sub) / (RATE_YEARS[1] - RATE_YEARS[0] + 1))
    pool = sub.mw.dropna().values
    alt = df[(df.submitted_year >= 2008) & (df.submitted_year <= 2017)]
    rate_alt = float(len(alt) / 10)
    svc = df[df.event == "service"]
    mw_obs = {int(y): float(svc[svc.in_service.dt.year == y].mw.sum()) for y in range(2015, 2026)}
    log(f"observed MW reaching service per year 2015-2025: {mw_obs}")
    log(f"forward arrivals {rate:.1f}/yr (2019-2023); alt {rate_alt:.1f}/yr (2008-2017)")

    res = run_all(p, rate, pool, hazard, SEEDS_MAIN)
    head = headline(res)
    for n, h in head.items():
        c = h.get("change_median_cod_pct", {"mean": 0})["mean"]
        log(f"  {n:26s} COD {h['median_cod_years']['mean']:.2f} y ({c:+.1f}%) IA {h['median_ia_years']['mean']:.2f} y "
            f"compl {h['completion_share']['mean']:.3f} MW/yr {h['mw_per_year']['mean']:.0f} "
            f"cycle {h['cycle_period_months']['mean']:.1f} mo")
    log("sensitivity")
    sens = sensitivity(p, rate, rate_alt, pool, hazard)

    out = dict(
        case="pjm_queue_impact",
        model_note=("Calibrated discrete-event model of PJM's interconnection queue. This is a model, "
                    "not a measurement. Sources and assumptions: data/queue/sources.csv, docs/QUEUE_MODEL.md."),
        inputs=dict(queue_file=q.CSV, snapshot=q.SNAPSHOT, source_url=q.QUEUE_URL,
                    timelines="results/timelines_pjm.json"),
        seeds=dict(main=SEEDS_MAIN, fit=SEEDS_FIT, sensitivity=SEEDS_SENS),
        tolerance=TOL,
        params=p,
        arrivals=dict(rate_per_year=rate, years=list(RATE_YEARS), rate_alt_2008_2017=rate_alt,
                      mw_pool_n=int(len(pool)), mw_pool_median=float(np.median(pool)),
                      mw_pool_mean=float(np.mean(pool))),
        hazard=dict(monthly=[round(float(x), 5) for x in hazard[:240]], fitted_to_month=last,
                    smoothed_months=q.SMOOTH_MONTHS, fit_cohorts=list(q.MATURE),
                    atrisk=[int(x) for x in atrisk[:240]], events=[int(x) for x in events[:240]],
                    survival_12=float(np.prod(1 - hazard[:12])), survival_36=float(np.prod(1 - hazard[:36])),
                    survival_60=float(np.prod(1 - hazard[:60]))),
        observed=q.observed_stats(df),
        observed_mw_in_service_per_year=mw_obs,
        calibration=dict(targets_cod_quartiles_2008_2017=tgt, grid=grid, best=best, viable_share=viable),
        validation=val,
        recent_regime_2018_2020=recent,
        scenarios={k: {kk: vv for kk, vv in v.items() if kk != "per_seed"} for k, v in res.items()},
        headline=head,
        sensitivity=sens,
    )
    os.makedirs("results", exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
    figures(df, hazard, p, val, head)
    log(f"wrote {OUT}, results/queue_calibration.svg, results/queue_impact.svg")


if __name__ == "__main__":
    main()
