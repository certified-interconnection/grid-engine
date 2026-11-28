"""Screened mode (for large grids) against the default code path on case118, P1.

- best_subset, largest first and first come with a Screen give exactly the same admitted sets as without, on
  Step 2's own clusters (results/capacity_case118.json), in every season;
- capacity_screened returns a t that passes the full contingency set and is within the bisection tolerance of
  capacity();
- the LODF DC helpers (dc.Lodf) agree with dc.capacity and dc.best_subset;
- OptionsStudy(screen=True) gives the same flexible / switch answers as the default, and a partial-MW answer that
  passes the full set.
"""
import json
import os

import numpy as np
import pytest

from gridengine import Engine, load_case, apply_season, SEASONS, p1, p7, dc
from gridengine.capacity import CapacityStudy, Screen
from gridengine.options import OptionsStudy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CL = json.load(open(os.path.join(ROOT, "results", "capacity_case118.json")))["clusters"]


@pytest.fixture(scope="module")
def engines():
    base = Engine(load_case("case118"))
    return {s: Engine(apply_season(base.case, s)) for s in SEASONS}


PICK = [c for c in CL if c["seed"] % 3 == 0]          # 10 clusters per season


@pytest.mark.parametrize("c", PICK, ids=lambda c: f"{c['season']}-{c['seed']}")
def test_screened_decisions_match_exactly(engines, c):
    E = engines[c["season"]]
    conts = p1(E.branches)
    reqs = c["requests"]
    a = CapacityStudy(E, sorted({r["bus"] for r in reqs}))
    b = CapacityStudy(E, sorted({r["bus"] for r in reqs}), share_baseline=True)
    scr = Screen(b.dc_rank(reqs, conts))
    ua, sa = a.best_subset(reqs, conts), b.best_subset(reqs, conts, screen=scr)
    assert ua["admitted"] == sa["admitted"] and ua["mw"] == sa["mw"] and ua["checks"] == sa["checks"]
    assert ua["mw"] == c["P1"]["cluster"]["mw"]                    # and both match the committed Step 2 result
    assert a.admit(reqs, conts) == b.admit(reqs, conts, screen=scr)
    order = list(np.random.default_rng(c["seed"]).permutation(len(reqs)))
    assert a.admit(reqs, conts, order=order) == b.admit(reqs, conts, order=order, screen=scr)


@pytest.mark.parametrize("c", PICK[::5], ids=lambda c: f"{c['season']}-{c['seed']}")
def test_capacity_screened_passes_full_set(engines, c):
    E = engines[c["season"]]
    conts = p1(E.branches)
    cs = CapacityStudy(E, sorted({r["bus"] for r in c["requests"]}))
    for r in c["requests"][:4]:
        u = cs.capacity([r], conts)
        s = cs.capacity_screened([r], conts)
        assert cs.secure([r], [s["t"]], conts)[0]
        assert abs(u["t"] - s["t"]) <= 0.01 + 1e-12
        assert u["censored"] == s["censored"]


def test_lodf_matches_dc(engines):
    E = engines["summer_peak"]
    conts = p1(E.branches)
    L = dc.Lodf(E.case, conts)
    for b in (0, 10, 50, 100):
        for kind in ("gen", "load"):
            assert np.isclose(L.capacity(b, kind, 640.0), dc.capacity(E.case, b, kind, conts, 640.0), atol=1e-6)
    for c in CL[:10]:
        assert L.best_subset(c["requests"])["admitted"] == dc.best_subset(E.case, c["requests"], conts)["admitted"]


REQ = [dict(bus=85, mw=73.7, kind="load"), dict(bus=85, mw=54.8, kind="gen"), dict(bus=84, mw=40.4, kind="load")]
REQ2 = [dict(bus=104, mw=70.3, kind="load"), dict(bus=105, mw=90.2, kind="load"), dict(bus=106, mw=172.0, kind="load")]


@pytest.mark.parametrize("req", [REQ, REQ2])
def test_options_screened_match(engines, req):
    E = engines["summer_peak"]
    conts = p1(E.branches)
    u, s = OptionsStudy(E, req, conts), OptionsStudy(E, req, conts, screen=True)
    assert u.plain == s.plain
    for idx, keep in (([0, 2] if req is REQ else [0, 1, 2], 0.5), ([0, 2] if req is REQ else [0, 1, 2], 0.0)):
        a, b = u.best_subset_flexible(req, conts, idx, keep), s.best_subset_flexible(req, conts, idx, keep)
        assert a["admitted"] == b["admitted"] and a["mw"] == b["mw"]
    a, b = u.best_switch(top=4), s.best_switch(top=4)
    assert a["mw"] == b["mw"] and a["branch"] == b["branch"]
    pa, pb = u.partial_mw(), s.partial_mw()
    assert s.cs.secure(req, np.asarray(pb["scale"]), conts)[0]
    assert abs(pa["mw"] - pb["mw"]) <= 0.01 * sum(r["mw"] for r in req) + 1e-9


@pytest.mark.parametrize("c", PICK[::4], ids=lambda c: f"{c['season']}-{c['seed']}")
def test_screened_cached_best_subset_matches_p1_p7(engines, c):
    """The configuration the large-grid runs use (Screen + share_baseline + cache_cases), under P1 and then P1+P7 on
    the same study object, so the P1+P7 search reuses cached P1 cases: same best subset as the default path, and the
    committed Step 2 answer."""
    E = engines[c["season"]]
    reqs = c["requests"]
    a = CapacityStudy(E, sorted({r["bus"] for r in reqs}))
    b = CapacityStudy(E, sorted({r["bus"] for r in reqs}), share_baseline=True, cache_cases=True)
    for name, conts in (("P1", p1(E.branches)), ("P1+P7", p1(E.branches) + p7(E.branches))):
        ua = a.best_subset(reqs, conts)
        sa = b.best_subset(reqs, conts, screen=Screen(b.dc_rank(reqs, conts)))
        assert (ua["admitted"], ua["mw"], ua["checks"]) == (sa["admitted"], sa["mw"], sa["checks"])
        assert ua["mw"] == c[name]["cluster"]["mw"]
        aa = np.zeros(len(reqs)); aa[sa["admitted"]] = 1
        assert a.secure(reqs, aa, conts)[0]                              # the answer passes the full set, unscreened
