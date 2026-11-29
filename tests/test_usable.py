"""Outages with no solution before any request are dropped from the set (gridengine.capacity.usable_contingencies).

Why: on IEEE 300 summer 16 of the 322 single outages do not converge with the grid as it is, before any request is
added. Kept in the set, no admitted set can ever pass, so every bus scored 0 MW (the wrong results/capacity_case300.json
of 2026-11-29). The rule the studies now use: drop those cases, record them per season in the JSON, and keep the cases
that converge but are already insecure (they are charged only for what a request causes or worsens).

- the rule itself, on a stand-in study (fast, exact);
- IEEE 118: nothing is dropped, so the earlier results are unchanged;
- IEEE 300: 16 dropped in summer and 0 in light load, nothing dropped fails again on the baseline, and the capacity
  at a few buses is positive again (it was 0 everywhere in the wrong file).
"""
import numpy as np
import pytest

from gridengine import Engine, load_case, apply_season, p1
from gridengine.capacity import CapacityStudy, usable_contingencies


class _FakeEng:
    branches = [dict(id=11), dict(id=12), dict(id=13)]


class _FakeStudy:
    eng = _FakeEng()

    def _baseline(self, allc):
        assert allc == [(), (0,), (1,), (2,)]
        return dict(converged=np.array([True, True, False, True]))


def test_rule_drops_only_non_converged():
    keep, dropped = usable_contingencies(_FakeStudy(), [(0,), (1,), (2,)])
    assert keep == [(0,), (2,)]
    assert dropped == [dict(branches=[1], contingency=[12], reason="no solution without any request")]


@pytest.fixture(scope="module")
def eng118():
    return Engine(apply_season(load_case("case118"), "summer_peak"))


@pytest.fixture(scope="module")
def eng300():
    base = Engine(load_case("case300"))
    return {s: Engine(apply_season(base.case, s)) for s in ("summer_peak", "light_load")}


def test_case118_drops_nothing(eng118):
    cs = CapacityStudy(eng118, [0, 1], share_baseline=True)
    keep, dropped = usable_contingencies(cs, p1(eng118.branches))
    assert dropped == []
    assert len(keep) == len(p1(eng118.branches))


def test_case300_summer_drops_the_sixteen(eng300):
    E = eng300["summer_peak"]
    full = p1(E.branches)
    cs = CapacityStudy(E, [0], share_baseline=True)
    keep, dropped = usable_contingencies(cs, full)
    assert len(full) == 322 and len(dropped) == 16 and len(keep) == 306
    assert all(isinstance(d["contingency"], list) for d in dropped)
    z = cs._baseline([()] + list(keep))
    assert bool(z["converged"].all())                       # nothing left in the set fails on the baseline


def test_case300_light_load_drops_nothing(eng300):
    E = eng300["light_load"]
    keep, dropped = usable_contingencies(CapacityStudy(E, [0], share_baseline=True), p1(E.branches))
    assert dropped == []


@pytest.mark.parametrize("bus", [0, 50, 100])
def test_case300_summer_capacity_is_not_zero(eng300, bus):
    E = eng300["summer_peak"]
    keep, _ = usable_contingencies(CapacityStudy(E, [0], share_baseline=True), p1(E.branches))
    cs = CapacityStudy(E, [bus])
    req = [dict(bus=bus, mw=500.0, kind="gen")]
    c = cs.capacity(req, keep, tol=0.02)
    assert c["mw"] > 0
    assert cs.secure(req, [c["t"]], keep)[0]                 # the answer passes the full retained set
