"""Bounded, explicit operations for composing small scalar FITS/CSV catalogues."""
from __future__ import annotations

import csv
import math
import operator
import re
from pathlib import Path
from typing import Callable

import numpy as np
from astropy import units as u
from astropy.io import fits
from astropy.table import Column, MaskedColumn, Table, vstack
from scipy.spatial import cKDTree

MAX_ROWS = 300_000
MAX_BYTES = 96 * 1024**2
MAX_LIVE_BYTES = 256 * 1024**2
MAX_PAIRS = 1_000_000
SOURCE = ("aw_source", "aw_row")
COMPARE = {"eq": operator.eq, "ne": operator.ne, "lt": operator.lt, "le": operator.le,
           "gt": operator.gt, "ge": operator.ge}
_TOO_LARGE = "超出通用工具内存预算。请先缩小天区、列数或匹配半径，或使用大表专用任务。"


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _name(x):
    return isinstance(x, str) and bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,47}", x))


def _field(x):
    return isinstance(x, str) and x.isascii() and x.isprintable() and bool(x.strip())


def _check_step(step, known):
    op = step.get("op")
    _require(_name(step.get("in")) and step["in"] in known, "in 必须引用已存在的表")
    _require(_name(step.get("out")) and step["out"] not in known, "out 需要新的表别名")
    keys = {"op", "in", "out"}
    if op == "select":
        keys.add("columns")
        cols = step.get("columns")
        _require(isinstance(cols, list) and cols and all(map(_field, cols))
                 and len(set(cols)) == len(cols), "columns 应为无重复的非空列名列表")
    elif op == "rename":
        keys.add("mapping")
        m = step.get("mapping")
        _require(isinstance(m, dict) and m and all(map(_field, m)) and all(map(_field, m.values())),
                 "mapping 需要指定旧列名和新列名")
    elif op == "filter":
        keys.update(("column", "cmp"))
        _require(_field(step.get("column")), "缺少 column")
        cmp = step.get("cmp")
        _require(cmp in (*COMPARE, "missing", "valid"), "cmp 不支持表达式，请使用 eq/ne/lt/le/gt/ge/missing/valid")
        if cmp in COMPARE:
            keys.add("value")
            v = step.get("value")
            _require(isinstance(v, (str, int, float)) and
                     (not isinstance(v, float) or math.isfinite(v)), "value 需要文本或有限数值")
    elif op in ("stack", "join"):
        keys.add("right")
        _require(_name(step.get("right")) and step["right"] in known, "right 必须引用已存在的表")
        if op == "join":
            keys.update(("on", "how"))
            _require(step.get("how") in ("left", "inner", "anti"), "须指定 how=left/inner/anti")
            if step.get("on") == "sky":
                keys.update(("left_coords", "right_coords", "radius"))
                for k in ("left_coords", "right_coords"):
                    c = step.get(k)
                    _require(isinstance(c, list) and len(c) == 3 and all(map(_field, c[:2]))
                             and c[0] != c[1] and c[2] in ("deg", "rad"),
                             f"{k} 应为 [赤经列, 赤纬列, deg 或 rad]")
                r = step.get("radius")
                _require(type(r) in (float, int) and 0 < r <= 648000, "radius 需为 (0,648000] 角秒")
            else:
                _require(step.get("on") == "id", "须指定 on=sky/id")
                keys.update(("left_key", "right_key"))
                _require(_field(step.get("left_key")) and _field(step.get("right_key")), "缺少标识符列")
            if step["how"] != "anti":
                keys.update(("policy", "prefix"))
                _require(step.get("policy") in ("all", "unique") or
                         (step["on"] == "sky" and step.get("policy") == "nearest"),
                         "须指定 policy=all/unique，位置匹配还可用 nearest")
                _require(_name(step.get("prefix", "r_")), "prefix 需为以字母开头的 ASCII 标识符")
    else:
        raise ValueError(f"未知操作 {op!r}")
    _require(set(step) <= keys, f"{op} 中存在不适用的参数 {set(step)-keys}")


def validate(cfg: dict) -> None:
    """Check the recipe structure without opening the inputs."""
    files, steps = cfg.get("files"), cfg.get("steps")
    _require(isinstance(files, dict) and files and all(map(_name, files))
             and all(isinstance(p, (str, Path)) and str(p).strip() for p in files.values()),
             "files 需要文件别名（英文字母开头，仅字母数字下划线）和路径")
    _require(isinstance(steps, list) and steps, "需要至少一个 steps 操作")
    known = set(files)
    for i, step in enumerate(steps, 1):
        _require(isinstance(step, dict), f"第 {i} 步需要 JSON 对象")
        try:
            _check_step(step, known)
        except ValueError as exc:
            raise ValueError(f"第 {i} 步：{exc}") from exc
        known.add(step["out"])


