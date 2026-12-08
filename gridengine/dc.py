"""DC power flow: the linear baseline that screening tools (and PJM's DFAX-based steps) rely on.

Same case arrays and ratings as the AC engine (so ratings synthesized by Engine are reused).
  flows(case, outage=())            -> MW on every in-service branch (outaged ones 0)
  security(case, contingencies)     -> per contingency: max loading |f| / RATE_A and secure (thermal only, DC has no voltage)
  capacity(case, bus, kind, conts)  -> largest MW of new generation / load at `bus` with every case thermally secure,
                                       balanced by existing generators pro rata (the AC capacity layer's convention)
DC assumptions (standard): flat 1 pu voltages, no losses, no reactive power, branch flow = (theta_f - theta_t - shift) / (x * tap).
"""
from __future__ import annotations

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

TOL = 0.005   # same loading tolerance as CapacityStudy._ok


def _parts(case):
    bus, gen, br = case["bus"], case["gen"], case["branch"]
    on = np.nonzero(br[:, 10] > 0)[0]
    nb = bus.shape[0]
    ref = int(np.nonzero(bus[:, 1] == 3)[0][0])
    tap = np.where(br[on, 8] != 0, br[on, 8], 1.0)
    b = 1.0 / (br[on, 3] * tap)
    shift = np.deg2rad(br[on, 9])
    f = br[on, 0].astype(int); t = br[on, 1].astype(int)
    rate = br[on, 5]
    g_on = gen[gen[:, 7] > 0]
    pg = np.zeros(nb); np.add.at(pg, g_on[:, 0].astype(int), g_on[:, 1])
    p = (pg - bus[:, 2] - bus[:, 4]) / case["baseMVA"]          # injections in pu (GS as constant-power at 1 pu)
    return dict(nb=nb, ref=ref, b=b, shift=shift, f=f, t=t, rate=rate, p=p, on=on, base=case["baseMVA"],
                gen_bus=g_on[:, 0].astype(int), gen_p=g_on[:, 1])


def _solve(P, d, drop):
    keep = np.ones(len(d["b"]), bool); keep[list(drop)] = False
    f, t, b, s = d["f"][keep], d["t"][keep], d["b"][keep], d["shift"][keep]
    nb = d["nb"]
    B = sp.coo_matrix((np.r_[b, b, -b, -b], (np.r_[f, t, f, t], np.r_[f, t, t, f])), shape=(nb, nb)).tocsc()
    pinj = np.atleast_2d(P).T if P.ndim == 1 else P.T          # (nb, n_rhs)
    sh = np.zeros(nb); np.add.at(sh, f, -b * s); np.add.at(sh, t, b * s)
    rhs = pinj - sh[:, None]
    idx = np.r_[0:d["ref"], d["ref"] + 1:nb]
    if len(drop):
        # a bus left with no in-service branch (bus-out contingency, P2) is de-energized: its injection is lost and
        # the slack picks it up. Non-islanding sets never reach this (no change to their results).
        live = np.zeros(nb, bool); live[f] = True; live[t] = True; live[d["ref"]] = True
        if not live.all():
            idx = idx[live[idx]]
    th = np.zeros((nb, rhs.shape[1]))
    th[idx] = spla.splu(B[idx][:, idx]).solve(rhs[idx])
    flow = np.zeros((len(d["b"]), rhs.shape[1]))
    flow[keep] = b[:, None] * (th[f] - th[t] - s[:, None])
    return flow * d["base"]                                       # MW, (n_branch, n_rhs)


def flows(case, outage=()):
    d = _parts(case)
    return _solve(d["p"], d, outage)[:, 0]


def security(case, contingencies):
    d = _parts(case)
    rate = np.where(d["rate"] > 0, d["rate"], np.inf)
    allc = [()] + list(contingencies)
    lmax = np.array([np.max(np.abs(_solve(d["p"], d, c)[:, 0]) / rate) for c in allc])
    return dict(max_loading=lmax[1:], secure=lmax[1:] <= 1.0 + 1e-9, base_max_loading=float(lmax[0]))


