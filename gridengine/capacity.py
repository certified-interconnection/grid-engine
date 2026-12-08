"""How much can connect: per bus, per project, and for a whole cluster, under a contingency set.

    from gridengine import Engine, load_case, p1
    from gridengine.capacity import CapacityStudy
    eng = Engine(load_case("case118"))
    cs = CapacityStudy(eng, buses=[10, 25, 59])
    req = [dict(bus=10, mw=200, kind="gen"), dict(bus=25, mw=150, kind="load"), dict(bus=59, mw=300, kind="gen")]
    cs.individual(req, p1(eng.branches))      # each request alone: largest secure MW, and what binds
    cs.joint(req, p1(eng.branches))           # the whole cluster scaled together
    cs.admit(req, p1(eng.branches))           # all-or-nothing admission, largest first (cluster) or in queue order

Conventions (stated, not any operator's):
- A request is a constant-power injection at a bus: generation ("gen") or load ("load"), unity power factor by default.
- Balance: new generation displaces the existing generators in proportion to their output; new load is served by
  them in the same proportion ("gens"), as in a deliverability-style study. balance="slack" sends it all to the slack.
  balance="merit": merit order by marginal cost from the MATPOWER gencost table within PMIN/PMAX (gridengine/redispatch.py).
- Power factor: pf (default 1.0) applies to every request. Optional pf_load / pf_gen override it per kind: a load at
  pf_load lagging draws Q = P tan(acos(pf_load)); a generator at pf_gen lagging supplies Q = P tan(acos(pf_gen)).
  Leaving both None reproduces the single-pf behaviour exactly.
- Secure: every case in [base] + contingencies converges, no branch above its rating, voltages in the engine's band.
- Capacity: largest t in [0, 1] with t * request secure, by bisection to `tol` (fraction of the request).
- Unusable cases: a contingency the grid as it is cannot pass is dropped from the set before any request is added
  (`usable_contingencies`): either its no-request AC power flow has no solution, or it converges with a violation
  (thermal or voltage). No admitted set can be blamed for what is already there, and keeping those cases makes
  almost every request fail, so every bus scores 0 MW (IEEE 300 summer: 16 of 322 single outages do not converge and
  33 more are already insecure). How many were dropped, by reason, is recorded by every study.
- Screening: each bisection step only runs the contingencies that were near-binding at the full request; the final
  answer is always re-checked against the full set (and the screen widened if it fails), so it is exact for the set.
- Screened mode (optional, for large grids; the defaults above are unchanged): pass `screen=Screen(...)` to admit and
  best_subset, or call capacity_screened / secure_screened. Cases run most-at-risk first (recent AC failures, then a
  DC ranking from gridengine.dc.Lodf) in growing chunks and the check stops at the first failing chunk. A failure on
  any case is a real AC failure, and a pass is only declared after every case in the set has run, so admit and
  best_subset give the same answer as unscreened; capacity_screened's answer passes the full set like capacity's.
"""
from __future__ import annotations

import numpy as np
from power_grid_model import ComponentType, DatasetType, PowerGridModel, initialize_array
from power_grid_model.errors import PowerGridBatchError
from power_grid_model import CalculationMethod

PROBE0 = 700000


def _set_key(conts):
    """Hashable form of a contingency list (a branch index or a tuple of them per contingency)."""
    return tuple(tuple(int(b) for b in (c if isinstance(c, (tuple, list)) else (c,))) for c in conts)


