"""Merit-order redispatch: who balances a new request, by marginal cost from the MATPOWER gencost table.

Used by CapacityStudy(balance="merit") and dc.best_subset(balance="merit"). Stated rule (not any operator's):
- Units: in-service generators not at the slack bus. Marginal cost = derivative of the gencost polynomial (model 2)
  at the unit's current output (model 1, piecewise linear: slope of the segment holding the output).
- Net new generation N > 0 MW: the most expensive units back down first, each to its PMIN; net new load (N < 0): the
  cheapest units ramp up first, each to its PMAX. Units already outside [PMIN, PMAX] give no room in that direction.
  Whatever the units cannot absorb goes to the slack.
"""
from __future__ import annotations

import numpy as np


def marginal_cost(gencost_row, p):
    model, n = int(gencost_row[0]), int(gencost_row[3])
    c = gencost_row[4:4 + (2 * n if model == 1 else n)]
    if model == 2:
        deg = np.arange(n - 1, -1, -1)
        return float(sum(ci * di * p ** (di - 1) for ci, di in zip(c, deg) if di > 0))
    xs, ys = c[0::2], c[1::2]
    k = int(np.clip(np.searchsorted(xs, p) - 1, 0, len(xs) - 2))
    return float((ys[k + 1] - ys[k]) / max(xs[k + 1] - xs[k], 1e-9))


class MeritOrder:
    def __init__(self, case):
        if "gencost" not in case:
            raise ValueError("merit-order redispatch needs the MATPOWER gencost table")
        gen, bus = case["gen"], case["bus"]
        ref = int(np.nonzero(bus[:, 1] == 3)[0][0])
        rows = np.nonzero((gen[:, 7] > 0) & (gen[:, 0].astype(int) != ref))[0]
        self.rows = rows
        self.bus = gen[rows, 0].astype(int)
        self.p = gen[rows, 1].copy()
        self.down = np.maximum(self.p - gen[rows, 9], 0.0)     # room to back down (to PMIN)
        self.up = np.maximum(gen[rows, 8] - self.p, 0.0)       # room to ramp up (to PMAX)
        mc = np.array([marginal_cost(case["gencost"][r], gen[r, 1]) for r in rows])
        self.order_down = np.argsort(-mc, kind="stable")       # most expensive first
        self.order_up = np.argsort(mc, kind="stable")          # cheapest first

    def delta(self, net_mw):
        """Per-unit change in MW (negative = backs down) for net new generation net_mw (negative for net new load)."""
        d = np.zeros(len(self.p))
        if net_mw > 0:
            room, order, sgn = self.down, self.order_down, -1.0
        elif net_mw < 0:
            room, order, sgn = self.up, self.order_up, 1.0
        else:
            return d
        left = abs(net_mw)
        for u in order:
            if left <= 0:
                break
            take = min(room[u], left)
            d[u] = sgn * take
            left -= take
        return d

    def bus_delta(self, net_mw, nodes):
        """Change in MW summed per node in `nodes` (array of bus ids)."""
        d = self.delta(net_mw)
        pos = {int(b): k for k, b in enumerate(nodes)}
        out = np.zeros(len(nodes))
        for b, x in zip(self.bus, d):
            out[pos[int(b)]] += x
        return out