def _csv_column(name, data):
    # Preserve opaque identifiers and leading zeros, even when all characters are digits.
    mask = np.array([not s for s in data], dtype=bool)
    present = [s for s in data if s]
    dtype = None
    if present and not name.lower().endswith(("id", "name")):
        if not any(re.fullmatch(r"[+-]?(?:0\d+|\d{16,})", s) for s in present):
            try:
                dtype = np.int64 if all(re.fullmatch(r"[+-]?\d+", s) for s in present) else np.float64
                vals = np.asarray([s or "0" for s in data], dtype=dtype)
            except (ValueError, OverflowError):
                dtype = None
    if dtype is None:
        width = max(map(len, present), default=1)
        _require(width * len(data) <= MAX_BYTES, _TOO_LARGE)
        _require(all(x.isascii() for x in present), f"列 {name} 包含 FITS 字符串不支持的非 ASCII 数据")
        vals = np.asarray(data, dtype=f"S{width}")
    return MaskedColumn(vals, name=name, mask=mask, copy=False)


def _check_columns(names):
    _require(all(map(_field, names)) and len(set(n.lower() for n in names)) == len(names),
             "存在空白、非 ASCII 或不区分大小写后重复的列名")


def _read(path, alias):
    _require(path.stat().st_size <= MAX_BYTES, _TOO_LARGE)
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as src:
            reader = csv.reader(src)
            fields = next(reader, [])
            _require(fields, f"{path.name} 未提供 CSV 表头")
            _check_columns(fields)
            data = {name: [] for name in fields}
            for i, row in enumerate((row for row in reader if row), 1):
                _require(i <= MAX_ROWS and i * len(fields) <= 3_000_000, _TOO_LARGE)
                _require(len(row) == len(fields), f"{path.name} 第 {i} 条记录的列数与表头不符")
                for col, val in zip(data.values(), row):
                    col.append(val.strip())
            t = Table()
            for name in fields:
                t.add_column(_csv_column(name, data.pop(name)), copy=False)
                _check_size(len(t), _width(t))
    else:
        with fits.open(path, memmap=False) as hdus:
            tables = [h for h in hdus if isinstance(h, (fits.BinTableHDU, fits.TableHDU))]
            _require(len(tables) == 1, "FITS 必须包含唯一的表扩展，请先选定并提取目标 HDU")
            hdu = tables[0]
            _require(hdu.header["NAXIS2"] <= MAX_ROWS and hdu.size <= MAX_BYTES, _TOO_LARGE)
            _check_columns(hdu.columns.names)
            t = Table.read(hdu, format="fits", character_as_bytes=True)
            t.meta.clear()
    # Previous compose results can themselves be used as inputs.
    for key in t.colnames:
        if key.lower() in SOURCE:
            existing = {n.lower() for n in t.colnames}
            new_name = "prior_" + key
            while new_name.lower() in existing:
                new_name = "prior_" + new_name
            t.rename_column(key, new_name)
    for c in t.itercols():
        _require(c.ndim == 1 and c.dtype.kind in "iufbSU", f"请先提取标量列，暂不支持 {c.name} 的类型")
    t["aw_source"] = np.full(len(t), alias, dtype=f"S{len(alias)}")
    t["aw_row"] = np.arange(1, len(t)+1, dtype=np.int64)
    return t


def _col(t, name):
    _require(name in t.colnames, f"找不到列 {name}，可用列为 {t.colnames}")
    return t[name]


def _valid(c):
    valid = ~np.ma.getmaskarray(c)
    if c.dtype.kind == "f":
        valid &= np.isfinite(np.asarray(c))
    elif c.dtype.kind in "SU":
        valid &= np.char.str_len(np.char.strip(np.asarray(c))) > 0
    return valid


def _filter(t, step):
    c = _col(t, step["column"])
    valid = _valid(c)
    cmp = step["cmp"]
    if cmp in COMPARE:
        value = step["value"]
        if c.dtype.kind in "SU":
            _require(isinstance(value, str), f"{c.name} 是文本，请把比较值写成字符串")
            if c.dtype.kind == "S":
                value = value.encode("ascii")
        else:
            _require(not isinstance(value, str), f"{c.name} 应与数值比较")
        valid &= COMPARE[cmp](np.asarray(c), value)
    return t[~valid if cmp == "missing" else valid]


def _xyz(t, coords):
    values = []
    unit = u.Unit(coords[2])
    for name, limit in zip(coords[:2], (360.0, 90.0)):
        c = _col(t, name)
        _require(c.unit is None or c.unit == unit, f"{name} 表头单位 {c.unit} 与配置 {unit} 不一致")
        _require(_valid(c).all(), f"坐标列 {name} 含缺测值，请先筛选")
        x = unit.to(u.rad, np.asarray(c, dtype=float))
        valid = ((x >= 0) & (x < 2*np.pi)) if limit == 360 else abs(x) <= np.pi/2
        _require(valid.all(), f"坐标列 {name} 超出范围")
        values.append(x)
    a, d = values
    return np.column_stack([np.cos(d)*np.cos(a), np.cos(d)*np.sin(a), np.sin(d)])


