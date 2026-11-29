"""Load a grid as MATPOWER-style arrays (bus, gen, branch, baseMVA) straight from a MATPOWER .m file in data/,
renumbered to 0..n-1. Reading MATPOWER directly (not through pandapower's model) keeps branch data exactly as
published; pandapower is used only as an independent cross-check in the tests."""
from __future__ import annotations

import copy
import os
import numpy as np

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
SHIFT_X_MAX = 0.03   # pu: phase-shifting branches below this reactance are stiff enough to stop PGM's Newton
CASES = ["case30", "case118", "case_ACTIVSg200", "case300", "case_ACTIVSg500", "case_ACTIVSg2000", "case_ACTIVSg10k",
         "case_ACTIVSg25k"]


def stiff_phase_shifters(case, x_max=SHIFT_X_MAX):
    """In-service branch rows that carry a phase shift across a reactance below x_max pu."""
    br = case["branch"]
    return np.nonzero((br[:, 10] > 0) & (br[:, 9] != 0) & (np.abs(br[:, 3]) < x_max))[0]


def drop_stiff_phase_shifts(case, x_max=SHIFT_X_MAX):
    """Copy of the case with BR_SHIFT set to 0 on the branches from stiff_phase_shifters, and those rows.

    ACTIVSg10k has five phase-shifting branches with 7.7 to 26 degree shifts across 0.001 to 0.024 pu reactance.
    Power Grid Model 1.13 fails on them from every start it offers (SparseMatrixError on the base case, and on four
    of the five branches one at a time), because a shift that large across an impedance that small needs the angle
    across the branch to be right in the first Newton step. The large-grid scripts call this, record the rows and
    measure the deviation from PYPOWER's solution of the unmodified case (results/shift_check_case_ACTIVSg10k.json).
    """
    c = copy.deepcopy(case)
    rows = stiff_phase_shifters(c, x_max)
    c["branch"][rows, 9] = 0.0
    return c, [int(r) for r in rows]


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
    return dict(name=name, baseMVA=float(cf.baseMVA), bus=bus, gen=gen, branch=br, bus_numbers=list(idx))
