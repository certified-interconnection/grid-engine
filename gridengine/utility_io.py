"""Utility inputs: a network model in the format a planner actually has, the planner's own (authorized) contingency
list, and the queue's requests.

Networks
    .m / .mat           MATPOWER
    .raw / .RAW         PSS/E (v33 to v35), read with PowSyBl (pypowsybl), the open-source grid toolkit used by
                        European TSOs
    .xml / .zip (CGMES), .uct (UCTE), .dgs (PowerFactory)   also through PowSyBl
  Every format is converted to the MATPOWER arrays the engine runs on, keeping the planner's own bus numbers and each
  branch's identity (from bus, to bus, circuit id), so a contingency file written against the original model maps
  onto exactly the right branches.

Contingencies
    PSS/E .con          CONTINGENCY <name> ... END blocks with OPEN/TRIP/DISCONNECT BRANCH|LINE FROM BUS i TO BUS j
                        [CIRCUIT c], and DISCONNECT BUS n (every branch at the bus, a P2-style bus outage)
    .csv                columns: name, from_bus, to_bus, ckt  (one row per branch; rows sharing a name are one
                        contingency)
  Anything the engine can't represent yet (generator or load trips, switched-shunt and HVDC actions) is not dropped
  silently: it is returned in `unsupported`, with the contingency it came from, so a study report can list it.

Requests
    .csv                columns: name, bus, mw, kind   (kind = gen or load; bus = the planner's bus number)
"""
from __future__ import annotations

import csv
import os
import re
import tempfile

import numpy as np

BUS_RE = re.compile(r"^VL[-_]?(\d+)(?:_\d+)?$")
BRANCH_RE = re.compile(r"^[LT]-(\d+)-(\d+)-([^-]+)$")


def _norm_ckt(c):
    c = str(c).strip().strip("'\"").strip()
    return c.lstrip("0") or "0"


def _finish(name, baseMVA, bus, gen, br, keys):
    """Renumber buses to 0..n-1 as load_case does; keep the original numbers and branch keys."""
    bus = np.asarray(bus, float).copy(); gen = np.asarray(gen, float).copy(); br = np.asarray(br, float).copy()
    idx = {int(b): i for i, b in enumerate(bus[:, 0])}
    numbers = [int(b) for b in bus[:, 0]]
    bus[:, 0] = np.arange(len(bus))
    gen[:, 0] = [idx[int(b)] for b in gen[:, 0]]
    br[:, 0] = [idx[int(b)] for b in br[:, 0]]
    br[:, 1] = [idx[int(b)] for b in br[:, 1]]
    return dict(name=name, baseMVA=float(baseMVA), bus=bus, gen=gen, branch=br, bus_numbers=numbers, branch_keys=keys)


def _parallel_keys(br):
    """Branch keys for a MATPOWER file: circuit = 1, 2, ... in file order among branches between the same two buses."""
    seen, keys = {}, []
    for f, t in br[:, :2].astype(int):
        k = (min(f, t), max(f, t)); seen[k] = seen.get(k, 0) + 1
        keys.append((int(f), int(t), str(seen[k])))
    return keys


def load_network(path: str):
    """Load a network file into the engine's case format (see module docstring)."""
    name = os.path.splitext(os.path.basename(path))[0]
    ext = os.path.splitext(path)[1].lower()
    if ext == ".m":
        from matpowercaseframes import CaseFrames
        cf = CaseFrames(path)
        br = cf.branch.values.astype(float)
        return _finish(name, cf.baseMVA, cf.bus.values, cf.gen.values, br, _parallel_keys(br))
    if ext == ".mat":
        import scipy.io as sio
        m = sio.loadmat(path, squeeze_me=True, struct_as_record=False)["mpc"]
        br = np.atleast_2d(m.branch).astype(float)
        return _finish(name, m.baseMVA, np.atleast_2d(m.bus), np.atleast_2d(m.gen), br, _parallel_keys(br))
    import pypowsybl as pp
    import scipy.io as sio
    net = pp.network.load(path)
    lines, trafos = net.get_lines(), net.get_2_windings_transformers()
    if len(net.get_3_windings_transformers()):
        raise NotImplementedError("three-winding transformers: not handled yet (convert to a star equivalent first)")
    if len(net.get_hvdc_lines()):
        raise NotImplementedError("HVDC lines: not handled yet")
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "net")
        net.save(out, format="MATPOWER")
        m = sio.loadmat(out + ".mat", squeeze_me=True, struct_as_record=False)["mpc"]
    br = np.atleast_2d(m.branch).astype(float)
    ids = list(lines.index) + list(trafos.index)
    if len(ids) != len(br):
        raise ValueError(f"branch count mismatch: {len(ids)} lines+transformers vs {len(br)} MATPOWER branches")
    keys = []
    for k, (bid, row) in enumerate(zip(ids, br)):
        mm = BRANCH_RE.match(str(bid))
        f, t = int(row[0]), int(row[1])
        if mm and {int(mm.group(1)), int(mm.group(2))} == {f, t}:
            keys.append((f, t, _norm_ckt(mm.group(3))))
        else:  # ids from formats without PSS/E-style names: fall back to the order among parallels
            keys.append(None)
    if any(k is None for k in keys):
        fb = _parallel_keys(br)
        keys = [k if k is not None else fb[i] for i, k in enumerate(keys)]
    return _finish(name, m.baseMVA, np.atleast_2d(m.bus), np.atleast_2d(m.gen), br, keys)