def _sky_pairs(left, right, step):
    x = _xyz(left, step["left_coords"])
    y = _xyz(right, step["right_coords"])
    chord = 2 * math.sin(math.radians(step["radius"]/3600) / 2) + 2e-15
    tree = cKDTree(y)
    counts = tree.query_ball_point(x, chord, return_length=True)
    _require(counts.sum() <= MAX_PAIRS, _TOO_LARGE)
    if not counts.sum():
        return np.array([], dtype=int), np.array([], dtype=int), np.array([], dtype=float)
    i = np.repeat(np.arange(len(x)), counts)
    j = np.concatenate(tree.query_ball_point(x[counts > 0], chord)).astype(int)
    d = np.rad2deg(np.arctan2(np.linalg.norm(np.cross(x[i], y[j]), axis=1),
                               np.einsum("ij,ij->i", x[i], y[j]))) * 3600
    keep = d <= step["radius"] + 1e-10
    return i[keep], j[keep], d[keep]


def _id_pairs(left, right, step):
    a, b = _col(left, step["left_key"]), _col(right, step["right_key"])
    _require(all(c.dtype.kind in "iuSU" for c in [a, b]), "标识符列必须为整数或文本，不能使用浮点数")
    ai, bi = np.flatnonzero(_valid(a)), np.flatnonzero(_valid(b))
    keys = np.char.strip(np.asarray(a)[ai].astype(str))
    targets = np.char.strip(np.asarray(b)[bi].astype(str))
    order = np.argsort(targets, kind="stable")
    values = targets[order]
    start = np.searchsorted(values, keys)
    counts = np.searchsorted(values, keys, side="right") - start
    n = counts.sum()
    _require(n <= MAX_PAIRS, _TOO_LARGE)
    i = np.repeat(ai, counts)
    # Expand each equal range in sorted targets, preserving the original right row order.
    offsets = np.arange(n) - np.repeat(counts.cumsum() - counts, counts)
    j = bi[order[np.repeat(start, counts) + offsets]]
    return i, j, None


def _width(t):
    return sum(c.dtype.itemsize + 1 for c in t.itercols())


def _check_size(n, width):
    _require(n <= MAX_ROWS and n*width <= MAX_BYTES, _TOO_LARGE)


def _join(left, right, step, stats):
    i, j, dist = (_sky_pairs if step["on"] == "sky" else _id_pairs)(left, right, step)
    counts = np.bincount(i, minlength=len(left))
    stats.update(pairs=len(i), unmatched=int((counts == 0).sum()), single=int((counts == 1).sum()),
                 multiple=int((counts > 1).sum()), reused_right=int((np.bincount(j) > 1).sum()))
    if step["how"] == "anti":
        return left[counts == 0]
    prefix = step.get("prefix", "r_")
    names = [prefix + n for n in right.colnames]
    aux = [prefix+"nmatch"]
    if step["on"] == "sky":
        aux.append(prefix+"sep_arcsec")
    _check_columns(left.colnames + names + aux)
    if dist is None:
        dist = np.zeros(len(i))
    order = np.lexsort((j, dist, i))
    i, j, dist = i[order], j[order], dist[order]
    if step["policy"] == "unique":
        selected = counts[i] == 1
    elif step["policy"] == "nearest":
        selected = np.diff(i, prepend=-1) != 0
        if len(i) > 1:
            tied = (i[1:] == i[:-1]) & (np.abs(np.diff(dist)) <= 1e-10)
            selected[:-1] &= ~tied
    else:
        selected = np.ones(len(i), dtype=bool)
    i, j, dist = i[selected], j[selected], dist[selected]
    stats["selected_pairs"] = len(i)
    if step["how"] == "left":
        absent = np.flatnonzero(np.bincount(i, minlength=len(left)) == 0)
        i = np.concatenate([i, absent])
        j = np.concatenate([j, np.full(len(absent), -1, dtype=int)])
        dist = np.concatenate([dist, np.full(len(absent), np.nan)])
        order = np.argsort(i, kind="stable")
        i, j, dist = i[order], j[order], dist[order]
    _check_size(len(i), _width(left)+_width(right)+16)
    result = left[i]
    for col, name in zip(right.itercols(), names):
        # FITS logic fields have no portable null. Encode false/true as 0/1.
        if col.dtype.kind == "b" and step["how"] == "left":
            col = col.astype(np.int16)
        if len(col):
            c = MaskedColumn(col[np.maximum(j, 0)], name=name)
            c.mask |= j < 0
        else:
            c = MaskedColumn(np.zeros(len(i), dtype=col.dtype), name=name,
                             mask=True, unit=col.unit)
        result.add_column(c, copy=False)
    result[prefix+"nmatch"] = counts[i]
    if step["on"] == "sky":
        result[prefix+"sep_arcsec"] = MaskedColumn(dist, mask=j < 0, unit=u.arcsec)
    return result


