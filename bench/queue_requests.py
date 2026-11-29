"""Real PJM request sizes and co-located clusters, for Steps 2 and 3 on a large grid.

The population is PJM's public active queue: data/pjm_generation_requests.csv (one row per request, parsed from
PJM's PlanningQueues.xml, with status, MW, fuel and the transmission zone). Active rows with a MW figure are the
sizes; each is capped at 1,500 MW and scaled by (grid load / 67 GW), so a grid whose load differs from PJM's is asked
for the same share of its load. On the 2,000-bus synthetic Texas grid the cap and the scale both leave the MW as PJM
reports them: scale = min(1, load / 67 GW) is 1.0 there (see `scale`).

Placement is co-located, as in cluster-screen's experiments/e1b_queue_shaped.py: a random seed bus, then the 3K
buses nearest to it within `hops` branches, because in PJM's active queue most requests share a county with several others. K is drawn
from [kmin, kmax] (5 to 8 by default) and about 30% of the requests are loads (large data centres), the rest generation.

The functions here are used only when a study is asked for queue-shaped clusters (`--queue=1`); the default path in
bench/capacity_study.py is unchanged.
"""
from __future__ import annotations

import csv
import os

import networkx as nx
import numpy as np

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data",
                    "pjm_generation_requests.csv")
PJM_LOAD_MW = 67000.0    # the load the queue sizes are quoted against (PJM's footprint, roughly)
CAP_MW = 1500.0


def sizes(path=DATA, cap=CAP_MW):
    """MW of every active request with a MW figure (capped), and its fuel class, in file order."""
    with open(path, encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r["status"] == "Active" and r["mw"]]
    mw = np.array([min(float(r["mw"]), cap) for r in rows])
    return mw, [r["fuel_class"] for r in rows]


def scale(total_load_mw, pjm_load_mw=PJM_LOAD_MW):
    """Share of load to apply to PJM's MW: min(1, grid load / PJM load), so a smaller grid is not over-asked."""
    return min(1.0, float(total_load_mw) / float(pjm_load_mw))


def sample_buses(rng, n, nb):
    """n distinct buses out of range(nb), sorted (the map's sample)."""
    return sorted(int(b) for b in rng.choice(nb, size=min(int(n), nb), replace=False))


def graph(branches):
    G = nx.Graph()
    for b in branches:
        G.add_edge(b["f"], b["t"])
    return G


def cluster_requests(G, rng, mw_pool, grid_scale=1.0, kmin=5, kmax=8, hops=4, load_share=0.3):
    """One co-located cluster, as e1b_queue_shaped.colocated_cluster: K in [kmin, kmax], a random seed bus, the
    3K buses nearest to it within `hops` branches (the seed included) as the pool, K distinct buses from it, sizes
    drawn from the queue pool (`mw_pool`: the MW array of sizes(), or the (mw, fuels) pair it returns) and kinds
    about `load_share` loads. Returns dict(center, requests, sizes_pjm, max_hops)."""
    if isinstance(mw_pool, tuple):
        mw_pool = mw_pool[0]
    mw_pool = np.asarray(mw_pool, float)
    nodes = sorted(G.nodes)
    K = int(rng.integers(kmin, kmax + 1))
    center = int(rng.choice(nodes))
    dist = nx.single_source_shortest_path_length(G, center, cutoff=hops)
    near = [int(b) for b, _ in sorted(dist.items(), key=lambda kv: (kv[1], kv[0]))]
    pool = near[:max(K, 3 * K)]
    buses = rng.choice(pool, size=min(K, len(pool)), replace=False)
    idx = rng.integers(0, len(mw_pool), size=len(buses))
    reqs = []
    for b, j in zip(buses, idx):
        kind = "load" if rng.random() < load_share else "gen"
        mw = float(max(mw_pool[j] * grid_scale, 0.5))
        reqs.append(dict(bus=int(b), mw=round(mw, 1), kind=kind))
    return dict(center=center, requests=reqs, sizes_pjm=[float(mw_pool[j]) for j in idx],
                max_hops=int(max((dist[r["bus"]] for r in reqs), default=0)))
