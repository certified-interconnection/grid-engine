"""NERC TPL-001-style contingency sets on a branch list (our stated definitions, not any operator's study files).

P1 : every single branch outage that does not island the grid
P7 : every pair of branches that share both end buses (a stand-in for common-tower double circuits)
N2 : a seeded random sample of non-islanding branch pairs
A contingency is a tuple of branch keys; a branch key is (component, id) with component "line" or "transformer".
"""
from __future__ import annotations

import itertools
import networkx as nx
import numpy as np


def branch_table(input_data):
    """List of dicts (component, id, from_node, to_node) for every in-service line and transformer."""
    out = []
    for comp in ("generic_branch",):
        if comp not in input_data:
            continue
        a = input_data[comp]
        for row in a:
            if row["from_status"] and row["to_status"]:
                out.append(dict(component=comp, id=int(row["id"]), f=int(row["from_node"]), t=int(row["to_node"])))
    return out


def _graph(branches, drop=()):
    G = nx.MultiGraph()
    for i, b in enumerate(branches):
        G.add_node(b["f"]); G.add_node(b["t"])
        if i not in drop:
            G.add_edge(b["f"], b["t"], key=i)
    return G


def _islands(branches, drop):
    return nx.number_connected_components(_graph(branches, drop)) > nx.number_connected_components(_graph(branches))


def p1(branches):
    G = _graph(branches)
    bridges = set()
    for u, v in nx.bridges(nx.Graph(G)):
        if G.number_of_edges(u, v) == 1:
            bridges.add(frozenset((u, v)))
    return [(i,) for i, b in enumerate(branches) if frozenset((b["f"], b["t"])) not in bridges]


def p7(branches):
    by_pair = {}
    for i, b in enumerate(branches):
        by_pair.setdefault(frozenset((b["f"], b["t"])), []).append(i)
    out = []
    for idx in by_pair.values():
        for a, b in itertools.combinations(idx, 2):
            if not _islands(branches, (a, b)):
                out.append((a, b))
    return out


def n2_sample(branches, n=200, seed=0):
    rng = np.random.default_rng(seed)
    m = len(branches)
    seen, out, tries = set(), [], 0
    while len(out) < n and tries < 50 * n:
        tries += 1
        a, b = sorted(rng.choice(m, 2, replace=False).tolist())
        if (a, b) in seen:
            continue
        seen.add((a, b))
        if not _islands(branches, (a, b)):
            out.append((a, b))
    return out


# ---------------------------------------------------------------------------------------------------------------
# Breaker-failure and bus-fault categories, as BUS-BRANCH APPROXIMATIONS of NERC TPL-001 node-breaker events.
# These grids have no breaker or bus-section data, so the real P2/P4 sets (which depend on the substation layout:
# breaker-and-a-half, ring bus, single bus) cannot be built. The stand-ins below are stated assumptions:
#
# P2 (bus-section fault, approximated): one bus and every branch at it out. The bus becomes a de-energized island
#    together with its load, generation and shunts (Power Grid Model leaves an island with no source de-energized;
#    the slack picks up the lost generation or load). Skipped when the rest of the grid islands, i.e. the bus is an
#    articulation point, and for the slack bus (the engine cannot move the slack). A real bus-section fault clears only
#    one section of a substation, so this is a pessimistic stand-in.
# P4 (stuck breaker, approximated): a breaker shared by two elements fails to open, so both are cleared. Without
#    breaker data, every pair of branches that meet at a common bus is a candidate; the set is a seeded random sample
#    of those pairs (or all of them when there are fewer than n), skipping pairs that island. Pairs that also share
#    the other end bus (parallel circuits) are kept; they are in P7 too.
# ---------------------------------------------------------------------------------------------------------------

def p2(branches, ref=None):
    """Bus-out contingencies: for each bus, the tuple of every branch at it. Skips buses whose removal splits the
    remaining grid and the slack bus `ref` (a node id), if given. Returns a list of index tuples; p2_buses gives the
    bus of each."""
    return [c for _, c in _p2_items(branches, ref)]


def p2_buses(branches, ref=None):
    return [b for b, _ in _p2_items(branches, ref)]


def _p2_items(branches, ref):
    G = nx.Graph([(b["f"], b["t"]) for b in branches])
    art = set(nx.articulation_points(G))
    at = {}
    for i, b in enumerate(branches):
        at.setdefault(b["f"], []).append(i)
        if b["t"] != b["f"]:
            at.setdefault(b["t"], []).append(i)
    return [(bus, tuple(sorted(idx))) for bus, idx in sorted(at.items()) if bus not in art and bus != ref]


def p4_candidates(branches):
    """Every unordered pair of distinct branches that share at least one end bus (sorted index tuples)."""
    at = {}
    for i, b in enumerate(branches):
        for n in {b["f"], b["t"]}:
            at.setdefault(n, []).append(i)
    pairs = set()
    for idx in at.values():
        for a, b in itertools.combinations(sorted(idx), 2):
            pairs.add((a, b))
    return sorted(pairs)


def p4_sample(branches, n=500, seed=0):
    """Seeded sample of up to n non-islanding pairs of branches sharing a bus (all of them if there are fewer).
    Candidates are drawn in a seeded random order and kept unless the pair islands the grid."""
    cand = p4_candidates(branches)
    order = np.random.default_rng(seed).permutation(len(cand))
    out = []
    for k in order:
        if len(out) >= n:
            break
        a, b = cand[k]
        if not _islands(branches, (a, b)):
            out.append((a, b))
    return sorted(out)