def _stack(left, right):
    _require(set(left.colnames) == set(right.colnames), "纵向合并需同名列，请先 select 或 rename")
    for name in left.colnames:
        a, b = left[name], right[name]
        _require(a.unit == b.unit, f"列 {name} 单位不同，请先统一")
        _require(a.dtype.kind == b.dtype.kind, f"列 {name} 类型不同，合并可能损失精度")
    width = sum(max(left[k].dtype.itemsize, right[k].dtype.itemsize)+1 for k in left.colnames)
    _check_size(len(left)+len(right), width)
    return vstack([left, right], join_type="exact", metadata_conflicts="silent")


def _write(t, path):
    t = Table(t, copy=False)
    for key in t.colnames:
        c = t[key]
        if not hasattr(c, "mask"):
            continue
        if not c.mask.any():
            # An implicit FITS TNULL=999999 can otherwise hide a genuine value.
            t.replace_column(key, Column(c, copy=False), copy=False)
            continue
        # For scaled unsigned FITS columns, readers disagree on whether TNULL
        # precedes TZERO. Use standard signed storage, or decimal text for uint64.
        if c.dtype.kind == "u" and c.dtype.itemsize > 1:
            if c.dtype.itemsize == 8 and np.any(c.compressed() > np.iinfo(np.int64).max):
                c = MaskedColumn(np.asarray(c).astype("S20"), mask=c.mask, name=key,
                                 unit=c.unit, description=c.description)
            else:
                c = c.astype(np.int64)
            t.replace_column(key, c, copy=False)
            c = t[key]
        if c.dtype.kind in "iu":
            valid = np.unique(c.compressed())
            minimum = np.iinfo(c.dtype).min
            _require(len(valid) < 2**(c.dtype.itemsize*8), f"列 {c.name} 无可用整数空值标记")
            fill = int(minimum)
            for v in valid:
                if int(v) != fill:
                    break
                fill += 1
            c.fill_value = fill
        elif c.dtype.kind in "SU":
            c.fill_value = ""
        elif c.dtype.kind == "f":
            c.fill_value = np.nan
        else:
            raise ValueError(f"无法无损写出带缺失值的列 {c.name}")
    t.write(path, format="fits", overwrite=False)


def execute(cfg: dict, out: Path, log: Callable[[str], None]) -> dict:
    validate(cfg)
    tables, inputs, audit = {}, {}, []
    steps = cfg["steps"]
    last_use = {s[k]: i for i, s in enumerate(steps) for k in ("in", "right") if k in s}
    for idx, step in enumerate(steps):
        for alias in (step["in"], step.get("right")):
            if alias and alias not in tables:
                tables[alias] = _read(Path(cfg["files"][alias]), alias)
                inputs[alias] = len(tables[alias])
        _require(sum(len(t)*_width(t) for t in tables.values()) <= MAX_LIVE_BYTES, _TOO_LARGE)
        left = tables[step["in"]]
        op, name = step["op"], step["out"]
        stat = {"op": op, "out": name, "input_rows": len(left)}
        if op == "filter":
            result = _filter(left, step)
        elif op == "select":
            cols = list(step["columns"])
            _require(all(n in left.colnames for n in cols), f"列名不存在，可用列为 {left.colnames}")
            result = left[cols+[n for n in SOURCE if n not in cols]]
        elif op == "rename":
            mapping = step["mapping"]
            _require(set(mapping) <= set(left.colnames)-set(SOURCE), "旧列名不存在或试图更改来源列")
            _check_columns([mapping.get(n, n) for n in left.colnames])
            result = left.copy()
            result.rename_columns(list(mapping), list(mapping.values()))
        else:
            right = tables[step["right"]]
            stat["right_rows"] = len(right)
            result = _stack(left, right) if op == "stack" else _join(left, right, step, stat)
        stat["rows"] = len(result)
        audit.append(stat)
        log(f"{op} -> {name}: {len(result)} rows")
        if cfg.get("keep") and idx+1 < len(steps):
            dest = out/"intermediate"
            dest.mkdir(exist_ok=True)
            _write(result, dest/f"{idx+1:03d}_{name}.fits")
        tables[name] = result
        tables = {key: t for key, t in tables.items() if last_use.get(key, -1) > idx}
    _write(result, out/"result.fits")
    return {"rows": len(result), "columns": result.colnames, "inputs": inputs, "steps": audit}
