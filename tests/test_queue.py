"""Checks of the queue model mechanics (synthetic inputs, no queue file needed)."""
import numpy as np

from gridengine import queue as q

HZ = np.full(q.MAX_MONTH, 0.02)
POOL = np.array([50.0, 100.0, 200.0])


def test_withdrawal_draw_matches_hazard():
    age = q.draw_withdrawal_age(HZ, np.random.default_rng(0), 200000)
    # constant monthly hazard 0.02: survival to 12 months is 0.98**12
    assert abs((age > 12).mean() - 0.98 ** 12) < 0.005


def _run(scen, **kw):
    p = dict(q.PARAMS, viable_share=0.6, **kw)
    return q.summarise_cycles(q.simulate_cycles(p, 300.0, POOL, HZ, scen, seed=3))


def test_cycle_sequencing_period_without_restudy():
    # no overruns: Manual 14H rule gives a cycle period of Phase II + DP II + Phase III + DP III (days)
    s = _run(q.Scenario("b"), p_restudy=0.0)
    expect = (180 + 30 + 180 + 30) / q.DAYS_PER_MONTH
    assert abs(s["cycle_period_months"] - expect) < 1e-6


def test_speedup_and_restudy_reduction_are_monotone():
    b = _run(q.Scenario("b"))
    f = _run(q.Scenario("f", speedup=4.3))
    r = _run(q.Scenario("r", restudy_reduction=1.0))
    assert f["median_ia_years"] < b["median_ia_years"]
    assert r["restudies_per_cycle"] == 0.0
    assert f["completion_share"] >= b["completion_share"]
