"""Outages the grid as it is cannot pass are dropped from the set (gridengine.capacity.usable_contingencies).

Why: on IEEE 300 summer 16 of the 322 single outages do not converge with the grid as it is (before any request is
added) and 33 more are already insecure. Kept in the set, no admitted set can ever pass, so every bus scored 0 MW
(the wrong results/capacity_case300.json of 2026-11-29). The rule the studies now use: drop those cases before any
request, record them per season in the JSON, and check every reported answer against what is left.

Since 2026-12-02 the default keeps already-insecure cases that converge (drop_insecure=False, the IEEE 118 rule:
a request is charged only if it worsens such a case); drop_insecure=True is the more lenient rule above, used by
the IEEE 300 / Texas runs of 2026-11-30 to 12-02. Both rules are tested here.

- the rule itself, on a stand-in study (fast, exact);
- IEEE 118: nothing is dropped (no case fails on the baseline there);
- IEEE 300: 16 with no solution plus 17 already insecure dropped in summer, nothing left in the set fails on the
  baseline, and the capacity at a few buses is positive again (it was 0 in the wrong file).
"""
import numpy as np
import pytest

from gridengine import Engine, load_case, apply_season, p1
from gridengine.capacity import CapacityStudy, usable_contingencies


class _FakeEng:
    branches = [dict(id=11), dict(id=12), dict(id=13), dict(id=14)]


class _FakeStudy:
    eng = _FakeEng()

    def _baseline(self, allc):
        assert allc == [(), (0,), (1,), (2,), (3,)]
        return dict(converged=np.array([True, True, False, True, True]),
                    secure=np.array([True, True, True, False, True]))


def test_default_rule_drops_only_no_solution():
    """Default (the IEEE 118 rule): an already-insecure case that converges is kept, and `_ok` charges a request
    only if it makes that case worse."""
    keep, dropped = usable_contingencies(_FakeStudy(), [(0,), (1,), (2,), (3,)])
    assert keep == [(0,), (2,), (3,)]
    assert [(d["branches"], d["contingency"], d["reason"]) for d in dropped] == [
        ([1], [12], "no solution without any request")]


def test_rule_drops_no_solution_and_insecure():
    keep, dropped = usable_contingencies(_FakeStudy(), [(0,), (1,), (2,), (3,)], drop_insecure=True)
    assert keep == [(0,), (3,)]
    assert [(d["branches"], d["contingency"], d["reason"]) for d in dropped] == [
        ([1], [12], "no solution without any request"),
        ([2], [13], "already insecure without any request")]


@pytest.fixture(scope="module")
def eng118():
    return Engine(apply_season(load_case("case118"), "summer_peak"))


@pytest.fixture(scope="module")
def eng300():
    base = Engine(load_case("case300"))
    return {s: Engine(apply_season(base.case, s)) for s in ("summer_peak", "light_load")}


def test_case118_drops_nothing(eng118):
    cs = CapacityStudy(eng118, [0, 1], share_baseline=True)
    conts = p1(eng118.branches)
    keep, dropped = usable_contingencies(cs, conts)
    assert dropped == []
    assert len(keep) == len(conts)


def test_case300_summer_drops_sixteen_and_thirtythree(eng300):
    E = eng300["summer_peak"]
    full = p1(E.branches)
    cs = CapacityStudy(E, [0], share_baseline=True, drop_insecure=True)
    keep, dropped = usable_contingencies(cs, full)
    assert len(full) == 322 and len(keep) == 322 - 16 - 17
    assert sum(d["reason"].startswith("no solution") for d in dropped) == 16
    assert sum(d["reason"].startswith("already insecure") for d in dropped) == 17
    z = cs._baseline([()] + list(keep))
    assert bool(z["converged"].all()) and bool(z["secure"].all())   # nothing left fails on the baseline


def test_case300_light_load_drops_no_failing_case(eng300):
    E = eng300["light_load"]
    keep, dropped = usable_contingencies(CapacityStudy(E, [0], share_baseline=True, drop_insecure=True),
                                         p1(E.branches))
    assert all(d["reason"].startswith("already insecure") for d in dropped)
    z = CapacityStudy(E, [0], drop_insecure=True)._baseline([()] + list(keep))
    assert bool(z["secure"].all())


@pytest.mark.parametrize("drop_insecure", [False, True])
@pytest.mark.parametrize("bus", [0, 50, 100])
def test_case300_summer_capacity_is_not_zero(eng300, bus, drop_insecure):
    E = eng300["summer_peak"]
    keep, dropped = usable_contingencies(CapacityStudy(E, [0], share_baseline=True, drop_insecure=drop_insecure),
                                         p1(E.branches))
    assert sum(d["reason"].startswith("no solution") for d in dropped) == 16
    cs = CapacityStudy(E, [bus], drop_insecure=drop_insecure)
    req = [dict(bus=bus, mw=500.0, kind="gen")]
    c = cs.capacity(req, keep, tol=0.02)
    assert c["mw"] > 0
    assert cs.secure(req, [c["t"]], keep)[0]                 # the answer passes the full retained set


@pytest.mark.parametrize("bus", [4, 153])                     # buses that were 0 MW in the wrong map
@pytest.mark.parametrize("kind", ["gen", "load"])
def test_no_binding_contingency_is_ever_dropped(eng300, bus, kind):
    """The map path's failure of 2026-11-30: 202 of 300 summer-load buses scored 0 MW and the binding case was
    often one of the dropped outages (100176, 100181, 100180, 100115). The rule is now structural: whatever set a
    caller passes, CapacityStudy measures against the usable part only, so a raw set and the kept set give the same
    answer and the binding case is never one that was dropped. Every answer is checked against the retained set."""
    E = eng300["summer_peak"]
    raw = p1(E.branches)
    cs = CapacityStudy(E, [bus], share_baseline=True, drop_insecure=True)
    keep, dropped = usable_contingencies(cs, raw)
    dropped_ids = {i for d in dropped for i in d["contingency"]}
    assert cs.keep(raw) == keep and cs.dropped_ids == dropped_ids
    req = [dict(bus=bus, mw=500.0, kind=kind)]
    c_raw = cs.capacity_screened(req, raw, tol=0.02)          # raw set: what the old map path passed
    c_kept = cs.capacity_screened(req, keep, tol=0.02)
    assert c_raw["mw"] == c_kept["mw"]
    b = c_raw["binding"]
    assert b is None or b == "base" or not (set(b["contingency"]) & dropped_ids)
    assert cs.secure(req, [c_raw["t"]], raw)[0]              # the answer passes every retained case