def _direction(d, bus, kind, balance="gens"):
    """Injection change (pu) per MW of the request, balanced by existing generators pro rata (balance="gens"),
    or by the slack alone (balance="slack": the reference bus absorbs it)."""
    v = np.zeros(d["nb"])
    sgn = 1.0 if kind == "gen" else -1.0
    v[bus] += sgn / d["base"]
    if balance == "slack":
        return v
    if balance != "gens":
        raise ValueError(f"linear direction not defined for balance={balance!r}")
    w = d["gen_p"] / d["gen_p"].sum()
    np.add.at(v, d["gen_bus"], -sgn * w / d["base"])
    return v


def capacity(case, bus, kind, contingencies, mw_max, balance="gens"):
    """Largest MW in [0, mw_max] keeping every case (base + contingencies) within ratings, in DC. Exact (linear).
    Branches already over their rating before the request may not get worse (the AC layer's incremental rule)."""
    d = _parts(case)
    rate = np.where(d["rate"] > 0, d["rate"], np.inf)
    v = _direction(d, bus, kind, balance)
    t = mw_max
    for c in [()] + list(contingencies):
        F = _solve(np.vstack([d["p"], v]), d, c)
        f0, df = F[:, 0], F[:, 1]
        lim = np.maximum(rate, np.abs(f0)) + TOL * rate   # already-overloaded branches may not get worse beyond TOL (as in the AC layer)
        with np.errstate(divide="ignore", invalid="ignore"):
            up = np.where(df > 1e-12, (lim - f0) / df, np.inf)
            dn = np.where(df < -1e-12, (-lim - f0) / df, np.inf)
        t = min(t, float(np.min(np.minimum(up, dn))))
        if t <= 0:
            return 0.0
    return max(t, 0.0)


def passes(case, requests, scale, contingencies):
    """DC check of a set of requests (dicts bus/mw/kind) at `scale` (fraction of each), incremental rule as in capacity."""
    d = _parts(case)
    rate = np.where(d["rate"] > 0, d["rate"], np.inf)
    v = np.zeros(d["nb"])
    for r, s in zip(requests, scale):
        v += s * r["mw"] * _direction(d, int(r["bus"]), r["kind"])
    for c in [()] + list(contingencies):
        F = _solve(np.vstack([d["p"], d["p"] + v]), d, c)
        f0, f1 = F[:, 0], F[:, 1]
        lim = np.maximum(rate, np.abs(f0)) + TOL * rate
        if (np.abs(f1) > lim).any():
            return False
    return True


def best_subset(case, requests, contingencies, balance="gens"):
    """The linear (DC) cluster pick: the subset with the most MW that passes in DC, all-or-nothing, exact.
    This is the decision a DFAX / linear screen would make. DC is linear, so each case needs one solve per request
    and every subset is then scored at once."""
    if balance == "merit":
        return _best_subset_merit(case, requests, contingencies)
    d = _parts(case)
    rate = np.where(d["rate"] > 0, d["rate"], np.inf)
    k = len(requests)
    mw = np.array([r["mw"] for r in requests])
    V = np.array([r["mw"] * _direction(d, int(r["bus"]), r["kind"], balance) for r in requests])     # (k, nb)
    A = np.array([[(m >> j) & 1 for j in range(k)] for m in range(1 << k)], float)        # (2^k, k)
    ok = np.ones(len(A), bool)
    for c in [()] + list(contingencies):
        F = _solve(np.vstack([d["p"], V]), d, c)                                           # (n_branch, 1 + k)
        f0, dF = F[:, 0], F[:, 1:]
        lim = np.maximum(rate, np.abs(f0)) + TOL * rate
        ok &= (np.abs(f0[None, :] + A @ dF.T) <= lim[None, :]).all(axis=1)
    tot = A @ mw
    best = int(np.argmax(np.where(ok, tot, -1)))
    return dict(admitted=[j for j in range(k) if A[best, j]], mw=float(tot[best]))


