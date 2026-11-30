"""New operating-assumption options and breaker-failure sets (Y4-realism).

- Defaults reproduce the committed Step 2 results (results/capacity_case118.json, results/baselines_case118.json).
- The split power-factor path at unity equals the old single-pf path; merit-order redispatch respects PMIN/PMAX.
- P2 and P4 (bus-branch approximations) have the stated structure; a bus-out case de-energizes only that bus.
"""
import json
import os

import networkx as nx
import numpy as np
import pytest

from gridengine import Engine, load_case, apply_season, p1, p7, p2, p2_buses, p4_sample, dc
from gridengine.capacity import CapacityStudy
from gridengine.contingencies import p4_candidates, _islands
from gridengine.redispatch import MeritOrder

R = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results")


@pytest.fixture(scope="module")
def summer():
    return Engine(apply_season(Engine(load_case("case118")).case, "summer_peak"))


def test_defaults_reproduce_committed_bus_map(summer):
    C = json.load(open(os.path.join(R, "capacity_case118.json")))
    for bus, kind in ((10, "gen"), (40, "load")):
        m = next(x for x in C["map"] if x["season"] == "summer_peak" and x["bus"] == bus and x["kind"] == kind)
        for cs in (CapacityStudy(summer, [bus]), CapacityStudy(summer, [bus], balance="gens", pf=1.0, pf_load=None, pf_gen=None)):
            for name, conts in (("N0", []), ("P1", p1(summer.branches))):
                c = cs.capacity([dict(bus=bus, mw=C["map_cap_mw"], kind=kind)], conts, tol=0.02)
                assert c["mw"] == m[name]["mw"]


def test_defaults_reproduce_committed_dc_pick(summer):
    B = json.load(open(os.path.join(R, "baselines_case118.json")))
    C = json.load(open(os.path.join(R, "capacity_case118.json")))
    for i in range(3):
        c = next(x for x in C["clusters"] if x["season"] == "summer_peak" and x["seed"] == i)
        b = next(x for x in B["clusters"] if x["season"] == "summer_peak" and x["seed"] == i)
        cs = p1(summer.branches) + p7(summer.branches)
        assert dc.best_subset(summer.case, c["requests"], cs) == b["P1+P7"]["dc_pick"]
        assert dc.best_subset(summer.case, c["requests"], cs, balance="gens") == b["P1+P7"]["dc_pick"]


def test_split_pf_at_unity_equals_single_pf(summer):
    req = [dict(bus=85, mw=73.7, kind="load"), dict(bus=85, mw=54.8, kind="gen"), dict(bus=84, mw=40.4, kind="load")]
    conts = p1(summer.branches)[:40]
    a = CapacityStudy(summer, [84, 85])._evaluate(req, np.ones(3), [()] + conts)
    b = CapacityStudy(summer, [84, 85], pf_load=1.0, pf_gen=1.0)._evaluate(req, np.ones(3), [()] + conts)
    for k in a:
        assert np.allclose(a[k], b[k], equal_nan=True)
    c = CapacityStudy(summer, [84, 85], pf_load=0.9)._evaluate(req, np.ones(3), [()] + conts)
    assert c["vmin"][0] < a["vmin"][0]        # a lagging load draws Q and pulls the voltage down


def test_merit_order_respects_limits(summer):
    mo = MeritOrder(summer.case)
    g = summer.case["gen"][mo.rows]
    for net in (-500.0, -50.0, 50.0, 500.0, 1e6, -1e6):
        d = mo.delta(net)
        p = g[:, 1] + d
        assert (d <= 1e-9).all() if net > 0 else (d >= -1e-9).all()
        assert np.isclose(-d.sum(), np.sign(net) * min(abs(net), (mo.down if net > 0 else mo.up).sum()))
        assert ((p <= np.maximum(g[:, 8], g[:, 1]) + 1e-9) & (p >= np.minimum(g[:, 9], g[:, 1]) - 1e-9)).all()
    cs = CapacityStudy(summer, [10], balance="merit")
    r = cs.secure([dict(bus=10, mw=50.0, kind="gen")], [1.0], p1(summer.branches)[:20])
    assert isinstance(r[0], bool)
    pick = dc.best_subset(summer.case, [dict(bus=10, mw=50.0, kind="gen"), dict(bus=12, mw=30.0, kind="load")],
                          p1(summer.branches)[:20], balance="merit")
    assert pick["mw"] >= 0


