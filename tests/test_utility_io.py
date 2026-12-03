"""Utility inputs (gridengine/utility_io.py): the network a planner has, their authorized contingency list, the queue.

- the MATPOWER path is identical to load_case;
- a PSS/E RAW written from IEEE 118 (by PowSyBl) and read back gives the same power flow to machine precision;
- a .con file round-trips the P1 list exactly, resolves circuits, expands DISCONNECT BUS, and reports what it can't
  model instead of dropping it;
- a generator on a PQ bus is a fixed P/Q injection, not a voltage regulator (MATPOWER semantics).
"""
import os

import numpy as np
import pytest

from gridengine import Engine, load_case, p1
from gridengine.utility_io import load_network, read_contingencies, read_requests, write_con

DATA = os.path.join(os.path.dirname(__file__), "..", "data")


def test_matpower_path_matches_load_case():
    a, b = load_case("case118"), load_network(os.path.join(DATA, "case118.m"))
    for k in ("bus", "gen", "branch"):
        assert np.array_equal(a[k], b[k])
    assert b["bus_numbers"] == a["bus_numbers"] and len(b["branch_keys"]) == len(b["branch"])


def test_psse_raw_round_trip_is_exact(tmp_path):
    pp = pytest.importorskip("pypowsybl")
    import scipy.io as sio
    from matpowercaseframes import CaseFrames
    cf = CaseFrames(os.path.join(DATA, "case118.m"))
    sio.savemat(tmp_path / "c.mat", {"mpc": {"version": "2", "baseMVA": float(cf.baseMVA), "bus": cf.bus.values.astype(float),
                                             "gen": cf.gen.values.astype(float), "branch": cf.branch.values.astype(float)}})
    pp.network.load(str(tmp_path / "c.mat")).save(str(tmp_path / "c"), format="PSS/E")
    a, c = load_case("case118"), load_network(str(tmp_path / "c.raw"))
    ra, rc = Engine(a).run()[0], Engine(c).run()[0]
    assert np.abs(np.sort(ra["node"]["u_pu"][0]) - np.sort(rc["node"]["u_pu"][0])).max() < 1e-12
    assert abs(ra["source"]["p"][0].sum() - rc["source"]["p"][0].sum()) < 1e-3          # W
    assert np.abs(np.sort(np.abs(ra["generic_branch"]["p_from"][0])) - np.sort(np.abs(rc["generic_branch"]["p_from"][0]))).max() < 1e-3


def test_con_round_trip_and_parser(tmp_path):
    c = load_network(os.path.join(DATA, "case118.m"))
    E = Engine(c)
    P = p1(E.branches)
    write_con(tmp_path / "p1.con", c, P)
    r = read_contingencies(str(tmp_path / "p1.con"), c)
    assert r["contingencies"] == P and not r["errors"] and not r["unsupported"]

    f, t, ck = c["branch_keys"][0]
    (tmp_path / "x.con").write_text(
        f"CONTINGENCY LINE_A\n OPEN BRANCH FROM BUS {f} TO BUS {t} CIRCUIT {ck}\nEND\n"
        f"CONTINGENCY BUS_{f}\n DISCONNECT BUS {f}\nEND\n"
        f"CONTINGENCY GEN\n REMOVE MACHINE 1 FROM BUS {f}\n OPEN BRANCH FROM BUS {f} TO BUS {t} CIRCUIT {ck}\nEND\n"
        f"CONTINGENCY BAD\n OPEN BRANCH FROM BUS {f} TO BUS {t} CIRCUIT 9\nEND\nEND\n")
    r = read_contingencies(str(tmp_path / "x.con"), c)
    assert r["names"] == ["LINE_A", f"BUS_{f}", "GEN"]
    assert r["contingencies"][0] == (0,)
    at_bus = sum(1 for (a, b, _) in c["branch_keys"] if f in (a, b))
    assert len(r["contingencies"][1]) == at_bus
    assert r["unsupported"] == [("GEN", f"REMOVE MACHINE 1 FROM BUS {f}")]
    assert [e[0] for e in r["errors"]] == ["BAD"]


def test_requests_use_planner_bus_numbers(tmp_path):
    c = load_network(os.path.join(DATA, "case118.m"))
    (tmp_path / "q.csv").write_text("name,bus,mw,kind\nA,10,50,gen\nB,59,20,load\n")
    r = read_requests(str(tmp_path / "q.csv"), c)
    assert [c["bus_numbers"][x["bus"]] for x in r] == [10, 59] and r[1]["kind"] == "load"


def test_generator_on_pq_bus_is_a_fixed_injection():
    c = load_case("case30")
    g = c["gen"][c["gen"][:, 7] > 0]
    b = int(g[g[:, 0] != np.nonzero(c["bus"][:, 1] == 3)[0][0]][0, 0])
    e1 = Engine(c)
    c["bus"][b, 1] = 1
    e2 = Engine(c)
    assert len(e2.input["voltage_regulator"]) == len(e1.input["voltage_regulator"]) - 1
    assert len(e2.input["sym_gen"]) == len(e1.input["sym_gen"])
    e2.run()