def usable_contingencies(study, conts, drop_insecure=None):
    """Split `conts` into the cases a study measures against and the ones it drops before any request is added.

    Default (drop_insecure False): only cases with no AC solution without any request are dropped, because they
    cannot be measured. A case the grid already fails but that converges is kept, and `_ok` charges a request only
    if it makes that case worse (a new overload, a higher loading, a voltage further outside the band). That is how
    an interconnection study assigns responsibility: a project that worsens an existing violation contributes to it.
    drop_insecure=True also drops the already-insecure cases (the rule used for the runs of 2026-11-30 to 12-02);
    it is more lenient, because a request can then worsen an existing overload without being charged.

    A case with no solution on the no-request grid cannot be measured at all, and keeping it zeroed the whole IEEE 300
    study of 2026-11-29 (summer: 16 of the 322 single outages do not converge). With drop_insecure=False IEEE 300
    summer capacities are positive but much lower than with drop_insecure=True (a few buses checked on 2026-12-02:
    23 to 78 MW against 16 to 258 MW), because an already-overloaded branch charges any request that loads it more.
    Dropped cases are removed here, before any request is added, and returned with their branch indices and ids, by
    reason ("no solution without any request" or "already insecure without any request"), so a study can count them.

    What is left is the set every reported capacity, admitted set and certification is checked against.

    Returns (keep, dropped); dropped is a list of dicts(branches, contingency, reason). Uses the study's baseline
    cache, so a study sharing a baseline (`share_baseline=True`) pays for it once. The answer is also memoized on the
    engine (`_usable_sets`), keyed by the contingency set, so every study on that engine filters the same way for
    free; the kept set is registered as passing unchanged, so filtering an already-kept set costs nothing.
    """
    if drop_insecure is None:
        drop_insecure = bool(getattr(study, "drop_insecure", False))
    allc = [()] + list(conts)
    z = study._baseline(allc)
    keep, dropped = [], []
    for i, c in enumerate(conts, 1):
        if bool(z["converged"][i]) and (bool(z["secure"][i]) or not drop_insecure):
            keep.append(c)
        else:
            dropped.append(dict(branches=[int(b) for b in c],
                                contingency=[int(study.eng.branches[b]["id"]) for b in c],
                                reason=("no solution without any request" if not z["converged"][i]
                                        else "already insecure without any request")))
    if getattr(study, "share_baseline", False) and len(keep) != len(conts):
        # solve the cleaned set once here, so every study sharing this engine's baseline gets it for free
        # (otherwise each one would re-solve [()] + keep)
        study._baseline([()] + keep)
    eng = getattr(study, "eng", None)
    if eng is not None:
        cache = eng.__dict__.setdefault("_usable_sets", {})
        cache[(drop_insecure, _set_key(conts))] = (keep, dropped)
        cache[(drop_insecure, _set_key(keep))] = (keep, [])      # an already-usable set filters to itself, at no cost
    return keep, dropped


