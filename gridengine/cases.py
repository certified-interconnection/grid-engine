"""Load a grid as MATPOWER-style arrays (bus, gen, branch, baseMVA) straight from a MATPOWER .m file in data/,
renumbered to 0..n-1. Reading MATPOWER directly (not through pandapower's model) keeps branch data exactly as
published; pandapower is used only as an independent cross-check in the tests."""
from __future__ import annotations

import copy
import os
import numpy as np

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
CASES = ["case30", "case118", "case_ACTIVSg200", "case300", "case_ACTIVSg500", "case_ACTIVSg2000", "case_ACTIVSg10k",
         "case_ACTIVSg25k"]


def reference_angles(case):
    """DC load-flow angle field of the case, in degrees with the slack at 0 (one sparse solve, no iteration)."""
    import scipy.sparse as sp
    import scipy.sparse.linalg as spla
    from . import dc
    d = dc._parts(case)
    f, t, b, s, nb, ref = d["f"], d["t"], d["b"], d["shift"], d["nb"], d["ref"]
    B = sp.coo_matrix((np.r_[b, b, -b, -b], (np.r_[f, t, f, t], np.r_[f, t, t, f])), shape=(nb, nb)).tocsc()
    sh = np.zeros(nb)
    np.add.at(sh, f, -b * s)
    np.add.at(sh, t, b * s)
    rhs = d["p"] - sh
    idx = np.r_[0:ref, ref + 1:nb]
    th = np.zeros(nb)
    th[idx] = spla.splu(B[idx][:, idx]).solve(rhs[idx])
    return np.rad2deg(th)


def reparameterize_shifts(case, a0=None):
    """Copy of the case whose phase shifts absorb a reference angle field, and that field.

    Only angle differences enter a branch: a branch sees (theta_f - theta_t - shift). Writing the solution angle as
    a = a0 + a_new and setting shift_new = shift - (a0_f - a0_t) leaves every branch equation exactly as it was, so
    the AC model, its flows and its losses are unchanged; a power flow of the returned case has angles a_new, and its
    voltages are the original ones rotated by -a0 (flows do not change, so reported angles are a_new + a0).

    This is exact but it does NOT rescue ACTIVSg10k in Power Grid Model 1.13.217. ACTIVSg10k has five phase-shifting
    branches (7.7 to 26 degrees) across 0.001 to 0.024 pu reactance: from a flat start the mismatch across those
    branches is tens of thousands of MW and Power Grid Model's Newton raises SparseMatrixError. Reparameterizing with
    a0 from reference_angles, or with PYPOWER's own solved angles, still raises SparseMatrixError (measured in
    results/large_probe.json; re-measured with the engine itself on 2026-11-30), so that grid has no engine result.
    Zeroing the shifts is not equivalent: it moved voltages by 0.043 pu and flows by 4.8 GVA. ACTIVSg25k has no phase
    shift and converges from a flat start; for it this function only improves the start.

    Also moves the start closer on grids without shifts (the returned angles are then a0 + the original ones).
    """
    c = copy.deepcopy(case)
    a0 = reference_angles(case) if a0 is None else np.asarray(a0, float)
    on = np.nonzero(c["branch"][:, 10] > 0)[0]
    f = c["branch"][on, 0].astype(int)
    t = c["branch"][on, 1].astype(int)
    d = c["branch"][on, 9] - (a0[f] - a0[t])
    c["branch"][on, 9] = (d + 180.0) % 360.0 - 180.0
    return c, a0


def load_case(name: str):
    from matpowercaseframes import CaseFrames
    path = os.path.join(DATA, name + ".m")
    if not os.path.exists(path):
        raise ValueError(f"no MATPOWER file for {name!r} in data/ (have: {CASES})")
    cf = CaseFrames(path)
    bus = cf.bus.values.astype(float).copy()
    gen = cf.gen.values.astype(float).copy()
    br = cf.branch.values.astype(float).copy()
    idx = {int(b): i for i, b in enumerate(bus[:, 0])}
    bus[:, 0] = np.arange(len(bus))
    gen[:, 0] = [idx[int(b)] for b in gen[:, 0]]
    br[:, 0] = [idx[int(b)] for b in br[:, 0]]
    br[:, 1] = [idx[int(b)] for b in br[:, 1]]
    out = dict(name=name, baseMVA=float(cf.baseMVA), bus=bus, gen=gen, branch=br, bus_numbers=list(idx))
    try:
        gc = getattr(cf, "gencost", None)
    except Exception:
        gc = None
    if gc is not None:   # MATPOWER cost table, one row per gen row (used only by the merit-order redispatch option)
        out["gencost"] = gc.values.astype(float).copy()
    return out