# ---------------------------------------------------------------------------------------------------------------
# Fast single-outage DC via line outage distribution factors (LODF). Same model and incremental rule as above; one
# factorization of the base B matrix serves every single-branch outage (post-outage flow f_k + LODF_kl f_l, exact in
# DC). Multi-branch contingencies fall back to a full solve per contingency. Used for ranking contingencies (the AC
# screen) and for the DC baselines on large grids. Agreement with capacity / best_subset above: tests/test_screen.py.

class Lodf:
    def __init__(self, case, contingencies):
        d = _parts(case)
        self.d = d
        self.rate = np.where(d["rate"] > 0, d["rate"], np.inf)
        self.allc = [()] + [tuple(int(i) for i in c) for c in contingencies]
        nb, ref, f, t, b = d["nb"], d["ref"], d["f"], d["t"], d["b"]
        B = sp.coo_matrix((np.r_[b, b, -b, -b], (np.r_[f, t, f, t], np.r_[f, t, t, f])), shape=(nb, nb)).tocsc()
        self.idx = np.r_[0:ref, ref + 1:nb]
        self.lu = spla.splu(B[self.idx][:, self.idx])
        self.single = [k for k, c in enumerate(self.allc) if len(c) == 1]
        self.multi = [k for k, c in enumerate(self.allc) if len(c) > 1]
        out = np.array([self.allc[k][0] for k in self.single], dtype=int)
        self.out = out
        if len(out):
            E = np.zeros((nb, len(out)))
            np.add.at(E, (f[out], np.arange(len(out))), 1.0); np.add.at(E, (t[out], np.arange(len(out))), -1.0)
            PT = b[:, None] * self._theta_diff(E)                                  # (n_branch, n_single)
            den = 1.0 - PT[out, np.arange(len(out))]
            self.L = PT / den[None, :]
            self.L[out, np.arange(len(out))] = -1.0
        f0 = _solve(d["p"], d, ())[:, 0]
        self.F0 = self.post(f0[:, None], base_flows=True)[:, :, 0]               # (n_branch, n_cases) base flow per case
        self.lim = np.maximum(self.rate[:, None], np.abs(self.F0)) + TOL * self.rate[:, None]

    def _theta_diff(self, P):
        th = np.zeros((self.d["nb"], P.shape[1]))
        th[self.idx] = self.lu.solve(np.ascontiguousarray(P[self.idx]))
        return th[self.d["f"]] - th[self.d["t"]]

    def incr(self, V):
        """Base-topology flows (MW) of injection changes V (n_bus, m), pu, no phase-shift term (incremental)."""
        return self.d["b"][:, None] * self._theta_diff(V) * self.d["base"]

    def post(self, F, base_flows=False):
        """Flows F (n_branch, m) in the base topology -> flows in every case (n_branch, n_cases, m)."""
        nbr, m = F.shape
        out = np.empty((nbr, len(self.allc), m))
        out[:, 0, :] = F
        if self.single:
            out[:, self.single, :] = F[:, None, :] + self.L[:, :, None] * F[self.out][None, :, :]
        for k in self.multi:
            # multi-branch cases: exact solve for the base flows; incremental flows are filled in by _incr_post
            out[:, k, :] = _solve(self.d["p"], self.d, self.allc[k])[:, :1] if base_flows else np.nan
        return out

    def direction(self, requests, scale=None):
        """(n_bus,) pu injection change of requests at `scale`, balanced pro rata (as _direction)."""
        scale = np.ones(len(requests)) if scale is None else scale
        v = np.zeros(self.d["nb"])
        for r, s in zip(requests, scale):
            v += s * r["mw"] * _direction(self.d, int(r["bus"]), r["kind"])
        return v

    def _incr_post(self, V):
        res = self.post(self.incr(V))
        if self.multi:
            d2 = dict(self.d, shift=np.zeros_like(self.d["shift"]))     # incremental: no phase-shift term
            for k in self.multi:
                res[:, k, :] = _solve(V.T, d2, self.allc[k])
        return res

    def excess(self, requests, combos):
        """Per case, the worst DC overload excess (MW over the incremental limit, / rating) over branches and over
        the injection combos (list of scale vectors). Higher = more at risk."""
        V = np.stack([self.direction(requests, np.asarray(s, float)) for s in combos], axis=1)
        dF = self._incr_post(V)
        fin = np.isfinite(self.rate)
        tot = np.abs(self.F0[fin, :, None] + dF[fin]) - self.lim[fin, :, None]
        return (tot / self.rate[fin, None, None]).max(axis=(0, 2))

    def capacity(self, bus, kind, mw_max, dfax=0.0):
        """Same as dc.capacity(case, bus, kind, contingencies, mw_max). dfax > 0: only branches where the request's
        distribution factor (MW of flow per MW injected) is at least dfax can bind, as in CapacityStudy(dfax=...)."""
        v = _direction(self.d, int(bus), kind)
        df = self._incr_post(v[:, None])[:, :, 0]
        if dfax > 0:
            df = np.where(np.abs(df) >= dfax, df, 0.0)
        with np.errstate(divide="ignore", invalid="ignore"):
            up = np.where(df > 1e-12, (self.lim - self.F0) / df, np.inf)
            dn = np.where(df < -1e-12, (-self.lim - self.F0) / df, np.inf)
        t = min(float(mw_max), float(np.min(np.minimum(up, dn))))
        return max(t, 0.0)

    def best_subset(self, requests):
        """Same as dc.best_subset(case, requests, contingencies). Only (branch, case) pairs that some subset could
        push past the limit are scored."""
        k = len(requests)
        mw = np.array([r["mw"] for r in requests])
        V = np.stack([r["mw"] * _direction(self.d, int(r["bus"]), r["kind"]) for r in requests], axis=1)
        dF = self._incr_post(V)                                                   # (n_branch, n_cases, k)
        hi = self.F0 + np.clip(dF, 0, None).sum(axis=2)
        lo = self.F0 + np.clip(dF, None, 0).sum(axis=2)
        risky = (hi > self.lim) | (lo < -self.lim)
        A = np.array([[(m >> j) & 1 for j in range(k)] for m in range(1 << k)], float)
        ok = np.ones(len(A), bool)
        if risky.any():
            br, cc = np.nonzero(risky)
            f = self.F0[br, cc][None, :] + A @ dF[br, cc, :].T
            ok = (np.abs(f) <= self.lim[br, cc][None, :]).all(axis=1)
        tot = A @ mw
        best = int(np.argmax(np.where(ok, tot, -1)))
        return dict(admitted=[j for j in range(k) if A[best, j]], mw=float(tot[best]))