def engine_index(case):
    """Map from case branch row to the engine's branch index (the engine keeps in-service branches in file order)."""
    on = np.nonzero(case["branch"][:, 10] > 0)[0]
    return {int(r): i for i, r in enumerate(on)}


def _lookup(case):
    num = {n: i for i, n in enumerate(case["bus_numbers"])}
    by_pair = {}
    for r, (f, t, c) in enumerate(case["branch_keys"]):
        by_pair.setdefault((min(f, t), max(f, t)), []).append((c, r))
    return num, by_pair


def _resolve(case, f, t, ckt, by_pair):
    cands = by_pair.get((min(f, t), max(f, t)), [])
    if not cands:
        raise KeyError(f"no branch between buses {f} and {t}")
    if ckt is None:
        if len(cands) > 1:
            raise KeyError(f"buses {f}-{t} have {len(cands)} circuits; the contingency must name one")
        return cands[0][1]
    for c, r in cands:
        if c == _norm_ckt(ckt):
            return r
    raise KeyError(f"no circuit {ckt!r} between buses {f} and {t} (have {[c for c, _ in cands]})")


BR_LINE = re.compile(r"^(?:OPEN|TRIP|DISCONNECT)\s+(?:BRANCH|LINE)\s+FROM\s+BUS\s+(\d+)\s+TO\s+BUS\s+(\d+)(?:\s+(?:CIRCUIT|CKT)\s+'?([^'\s]+)'?)?",
                     re.I)
BUS_LINE = re.compile(r"^(?:DISCONNECT|TRIP)\s+BUS\s+(\d+)", re.I)


def read_contingencies(path: str, case):
    """Read a contingency file into engine contingencies.

    Returns dict(contingencies=[tuple of engine branch indices], names=[...], unsupported=[(name, line)],
    errors=[(name, message)]). Contingencies that touch an out-of-service branch keep only the in-service ones;
    a contingency with no in-service branch left is reported in errors."""
    num, by_pair = _lookup(case)
    eng = engine_index(case)
    blocks = []
    if path.lower().endswith(".csv"):
        rows = list(csv.DictReader(open(path, newline="")))
        order, grp = [], {}
        for r in rows:
            nm = r["name"]
            if nm not in grp:
                grp[nm] = []; order.append(nm)
            grp[nm].append(("branch", int(r["from_bus"]), int(r["to_bus"]), r.get("ckt") or None))
        blocks = [(nm, grp[nm], []) for nm in order]
    else:
        cur = None
        for raw in open(path, encoding="utf-8", errors="replace"):
            line = raw.split("/*")[0].split("//")[0].strip()
            if not line:
                continue
            up = line.upper()
            if up.startswith("CONTINGENCY"):
                cur = (line.split(None, 1)[1].strip() if len(line.split(None, 1)) > 1 else f"C{len(blocks) + 1}", [], [])
                continue
            if up == "END":
                if cur is not None:
                    blocks.append(cur); cur = None
                continue
            if cur is None:
                continue
            m = BR_LINE.match(line)
            if m:
                cur[1].append(("branch", int(m.group(1)), int(m.group(2)), m.group(3)))
                continue
            m = BUS_LINE.match(line)
            if m:
                cur[1].append(("bus", int(m.group(1))))
                continue
            cur[2].append(line)
    out = dict(contingencies=[], names=[], unsupported=[], errors=[])
    for nm, items, other in blocks:
        rows = set()
        try:
            for it in items:
                if it[0] == "branch":
                    rows.add(_resolve(case, it[1], it[2], it[3], by_pair))
                else:
                    b = it[1]
                    if b not in num:
                        raise KeyError(f"no bus {b}")
                    rows.update(r for r, (f, t, _) in enumerate(case["branch_keys"]) if b in (f, t))
        except KeyError as e:
            out["errors"].append((nm, str(e).strip("'\""))); continue
        for o in other:
            out["unsupported"].append((nm, o))
        idx = tuple(sorted(eng[r] for r in rows if r in eng))
        if not idx:
            if not other:
                out["errors"].append((nm, "no in-service branch left to open"))
            continue
        out["contingencies"].append(idx); out["names"].append(nm)
    return out


def write_con(path: str, case, contingencies, names=None):
    """Write engine contingencies as a PSS/E .con file (used to build test fixtures and to hand a list back)."""
    rows = np.nonzero(case["branch"][:, 10] > 0)[0]
    with open(path, "w") as fh:
        for k, c in enumerate(contingencies):
            fh.write(f"CONTINGENCY {names[k] if names else 'C' + str(k + 1)}\n")
            for bi in c:
                f, t, ck = case["branch_keys"][int(rows[bi])]
                fh.write(f" OPEN BRANCH FROM BUS {f} TO BUS {t} CIRCUIT {ck}\n")
            fh.write("END\n")
        fh.write("END\n")


def read_requests(path: str, case):
    """Queue requests from a CSV (name, bus, mw, kind) into engine requests (bus = engine index)."""
    num = {n: i for i, n in enumerate(case["bus_numbers"])}
    out = []
    for r in csv.DictReader(open(path, newline="")):
        b = int(r["bus"])
        if b not in num:
            raise KeyError(f"request {r.get('name')}: no bus {b} in the network")
        kind = (r.get("kind") or "gen").strip().lower()
        if kind not in ("gen", "load"):
            raise ValueError(f"request {r.get('name')}: kind must be gen or load, not {kind!r}")
        out.append(dict(name=r.get("name") or f"R{len(out) + 1}", bus=num[b], mw=float(r["mw"]), kind=kind))
    return out