class CapacityStudy:
    def __init__(self, engine, buses, balance="gens", pf=1.0, share_baseline=False, cache_cases=False,
                 drop_unusable=True, drop_insecure=False, pf_load=None, pf_gen=None, dfax=0.0):
        """share_baseline: reuse the no-request baseline across studies on the same Engine (zero-MW probe loads at
        other buses add nothing, so it is the same grid); off by default.
        cache_cases: remember each case's AC result per (requests, scale), so a case already solved at that injection
        is not solved again (for example the P1 part of a P1+P7 check, or a bisection point revisited). The power flow
        is deterministic, so verdicts are unchanged; only `solves` drops. Off by default.
        drop_unusable: every public study method first removes the contingencies the no-request grid cannot pass
        (`usable_contingencies`), whatever set the caller passes (raw or already cleaned). On by default: the rule is
        structural, so no path (bus map, clusters, options, baselines) can evaluate a dropped outage and report it as
        the binding case. `self.dropped` holds the last filter's list; `self.dropped_ids` its branch ids."""
        self.eng = engine
        self.share_baseline = bool(share_baseline)
        self.cache_cases = bool(cache_cases)
        self.drop_unusable = bool(drop_unusable)
        self.drop_insecure = bool(drop_insecure)   # see usable_contingencies
        # dfax > 0: an overload is charged to the requests only on a branch where they add at least dfax x their MW of
        # flow (the PJM-style distribution-factor cutoff); other branches may not get worse than without the requests
        # or 100%, whichever is higher. Voltage and divergence rules are unchanged. 0 = off (every result before 12-08).
        self.dfax = float(dfax)
        if self.dfax > 0:
            engine.keep_loading = True
        self.dropped = []
        self.dropped_ids = set()
        self.balance = balance
        self.buses = [int(b) for b in buses]
        self.pos = {b: k for k, b in enumerate(self.buses)}
        data = dict(engine.input)
        probe = initialize_array(DatasetType.input, ComponentType.sym_load, len(self.buses))
        probe["id"] = PROBE0 + np.arange(len(self.buses)); probe["node"] = self.buses
        probe["status"] = 1; probe["type"] = 0; probe["p_specified"] = 0.0; probe["q_specified"] = 0.0
        loads = engine.input["sym_load"]
        data["sym_load"] = np.concatenate([loads, probe])
        self.n_load0 = len(loads)
        self.input = data
        self.model = PowerGridModel(data)
        self.tanphi = float(np.tan(np.arccos(pf)))
        if balance not in ("gens", "slack", "merit"):
            raise ValueError(f"unknown balance {balance!r}")
        self.split_pf = pf_load is not None or pf_gen is not None
        self.tan_load = float(np.tan(np.arccos(pf if pf_load is None else pf_load)))
        self.tan_gen = float(np.tan(np.arccos(pf if pf_gen is None else pf_gen)))
        if balance == "merit":
            from .redispatch import MeritOrder
            self.merit = MeritOrder(engine.case)
        self.gen_p0 = data["sym_gen"]["p_specified"].copy() if "sym_gen" in data else np.zeros(0)
        self.solves = 0
        self._ucache = {}

    # --------------------------------------------------------------- batch evaluation
    def _injection(self, requests, scale):
        """Probe-load p (W) for each scenario row of `scale` (n_scen, n_req)."""
        scale = np.atleast_2d(scale)
        p = np.zeros((scale.shape[0], len(self.buses)))
        net = np.zeros(scale.shape[0])  # net new generation (W)
        for j, r in enumerate(requests):
            sgn = -1.0 if r["kind"] == "gen" else 1.0
            mw = scale[:, j] * r["mw"] * 1e6
            p[:, self.pos[int(r["bus"])]] += sgn * mw
            net += -sgn * mw
        return p, net

    def _q(self, requests, scale):
        """Probe-load q (var) per bus with separate load and generation power factors (see module docstring)."""
        q = np.zeros(len(self.buses))
        for j, r in enumerate(requests):
            mw = scale[j] * r["mw"] * 1e6
            q[self.pos[int(r["bus"])]] += mw * self.tan_load if r["kind"] == "load" else -mw * self.tan_gen
        return q

    def _evaluate(self, requests, scale, conts):
        """scale: (n_req,) one injection; conts: list of contingencies (index tuples); () = base case.
        Returns per-contingency dict from the engine's summary."""
        n = len(conts)
        p, net = self._injection(requests, np.asarray(scale)[None, :])
        key = tuple(conts)
        if key not in self._ucache:
            if len(self._ucache) > 64:
                self._ucache.clear()
            self._ucache[key] = self.eng._update(conts)
        upd = dict(self._ucache[key])
        sl = initialize_array(DatasetType.update, ComponentType.sym_load, (n, len(self.input["sym_load"])))
        sl["id"] = self.input["sym_load"]["id"][None, :]
        sl["p_specified"] = self.input["sym_load"]["p_specified"][None, :]
        sl["q_specified"] = self.input["sym_load"]["q_specified"][None, :]
        sl["p_specified"][:, self.n_load0:] = p[0][None, :]
        if self.split_pf:
            sl["q_specified"][:, self.n_load0:] = self._q(requests, np.asarray(scale, float))[None, :]
        else:
            sl["q_specified"][:, self.n_load0:] = np.abs(p[0])[None, :] * self.tanphi * np.sign(p[0])[None, :]
        upd["sym_load"] = sl
        if self.balance == "gens" and len(self.gen_p0) and self.gen_p0.sum() > 0:
            g = initialize_array(DatasetType.update, ComponentType.sym_gen, (n, len(self.gen_p0)))
            g["id"] = self.input["sym_gen"]["id"][None, :]
            g["p_specified"] = (self.gen_p0 * max(1.0 - net[0] / self.gen_p0.sum(), 0.0))[None, :]
            upd["sym_gen"] = g
        elif self.balance == "merit" and len(self.gen_p0):
            g = initialize_array(DatasetType.update, ComponentType.sym_gen, (n, len(self.gen_p0)))
            g["id"] = self.input["sym_gen"]["id"][None, :]
            g["p_specified"] = (self.gen_p0 + 1e6 * self.merit.bus_delta(net[0] / 1e6, self.input["sym_gen"]["node"]))[None, :]
            upd["sym_gen"] = g
        out, failed = self.eng.run(model=self.model, update=upd, n=n)   # engine options apply (e.g. q_limits)
        self.solves += n
        return self.eng._summarize(out, single=False, failed=failed)

    def keep(self, conts):
        """The contingencies this study is allowed to measure against: `conts` minus the ones the no-request grid
        already fails (`usable_contingencies`). Memoized on the engine, and an already-kept set passes unchanged."""
        conts = list(conts)
        if not self.drop_unusable or not conts:
            return conts
        cache = self.eng.__dict__.setdefault("_usable_sets", {})
        key = (self.drop_insecure, _set_key(conts))
        if key not in cache:
            cache[key] = usable_contingencies(self, conts, self.drop_insecure)
            cache[(self.drop_insecure, _set_key(cache[key][0]))] = (cache[key][0], [])
        keep, dropped = cache[key]
        self.dropped = dropped
        self.dropped_ids = {int(i) for d in dropped for i in d["contingency"]}
        return list(keep)

    # --------------------------------------------------------------- incremental security
    def _baseline(self, allc):
        """The grid before any request is added, on the same cases (zero injection)."""
        key = ("base", self.dfax > 0) + tuple(allc)
        zc = self.__dict__.setdefault("_zcache", {})
        if key not in zc:
            shared = self.eng.__dict__.get("_zshare") if self.share_baseline else None
            if shared is not None and key in shared:
                zc[key] = shared[key]
            else:
                zc[key] = self._evaluate([dict(bus=self.buses[0], mw=0.0, kind="gen")], [0.0], allc)
                if self.share_baseline:
                    self.eng.__dict__.setdefault("_zshare", {})[key] = zc[key]
        return zc[key]

    def _charge(self, r, z, requests, scale):
        """Apply the distribution-factor rule (self.dfax) to an evaluation r against its baseline z (same cases)."""
        if self.dfax <= 0 or "L" not in r or "L" not in z:
            return r
        sn = np.asarray(self.input["generic_branch"]["sn"], float) / 1e6                  # MVA
        mw = float(sum(abs(float(s)) * float(q["mw"]) for s, q in zip(np.atleast_1d(scale), requests)))
        Lr, Lz = r["L"], z["L"]
        charged = (Lr - Lz) * sn[None, :] >= self.dfax * max(mw, 1e-9)
        Leff = np.where(charged, Lr, np.minimum(Lr, np.maximum(Lz, 1.0)))
        ml = Leff.max(axis=1)
        out = dict(r)
        out["max_loading"] = ml
        out["n_overloaded"] = (Leff > 1.0 + 1e-9).sum(axis=1)
        vok = (r["vmin"] >= self.eng.v_band[0]) & (r["vmax"] <= self.eng.v_band[1])
        out["secure"] = r["converged"] & (ml <= 1.0 + 1e-9) & vok
        return out

    def _ok(self, r, z, tol=0.005):
        """A case passes if it is secure, or if it was already insecure without the requests and they don't make it
        worse (no new overload beyond the old loading, voltages no further outside the band). Studies charge a project
        only for violations it causes or worsens, so pre-existing problems don't zero every project.

        A case that did not converge before any request was added is not charged to the requests either (it cannot be
        measured: `max_loading` is NaN there and the comparisons are False). If it did converge before, a request that
        makes it diverge is charged. Studies pass sets already cleaned by `usable_contingencies`, so this clause is a
        safety net rather than the main rule; it also protects a caller that passes a raw incumbent set."""
        lo, hi = self.eng.v_band
        worse = (r["max_loading"] > np.maximum(1.0, z["max_loading"]) + tol) |                 (r["vmin"] < np.minimum(lo, z["vmin"]) - tol) | (r["vmax"] > np.maximum(hi, z["vmax"]) + tol)
        return r["secure"] | (~z["secure"] & (r["converged"] | ~z["converged"]) & ~worse)

    _FIELDS = ("converged", "secure", "max_loading", "vmin", "vmax", "n_overloaded")

    def _check(self, requests, scale, allc, idx=None):
        if self.cache_cases:
            return self._check_cached(requests, scale, allc, idx)
        cases = allc if idx is None else [allc[i] for i in idx]
        r = self._evaluate(requests, scale, cases)
        z = self._baseline(allc)
        if idx is not None:
            z = {k: v[idx] for k, v in z.items()}
        r = self._charge(r, z, requests, scale)
        return self._ok(r, z), r

    def _ckey(self, requests, scale):
        return (_rkey(requests), tuple(np.round(np.asarray(scale, float), 12)))

    def _check_cached(self, requests, scale, allc, idx=None):
        """_check with the per-case cache (cache_cases=True): only cases not yet solved at this injection are run."""
        rows = list(range(len(allc))) if idx is None else [int(i) for i in idx]
        k0 = self._ckey(requests, scale)
        cc = self.__dict__.setdefault("_ccache", {})
        keys = [(k0, tuple(allc[i])) for i in rows]
        miss = [j for j, k in enumerate(keys) if k not in cc]
        if miss:
            mi = [rows[j] for j in miss]
            r = self._evaluate(requests, scale, [allc[i] for i in mi])
            z = {k: v[mi] for k, v in self._baseline(allc).items()}
            r = self._charge(r, z, requests, scale)
            ok = self._ok(r, z)
            for t, j in enumerate(miss):
                cc[keys[j]] = (bool(ok[t]),) + tuple(r[f][t] for f in self._FIELDS)
        vals = [cc[k] for k in keys]
        ok = np.array([v[0] for v in vals], bool)
        r = {f: np.array([v[1 + q] for v in vals]) for q, f in enumerate(self._FIELDS)}
        return ok, r

    def _known_fail(self, requests, scale, allc, order):
        """With cache_cases: the first case in `order` already known to fail at this injection, else None."""
        if not self.cache_cases:
            return None
        cc = self.__dict__.get("_ccache", {})
        k0 = self._ckey(requests, scale)
        for i in order:
            v = cc.get((k0, tuple(allc[i])))
            if v is not None and not v[0]:
                return int(i)
        return None

    def secure(self, requests, scale, conts):
        conts = self.keep(conts)
        ok, r = self._check(requests, scale, [()] + list(conts))
        return bool(ok.all()), r

    def baseline_stats(self, conts):
        """What the grid already is before any request, on [()] + conts: cases, non-converged and insecure counts.
        Non-converged cases are not charged to a request (see _ok), so these counts are reported with every study."""
        allc = [()] + list(self.keep(conts))
        z = self._baseline(allc)
        return dict(cases=len(allc), diverged=int((~z["converged"]).sum()), insecure=int((~z["secure"]).sum()))

    # --------------------------------------------------------------- capacity along a direction
    def capacity(self, requests, conts, mix=None, tol=0.01, screen_margin=0.9):
        """Largest t in [0, 1] with t * mix passing (see _ok). Returns dict with t, mw, binding."""
        k = len(requests)
        mix = np.ones(k) if mix is None else np.asarray(mix, float)
        conts = self.keep(conts)
        allc = [()] + list(conts)
        total = float(sum(m * r["mw"] for m, r in zip(mix, requests)))
        ok, full = self._check(requests, mix, allc)
        z = self._baseline(allc)
        pre = int((~z["secure"]).sum())
        if ok.all():
            return dict(t=1.0, mw=total, binding=None, censored=True, pre_existing_violations=pre)
        near = (~ok) | (full["max_loading"] >= screen_margin) | ~full["converged"] | ~z["secure"]
        idx = list(np.nonzero(near)[0])
        while True:
            lo, hi = 0.0, 1.0
            while hi - lo > tol:
                mid = 0.5 * (lo + hi)
                if self._check(requests, mid * mix, allc, np.array(idx))[0].all():
                    lo = mid
                else:
                    hi = mid
            ok_lo, _ = self._check(requests, lo * mix, allc)
            if ok_lo.all():
                ok_hi, r_hi = self._check(requests, hi * mix, allc)
                return dict(t=lo, mw=lo * total, binding=self._binding(r_hi, ok_hi, allc), censored=False,
                            pre_existing_violations=pre)
            idx = sorted(set(idx) | set(np.nonzero(~ok_lo)[0]))

    def _binding(self, r, ok, allc):
        bad = np.nonzero(~ok)[0]
        if not len(bad):
            return None
        i = int(bad[np.argmax(r["max_loading"][bad])])
        c = allc[i]
        why = ("diverged" if not r["converged"][i] else "overload" if r["max_loading"][i] > 1 + 1e-9
               else "low voltage" if r["vmin"][i] < self.eng.v_band[0] else "high voltage")
        return dict(contingency=[self.eng.branches[b]["id"] for b in c] if c else "base",
                    reason=why, max_loading=float(r["max_loading"][i]), vmin=float(r["vmin"][i]), vmax=float(r["vmax"][i]))

    # --------------------------------------------------------------- studies
    def individual(self, requests, conts, tol=0.01):
        conts = self.keep(conts)
        out = []
        for r in requests:
            c = self.capacity([r], conts, tol=tol)
            out.append(dict(bus=r["bus"], kind=r["kind"], mw=r["mw"], capacity_mw=c["mw"], fits=c["t"] >= 1.0,
                            binding=c["binding"]))
        return out

    def joint(self, requests, conts, tol=0.01):
        return self.capacity(requests, self.keep(conts), tol=tol)

    def admit(self, requests, conts, order=None, screen=None):
        """All-or-nothing admission in a fixed order: order=None is largest first; pass a queue order for first-come.
        screen: optional Screen (same answer, fewer AC solves; see secure_screened)."""
        k = len(requests)
        conts = self.keep(conts)
        order = list(np.argsort([-r["mw"] for r in requests])) if order is None else list(order)
        a = np.zeros(k)
        for j in order:
            trial = a.copy(); trial[j] = 1.0
            if (self.secure(requests, trial, conts)[0] if screen is None
                    else self.secure_screened(requests, trial, conts, screen)):
                a = trial
        return dict(admitted=[int(j) for j in np.nonzero(a)[0]], mw=float(sum(requests[j]["mw"] for j in np.nonzero(a)[0])))

    def best_subset(self, requests, conts, max_k=10, screen=None):
        """Exact cluster decision: the subset with the most MW that passes, all-or-nothing per request.
        Subsets are tried in decreasing MW; the first that passes is optimal. Up to 2^K checks (K <= max_k).
        screen: optional Screen; same answer (tests/test_screen.py), most rejections found on a few cases."""
        k = len(requests)
        conts = self.keep(conts)
        if k > max_k:
            raise ValueError("too many requests for exact search")
        mw = np.array([r["mw"] for r in requests])
        subsets = sorted(range(1 << k), key=lambda m: -sum(mw[j] for j in range(k) if m >> j & 1))
        for n_checked, m in enumerate(subsets, 1):
            a = np.array([(m >> j) & 1 for j in range(k)], float)
            if m == 0 or (self.secure(requests, a, conts)[0] if screen is None
                          else self.secure_screened(requests, a, conts, screen)):
                return dict(admitted=[j for j in range(k) if m >> j & 1], mw=float(mw @ a), checks=n_checked)

    def bus_map(self, conts, kind="gen", mw_max=500.0, tol=0.02, buses=None):
        """Hosting capacity (MW, capped at mw_max) at each bus for one new request of `kind`."""
        conts = self.keep(conts)
        res = {}
        for b in (self.buses if buses is None else buses):
            c = self.capacity([dict(bus=b, mw=mw_max, kind=kind)], conts, tol=tol)
            res[int(b)] = dict(mw=c["mw"], capped=c.get("censored", False), binding=c["binding"])
        return res