def _best_subset_merit(case, requests, contingencies):
    """best_subset with merit-order redispatch (gridengine/redispatch.py): the dispatch change depends on each subset's
    net MW, so every subset gets its own redispatch vector; flows stay linear in the injections."""
    from .redispatch import MeritOrder
    d = _parts(case)
    mo = MeritOrder(case)
    rate = np.where(d["rate"] > 0, d["rate"], np.inf)
    k = len(requests)
    mw = np.array([r["mw"] for r in requests])
    sgn = np.array([1.0 if r["kind"] == "gen" else -1.0 for r in requests])
    E = np.zeros((k, d["nb"]))
    for j, r in enumerate(requests):
        E[j, int(r["bus"])] += sgn[j] * r["mw"] / d["base"]
    A = np.array([[(m >> j) & 1 for j in range(k)] for m in range(1 << k)], float)
    D = np.zeros((len(A), d["nb"]))
    for m in range(len(A)):
        np.add.at(D[m], mo.bus, mo.delta(float(A[m] @ (sgn * mw))) / d["base"])
    ok = np.ones(len(A), bool)
    for c in [()] + list(contingencies):
        F = _solve(np.vstack([d["p"], E, D]), d, c)
        f0, dE, dD = F[:, 0], F[:, 1:1 + k], F[:, 1 + k:]
        lim = np.maximum(rate, np.abs(f0)) + TOL * rate
        ok &= (np.abs(f0[None, :] + A @ dE.T + dD.T) <= lim[None, :]).all(axis=1)
    tot = A @ mw
    best = int(np.argmax(np.where(ok, tot, -1)))
    return dict(admitted=[j for j in range(k) if A[best, j]], mw=float(tot[best]))
