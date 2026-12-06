"""Calibrated discrete-event model of PJM's interconnection queue.

This is a MODEL, not a measurement. Every parameter comes either from PJM's own queue file
(`pjm_generation_requests.csv`, the cleaned public PlanningQueues.xml), from a public source recorded
in `data/queue/sources.csv`, or is marked there as an ASSUMPTION and swept in the sensitivity table.
docs/QUEUE_MODEL.md states every assumption.

Two simulators share one set of request-level mechanics.

* `simulate_history` replays the real 2008-2023 queue windows (letters U to AI): each request keeps its
  observed submission date, queue letter, window close date and MW. One study duration, the build-time
  spread and a latent viable share are calibrated on the mature 2008-2017 cohorts, and the result is
  compared with PJM's observed statistics at the 2026-11-24 snapshot.
* `simulate_cycles` runs the Manual 14H cycle process forward: application deadline, application
  review, Phase I, Decision Point I, Phase II, DP II, Phase III, DP III, Final Agreement Negotiation,
  with the Manual's sequencing rules (Phase II of a cycle waits for DP III of the previous cycle, Phase
  III waits for its Final Agreement phase, the next deadline is posted 180 days after Phase II starts).
  The counterfactuals act here.

Request mechanics (both simulators)
  * Withdrawal: a monthly hazard by age, fitted on the 2008-2017 cohorts (served requests leave the risk
    set), last estimated rate carried forward. Drawn once per request as a competing risk.
  * Viability: a latent share of requests can reach operation at all; the rest leave only by withdrawal.
    The queue file cannot separate "never going to be built" from "lost to delay", so this one share is
    calibrated to the observed completion share.
  * Build: interconnection agreement to operation, lognormal; median from LBNL Queued Up 2026.
  A viable request reaches operation if its withdrawal age is later than its operation date.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

CSV = r"C:/Users/sehaj/certinter/pjm-queue-data/data/pjm_generation_requests.csv"
SNAPSHOT = "2026-11-24"
QUEUE_URL = "https://www.pjm.com/planning/services-requests/interconnection-queues.aspx"
DAYS_PER_MONTH = 30.4375
MAX_MONTH = 480
SMOOTH_MONTHS = 3
MATURE = (2008, 2017)        # cohorts whose outcomes are mostly resolved by the snapshot
HIST = (2008, 2023)          # queue letters U .. AI (annual windows)
COHORTS = [(2008, 2012), (2013, 2017), (2018, 2020), (2021, 2023)]

PARAMS = dict(
    # Manual 14H rev 07 phase lengths (days), see data/queue/sources.csv
    application_review_days=90.0,
    phase1_days=120.0,
    phase2_days=180.0,
    phase3_days=180.0,
    decision_point_days=30.0,
    final_agreement_days=60.0,
    deadline_notice_days=180.0,     # next deadline posted at Phase II start, >= 180 days ahead
    # FERC Order 2023 restudy length (days)
    restudy_days=150.0,
    # LBNL Queued Up 2026: median IA to COD 21 months (2008) to 31 months (2025); midpoint
    build_median_months=26.0,
    # ASSUMPTIONS (swept in the sensitivity table)
    analysis_share=0.5,             # share of a study phase that is power flow / contingency analysis
    restudy_analysis_share=0.8,     # share of a restudy that is analysis
    p_restudy=0.5,                  # chance a retool phase overruns by one restudy after DP withdrawals
    hazard_scale=1.0,
    # CALIBRATED on 2008-2017 (set by bench/queue_study.py)
    hist_study_months=12.0,
    build_sigma=0.6,
    viable_share=0.5,
)


# --------------------------------------------------------------------------------------------- data
def load_requests(path=CSV):
    """Queue file with parsed dates, one outcome per request, queue letter and window close."""
    df = pd.read_csv(path)
    for c in ("submitted", "withdrawn", "in_service"):
        df[c] = pd.to_datetime(df[c], format="%m/%d/%Y", errors="coerce")
    sub = df.submitted
    svc = df.in_service.notna() & (df.status != "Withdrawn")
    wd = df.withdrawn.notna() & ~svc
    df["event"] = np.where(svc, "service", np.where(wd, "withdraw", "censor"))
    end = np.where(svc, (df.in_service - sub).dt.days,
                   np.where(wd, (df.withdrawn - sub).dt.days,
                            (pd.Timestamp(SNAPSHOT) - sub).dt.days))
    df["age_months"] = np.asarray(end, dtype=float) / DAYS_PER_MONTH
    bad = df.event.isin(["service", "withdraw"]) & (df.age_months < 0)
    df.loc[bad, "event"] = "drop"
    df["fuel_class"] = df.fuel_class.fillna("unknown")
    df["submitted_year"] = sub.dt.year
    df["letter"] = df.window.astype(str).str.replace(r"\d+$", "", regex=True)
    df = df[(df.event != "drop") & sub.notna()].copy()
    df["window_close"] = df.groupby("letter").submitted.transform("max")
    return df


def to_month(ts):
    """Calendar time in months on one clock (year*12 + fractional month)."""
    ts = pd.to_datetime(ts)
    return (ts.dt.year * 12 + ts.dt.month - 1 + (ts.dt.day - 1) / DAYS_PER_MONTH).astype(float).values \
        if hasattr(ts, "dt") else ts.year * 12 + ts.month - 1 + (ts.day - 1) / DAYS_PER_MONTH


SNAP_MONTH = to_month(pd.Timestamp(SNAPSHOT))


def fit_hazard(df, years=MATURE, max_month=MAX_MONTH, smooth=SMOOTH_MONTHS):
    """Monthly withdrawal hazard from cohorts whose outcomes are mostly observed.

    h[a] = withdrawals in [a, a+1) / requests at risk at a; served and still-active requests leave the
    risk set at their service or snapshot age. Past the last month with at least 30 at risk the last
    estimated rate is carried forward.
    """
    d = df[(df.submitted_year >= years[0]) & (df.submitted_year <= years[1])]
    age = d.age_months.values
    is_wd = (d.event == "withdraw").values
    atrisk = np.array([(age >= a).sum() for a in range(max_month)], dtype=float)
    events = np.array([(is_wd & (age >= a) & (age < a + 1)).sum() for a in range(max_month)], dtype=float)
    raw = np.divide(events, atrisk, out=np.zeros_like(events), where=atrisk > 0)
    if smooth and smooth > 1:
        pad = smooth // 2
        padded = np.concatenate([raw[:1]] * pad + [raw] + [raw[-1:]] * pad)
        h = np.convolve(padded, np.ones(smooth) / smooth, mode="valid")
    else:
        h = raw.copy()
    ok = np.flatnonzero(atrisk >= 30)
    last = int(ok.max()) if len(ok) else 0
    h[last + 1:] = h[last]
    return np.clip(h, 1e-6, 0.5), raw, atrisk, events, last


def _pct(v, q):
    return float(np.percentile(v, q)) if len(v) else None


def cohort_stats(event, age_months, year, cohorts=COHORTS):
    """Completion share, time to operation and to withdrawal per cohort, as seen at the snapshot."""
    out = {}
    for lo, hi in cohorts:
        sel = (year >= lo) & (year <= hi)
        s = sel & (event == "service")
        w = sel & (event == "withdraw")
        n = int(sel.sum())
        out[f"{lo}-{hi}"] = dict(
            n=n, n_service=int(s.sum()), n_withdraw=int(w.sum()),
            completion_share=float(s.sum() / n) if n else None,
            withdrawn_share=float(w.sum() / n) if n else None,
            median_cod_years=_pct(age_months[s] / 12, 50),
            p25_cod_years=_pct(age_months[s] / 12, 25),
            p75_cod_years=_pct(age_months[s] / 12, 75),
            median_withdrawal_years=_pct(age_months[w] / 12, 50),
        )
    return out


def observed_stats(df):
    d = df[(df.submitted_year >= HIST[0]) & (df.submitted_year <= HIST[1])]
    ev, age, yr = d.event.values, d.age_months.values, d.submitted_year.values
    return cohort_stats(ev, age, yr, COHORTS + [MATURE])


# -------------------------------------------------------------------------------------- mechanics
def draw_withdrawal_age(hazard, rng, n):
    """Inverse-CDF draw of the withdrawal age in months; inf = no withdrawal within MAX_MONTH."""
    surv = np.cumprod(1.0 - np.clip(hazard, 0, 1))
    u = rng.random(n)
    idx = np.searchsorted(-surv, -u, side="left")   # first month whose survival falls below u
    age = idx.astype(float) + rng.random(n)         # spread within the month
    age[idx >= len(surv)] = np.inf
    return age


def draw_build(p, rng, n):
    return rng.lognormal(np.log(p["build_median_months"]), p["build_sigma"], n)


# ------------------------------------------------------------------------------- history replay
def history_inputs(df):
    d = df[(df.submitted_year >= HIST[0]) & (df.submitted_year <= HIST[1])]
    return dict(arrival=to_month(d.submitted), close=to_month(d.window_close),
                year=d.submitted_year.values, mw=d.mw.fillna(0).values)


def simulate_history(p, h_in, hazard, seed=0):
    """Replay the observed windows with one study duration. Returns snapshot-censored outcomes."""
    rng = np.random.default_rng(seed)
    n = len(h_in["arrival"])
    viable = rng.random(n) < p["viable_share"]
    wd_age = draw_withdrawal_age(hazard * p["hazard_scale"], rng, n)
    t_cod = h_in["close"] + p["hist_study_months"] + draw_build(p, rng, n)
    t_wd = h_in["arrival"] + wd_age
    serve = viable & (t_wd > t_cod)
    t_event = np.where(serve, t_cod, t_wd)
    event = np.where(t_event > SNAP_MONTH, "censor", np.where(serve, "service", "withdraw"))
    age = np.minimum(t_event, SNAP_MONTH) - h_in["arrival"]
    return dict(event=event, age=age, year=h_in["year"], serve_eventually=serve)


# --------------------------------------------------------------------------- Manual 14H cycles
@dataclass
class Scenario:
    name: str
    speedup: float = 1.0                # factor on the analysis share of study and restudy time
    restudy_reduction: float = 0.0      # fraction fewer restudy overruns
    speculative_reduction: float = 0.0  # fraction of non-viable entries that never enter


def _compress(days, speedup, share):
    return days * ((1.0 - share) + share / speedup)


def simulate_cycles(p, rate_per_year, mw_pool, hazard, scen, seed=0, arrive_years=40.0):
    """Run the Manual 14H cycle process forward from an empty queue at t = 0 (months)."""
    rng = np.random.default_rng(seed)
    rng_cycle = np.random.default_rng([seed, 1])   # restudy draws on their own stream
    T = arrive_years * 12
    n0 = rng.poisson(rate_per_year * arrive_years)
    arrival = np.sort(rng.random(n0) * T)
    # every per-request draw is made before any scenario filter, so scenarios share random numbers
    viable = rng.random(n0) < p["viable_share"]
    u_spec = rng.random(n0)
    mw = rng.choice(mw_pool, size=n0, replace=True)
    wd_age = draw_withdrawal_age(hazard * p["hazard_scale"], rng, n0)
    build = draw_build(p, rng, n0)
    keep = viable | (u_spec >= scen.speculative_reduction)
    arrival, viable, mw, wd_age, build = (x[keep] for x in (arrival, viable, mw, wd_age, build))
    n = len(arrival)
    t_wd = arrival + wd_age

    m = 1.0 / DAYS_PER_MONTH
    s, a = scen.speedup, p["analysis_share"]
    AR = p["application_review_days"] * m
    P1 = _compress(p["phase1_days"], s, a) * m
    P2 = _compress(p["phase2_days"], s, a) * m
    P3 = _compress(p["phase3_days"], s, a) * m
    DP = p["decision_point_days"] * m
    FA = p["final_agreement_days"] * m
    RS = _compress(p["restudy_days"], s, p["restudy_analysis_share"]) * m
    p_over = p["p_restudy"] * (1.0 - scen.restudy_reduction)
    notice = p["deadline_notice_days"] * m

    t_ia = np.full(n, np.inf)
    cycles = []
    deadline, prev_dp3, prev_fa, prev_deadline = 6.0, -np.inf, -np.inf, -np.inf
    while prev_deadline < T:
        lo = np.searchsorted(arrival, prev_deadline, side="right")
        hi = np.searchsorted(arrival, deadline, side="right")
        mem = np.arange(lo, hi)
        p1_end = deadline + AR + P1
        dp1_end = p1_end + DP
        # retool overruns: only if someone in the cycle withdrew during the preceding phase and DP
        def overrun(t0, t1):
            gone = np.any((t_wd[mem] > t0) & (t_wd[mem] <= t1)) if len(mem) else False
            return RS if (gone and rng_cycle.random() < p_over) else 0.0
        p2_start = max(dp1_end, prev_dp3)
        o2 = overrun(deadline + AR, dp1_end)
        dp2_end = p2_start + P2 + o2 + DP
        p3_start = max(dp2_end, prev_fa)
        o3 = overrun(p2_start, dp2_end)
        dp3_end = p3_start + P3 + o3 + DP
        o4 = overrun(p3_start, dp3_end)
        fa_end = dp3_end + FA + o4
        t_ia[mem] = fa_end
        cycles.append(dict(deadline=deadline, n=int(len(mem)), ia=fa_end,
                           restudies=int((o2 > 0) + (o3 > 0) + (o4 > 0))))
        prev_deadline, prev_dp3, prev_fa = deadline, dp3_end, fa_end
        deadline = p2_start + notice
    t_cod = t_ia + build
    serve = viable & (t_wd > t_cod)
    wdr = ~serve & np.isfinite(t_wd)
    return dict(n=n, arrival=arrival, mw=mw, t_ia=t_ia, t_cod=t_cod, t_wd=t_wd, serve=serve,
                withdrawn=wdr, cycles=cycles, arrive_years=arrive_years)


def summarise_cycles(run, cohort=(10.0, 30.0), mw_years=(15.0, 35.0)):
    """Steady-state statistics: requests arriving in `cohort` years, MW per year in `mw_years`."""
    arr = run["arrival"] / 12
    sel = (arr >= cohort[0]) & (arr < cohort[1])
    sv = sel & run["serve"]
    wd = sel & run["withdrawn"]
    cod_y = (run["t_cod"][sv] - run["arrival"][sv]) / 12
    ia_sel = sel & np.isfinite(run["t_ia"]) & ~(run["t_wd"] < run["t_ia"])
    ia_y = (run["t_ia"][ia_sel] - run["arrival"][ia_sel]) / 12
    wd_y = (run["t_wd"][wd] - run["arrival"][wd]) / 12
    cod_cal = run["t_cod"][run["serve"]] / 12
    in_win = (cod_cal >= mw_years[0]) & (cod_cal < mw_years[1])
    mw_per_year = float(run["mw"][run["serve"]][in_win].sum() / (mw_years[1] - mw_years[0]))
    cyc = [c for c in run["cycles"] if cohort[0] * 12 <= c["deadline"] < cohort[1] * 12]
    dl = np.array([c["deadline"] for c in cyc])
    return dict(
        n=int(sel.sum()),
        completion_share=float(sv.sum() / max(1, sel.sum())),
        median_cod_years=float(np.median(cod_y)) if len(cod_y) else None,
        median_ia_years=float(np.median(ia_y)) if len(ia_y) else None,
        median_withdrawal_years=float(np.median(wd_y)) if len(wd_y) else None,
        mw_per_year=mw_per_year,
        cycle_period_months=float(np.diff(dl).mean()) if len(dl) > 1 else None,
        restudies_per_cycle=float(np.mean([c["restudies"] for c in cyc])) if cyc else None,
        requests_per_cycle=float(np.mean([c["n"] for c in cyc])) if cyc else None,
    )


KEYS = ["completion_share", "median_cod_years", "median_ia_years", "median_withdrawal_years",
        "mw_per_year", "cycle_period_months", "restudies_per_cycle", "requests_per_cycle", "n"]


def dist(vals):
    v = np.array([x for x in vals if x is not None], dtype=float)
    if not len(v):
        return None
    return dict(mean=float(v.mean()), median=float(np.median(v)), p05=float(np.percentile(v, 5)),
                p95=float(np.percentile(v, 95)), sd=float(v.std(ddof=1)) if len(v) > 1 else 0.0)


def run_seeds(p, rate, mw_pool, hazard, scen, seeds=50):
    rows = [summarise_cycles(simulate_cycles(p, rate, mw_pool, hazard, scen, seed=s)) for s in range(seeds)]
    out = {"name": scen.name, "seeds": len(rows), "per_seed": rows}
    for k in KEYS:
        out[k] = dist([r[k] for r in rows])
    return out


def paired_change(base, other, key, rel=True):
    """Per-seed change vs baseline (same seeds, common random numbers where the draws line up)."""
    b = np.array([r[key] for r in base["per_seed"]], dtype=float)
    o = np.array([r[key] for r in other["per_seed"]], dtype=float)
    d = 100 * (o / b - 1) if rel else 100 * (o - b)
    return dict(mean=float(d.mean()), p05=float(np.percentile(d, 5)), p95=float(np.percentile(d, 95)))