# ------------------------------------------------------------------------------------------------- screened mode
class Screen:
    """Order in which to run the cases of [()] + conts: recent AC failures first (at most `keep`), then a static
    ranking (DC overload risk from gridengine.dc.Lodf), then everything else. Only the order changes, never the set."""

    def __init__(self, rank, keep=12):
        self.rank = [int(i) for i in rank]
        self.hot = []
        self.keep = keep

    def order(self, n):
        seen = set(self.hot)
        head = list(self.hot) + [i for i in self.rank if i not in seen]
        s2 = set(head)
        return head + [i for i in range(n) if i not in s2]

    def fail(self, idx):
        for i in list(idx)[:4]:
            i = int(i)
            if i in self.hot:
                self.hot.remove(i)
            self.hot.insert(0, i)
        del self.hot[self.keep:]

    def copy(self):
        s = Screen(self.rank, self.keep)
        s.hot = list(self.hot)
        return s


def _lodf(eng, conts):
    from . import dc
    cache = eng.__dict__.setdefault("_lodf", {})
    key = tuple(tuple(c) for c in conts)
    if key not in cache:
        cache.clear()
        cache[key] = dc.Lodf(eng.case, conts)
    return cache[key]


def _rkey(requests):
    return tuple((int(r["bus"]), float(r["mw"]), str(r["kind"])) for r in requests)