def test_p2_structure(summer):
    br = summer.branches
    ref = int(summer.input["source"]["node"][0])
    G = nx.Graph([(b["f"], b["t"]) for b in br])
    art = set(nx.articulation_points(G))
    sets, buses = p2(br, ref), p2_buses(br, ref)
    assert len(sets) == len(buses) and ref not in buses and not (set(buses) & art)
    for bus, c in zip(buses, sets):
        assert set(c) == {i for i, b in enumerate(br) if bus in (b["f"], b["t"])}
    r = summer.contingency_analysis(sets[:10])
    assert r["converged"].all() and (r["vmin"] > 0.5).all()      # the de-energized bus is excluded from the voltages


def test_sensitivity_clusters_are_the_step2_clusters(summer):
    """bench/sensitivity_study.py regenerates the Step 2 clusters from their seeds; the requests must match the
    committed file exactly, so cells are compared on the same clusters as Step 2."""
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bench"))
    from sensitivity_study import make_cluster
    C = json.load(open(os.path.join(R, "capacity_case118.json")))
    for seed in (0, 3):
        c = next(x for x in C["clusters"] if x["season"] == "summer_peak" and x["seed"] == seed)
        cl = make_cluster(summer, seed)
        assert cl["requests"] == c["requests"] and cl["center"] == c["center"]


def test_defaults_reproduce_committed_first_come(summer):
    """The base cell uses Step 2's queue draw per contingency set, so first-come admitted MW matches the committed
    file (including the P1+P7 column, which in Step 2 drew a second queue)."""
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bench"))
    from sensitivity_study import make_cluster
    C = json.load(open(os.path.join(R, "capacity_case118.json")))
    for seed in (4,):
        c = next(x for x in C["clusters"] if x["season"] == "summer_peak" and x["seed"] == seed)
        cl = make_cluster(summer, seed)
        st = CapacityStudy(summer, sorted(set(r["bus"] for r in cl["requests"])))
        for name, order, conts in (("P1", cl["queue"], p1(summer.branches)),
                                   ("P1+P7", cl["queue_p7"], p1(summer.branches) + p7(summer.branches))):
            assert abs(st.admit(cl["requests"], conts, order=order)["mw"] - c[name]["queue"]["mw"]) < 1e-6


def test_blank_batch_scenario_is_not_secure(summer):
    """Power Grid Model leaves a scenario it could not populate at all zeros. A zero voltage at an energized node must
    count as a failure: read as a converged case with zero loading, a blank column passed the security check (and in
    the capacity study, with a blank baseline too, passed as "no worse"). That is how an all-zero outage column
    entered the committed sensitivity file (P1 above N0 at five buses)."""
    node = np.zeros((3, 5), dtype=np.dtype([("u_pu", "f8"), ("energized", "i1")]))
    node["energized"] = 1
    br = np.zeros((3, 4), dtype=np.dtype([("loading", "f8")]))
    r = summer._summarize({"node": node, "generic_branch": br}, single=False, failed=None)
    assert r["unpopulated"].all() and not r["converged"].any() and not r["secure"].any()
    ok = summer.base_case()
    assert ok["converged"].all() and not ok["unpopulated"].any()


def test_p4_structure(summer):
    br = summer.branches
    s = p4_sample(br, n=100, seed=0)
    assert len(s) == 100 and s == p4_sample(br, n=100, seed=0) and s != p4_sample(br, n=100, seed=1)
    for a, b in s:
        assert {br[a]["f"], br[a]["t"]} & {br[b]["f"], br[b]["t"]}
        assert not _islands(br, (a, b))
    assert len(p4_sample(br, n=10 ** 6)) <= len(p4_candidates(br))