def _dc_rank(self, requests, conts, combos=None):
    """Indices into [()] + conts: the base case, then the no-request AC baseline's insecure cases (the incremental
    rule always has to look at them), then the rest by DC overload risk (incremental limit, as gridengine.dc) for the
    requests at full size: together, each alone, and all generation / all load together, unless `combos` given.

    The indices refer to the kept set (`self.keep(conts)`), the same list every search runs on, so a screen built
    from a raw set that still contains dropped outages lines up with the cases that are actually checked."""
    conts = self.keep(conts)
    k = len(requests)
    if combos is None:
        combos = [np.ones(k)] + [np.eye(k)[j] for j in range(k)]
        g = np.array([r["kind"] == "gen" for r in requests], float)
        if 0 < g.sum() < k:
            combos += [g, 1.0 - g]
    L = _lodf(self.eng, conts)
    score = L.excess(requests, combos)
    z = self._baseline([()] + list(conts))
    first = [int(i) for i in np.nonzero(~z["secure"])[0] if int(i) != 0]
    fs = set(first) | {0}
    return [0] + first + [int(i) for i in np.argsort(-score, kind="stable") if int(i) not in fs]


def _check_ordered(self, requests, scale, allc, order, sizes=(16, 64, 256, 1024)):
    """Full-set check in `order`, in growing chunks, stopping at the first chunk with a failing case. Returns
    (passed, failing indices). passed is True only after every case has run and passed."""
    order = list(order)
    assert len(order) == len(allc) and len(set(order)) == len(allc), "order must cover every case once"
    n = len(order)
    kf = self._known_fail(requests, scale, allc, order)
    if kf is not None:
        return False, [kf]
    bounds, b = [0], 0
    for sz in sizes:
        if b >= n:
            break
        b = min(n, b + sz); bounds.append(b)
    while b < n:
        b = min(n, b + sizes[-1]); bounds.append(b)
    for a, b in zip(bounds[:-1], bounds[1:]):
        idx = np.array(order[a:b], dtype=int)
        ok, _ = self._check(requests, scale, allc, idx)
        self.full_case_runs = getattr(self, "full_case_runs", 0) + len(idx)
        if not ok.all():
            return False, [int(i) for i in idx[~ok]]
    return True, []


def _secure_screened(self, requests, scale, conts, screen):
    """Same verdict as secure(requests, scale, conts)[0]; cases run in screen order with early exit. Verdicts are
    cached per (requests, scale, conts), so a set checked by one decision rule is free for the next."""
    conts = self.keep(conts)
    allc = [()] + list(conts)
    a = np.asarray(scale, float)
    key = (_rkey(requests), tuple(np.round(a, 12)), len(allc), hash(tuple(allc)))
    vc = self.__dict__.setdefault("_verdict", {})
    if key in vc:
        return vc[key]
    if not a.any():
        z = self._baseline(allc)          # zero injection is the baseline run itself
        v = bool(self._ok(z, z).all())
    else:
        v, bad = self._check_ordered(requests, a, allc, screen.order(len(allc)))
        if not v:
            screen.fail(bad)
    vc[key] = v
    return v


def _capacity_screened(self, requests, conts, mix=None, tol=0.01, screen=None, n_screen=64):
    """capacity() without the first full-set run: the full request is checked in screen order (early exit), then the
    bisection runs on the screened cases (the n_screen most at risk, the baseline's insecure cases, the base case and
    every case that has failed), then the answer is checked against the full set; if it fails there, the failing
    cases join the screen and the bisection continues below it. The returned t always passes the full set.
    `binding` is the worst failing case at hi among the screened cases (capacity() takes it from a full run at hi)."""
    k = len(requests)
    mix = np.ones(k) if mix is None else np.asarray(mix, float)
    conts = self.keep(conts)
    allc = [()] + list(conts)
    n = len(allc)
    total = float(sum(m * r["mw"] for m, r in zip(mix, requests)))
    z = self._baseline(allc)
    pre = int((~z["secure"]).sum())
    scr = Screen(self.dc_rank(requests, conts, combos=[mix])) if screen is None else screen
    order = scr.order(n)
    full = 1
    passed, bad = self._check_ordered(requests, mix, allc, order)
    if passed:
        return dict(t=1.0, mw=total, binding=None, censored=True, pre_existing_violations=pre, full_checks=full)
    scr.fail(bad)
    idx = sorted(set(order[:n_screen]) | set(int(i) for i in np.nonzero(~z["secure"])[0]) | {0} | set(bad))
    lo, hi = 0.0, 1.0
    while True:
        while hi - lo > tol:
            mid = 0.5 * (lo + hi)
            if self._check(requests, mid * mix, allc, np.array(idx))[0].all():
                lo = mid
            else:
                hi = mid
        if lo <= 0.0:
            passed = bool(self._ok(z, z).all())
        else:
            si = set(idx)
            passed, bad = self._check_ordered(requests, lo * mix, allc, list(idx) + [i for i in scr.order(n) if i not in si])
            full += 1
        if passed:
            ok_hi, r_hi = self._check(requests, hi * mix, allc, np.array(idx))
            return dict(t=lo, mw=lo * total, binding=self._binding(r_hi, ok_hi, [allc[i] for i in idx]), censored=False,
                        pre_existing_violations=pre, full_checks=full, binding_from="screen")
        if lo <= 0.0:
            return dict(t=0.0, mw=0.0, binding=None, censored=False, pre_existing_violations=pre, full_checks=full,
                        note="the no-request grid does not converge in some case")
        scr.fail(bad)
        idx = sorted(set(idx) | set(bad))
        hi, lo = lo, 0.0


def _individual_screened(self, requests, conts, tol=0.01, screen=None):
    """individual() through capacity_screened; each request gets its own DC ranking (plus the shared recent fails)."""
    conts = self.keep(conts)
    out = []
    for r in requests:
        sc = Screen(self.dc_rank([r], conts, combos=[np.ones(1)]))
        if screen is not None:
            sc.hot = list(screen.hot)
        c = self.capacity_screened([r], conts, tol=tol, screen=sc)
        out.append(dict(bus=r["bus"], kind=r["kind"], mw=r["mw"], capacity_mw=c["mw"], fits=c["t"] >= 1.0,
                        binding=c["binding"]))
    return out


CapacityStudy.dc_rank = _dc_rank
CapacityStudy._check_ordered = _check_ordered
CapacityStudy.secure_screened = _secure_screened
CapacityStudy.capacity_screened = _capacity_screened
CapacityStudy.individual_screened = _individual_screened
