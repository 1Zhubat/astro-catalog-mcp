"""Gaia DR3 position matching. Main rows and all candidate pairs remain separate."""
import math
from pathlib import Path

import numpy as np
import astropy.units as u
from astropy.table import Table, MaskedColumn

from . import sky
from .gaia_online import normalize, cone_values
from .planning import NeedChoice


def values(table, name):
    return np.ma.asarray(table[name], dtype=float).filled(np.nan)


def local(path, ra, dec, degrees):
    t = Table.read(path, **({"format": "ascii.csv", "guess": False}
                            if Path(path).suffix.lower() == ".csv" else {}))
    if not len(t):
        raise ValueError("空主表。")
    if ra == dec:
        raise ValueError("请指定不同的 RA 和 Dec 列。")
    for old, new in [(ra, "ra"), (dec, "dec")]:
        if old not in t.colnames:
            raise ValueError(f"未找到坐标列 {old}，请指定 --ra / --dec。")
        if t[old].unit is None and not degrees:
            raise NeedChoice("坐标列未注明单位。核实为 ICRS 度后指定 --degrees。")
        if t[old].unit is not None and t[old].unit != u.deg:
            raise ValueError("请先将主表坐标转换为 ICRS 度。")
        if old != new:
            t.rename_column(old, new)
        t[new].unit = u.deg
    if t.meta.get("RADESYS", "ICRS").strip().upper() not in ("", "ICRS"):
        raise ValueError("需先将主表坐标转换至 ICRS。")
    sky.inside(values(t, "ra"), values(t, "dec"), None)
    return t


def extent(t, ra, dec, radius):
    return float(np.max(sky.separation(values(t, "ra"), values(t, "dec"),
                                       np.full(len(t), ra), np.full(len(t), dec)))) / 3600 + radius / 3600


def cover(t, radius, cone=None):
    if not 0 < radius <= 648000:
        raise ValueError("匹配半径须为 0 至 648000 之间的正数，单位为角秒。")
    if cone is None:
        # Minimise the longitude span across 0/360. Round the *region*, never send a row list.
        x, y = np.sort(values(t, "ra")), values(t, "dec")
        k = int(np.argmax(np.diff(x, append=x[0] + 360)))
        start = x[(k + 1) % len(x)]
        ra = round(float(start + ((x[k] - start) % 360) / 2), 2) % 360
        dec = round(float((np.min(y) + np.max(y)) / 2), 2)
        r = (math.ceil(extent(t, ra, dec, radius) * 100) + 1) / 100
        if r > 5:
            raise NeedChoice("主表跨度较大，请按天区分批，或用 --cone 明确检索范围。")
    else:
        ra, dec, r = cone_values(cone)
        if extent(t, ra, dec, radius) > r + 1e-12:
            raise ValueError("Gaia 检索圆未覆盖主表及匹配外边界。请增大检索范围后重查。")
    return [ra, dec, r]


def validate(cfg):
    if set(cfg["files"]) != {"local", "gaia"} or cfg["policy"] != "nearest" or cfg["method"] != "sky":
        raise ValueError("Gaia 匹配需要主表和 DR3 检索结果。")
    if not 0 < cfg["radius"] <= 648000:
        raise ValueError("匹配半径无效。")
    cone_values(cfg["cone"])


def match(t, g, radius, chunk=100000):
    def coords(table):
        return np.rec.fromarrays([values(table, "ra"), values(table, "dec")], names="RA,DEC")
    batches, total = [], 0
    for batch in sky.pairs(coords(t), coords(g), radius, chunk):
        total += len(batch[0])
        if total > 1_000_000:
            raise ValueError("候选对超过 100 万，请按主表分批匹配。")
        batches.append(batch)
    if batches:
        i, j, d = [np.concatenate(arrays) for arrays in zip(*batches)]
        order = np.lexsort((g["source_id"][j], d, i))
        i, j, d = i[order], j[order], d[order]
    else:
        i, j, d = np.empty(0, int), np.empty(0, int), np.empty(0)
    counts = np.bincount(i, minlength=len(t))
    reverse = np.bincount(j, minlength=len(g))
    found = counts > 0
    first = np.flatnonzero(np.diff(i, prepend=-1) != 0)
    best = j[first]
    rank = np.arange(len(i)) - np.repeat(first, counts[found]) + 1
    n_local = np.zeros(len(t), dtype=np.int64)
    n_local[found] = reverse[best]
    dist = np.full(len(t), np.nan)
    dist[found] = d[first]
    result = t.copy()
    candidates = t[i]
    reserved = {"local_row", "matched", "status", "n_gaia", "n_local", "sep_arcsec", "rank"}
    mapped = {key: "gaia_" + key if key in ("ra", "dec") else key for key in g.colnames}
    clash = (reserved | set(mapped.values())) & {name.lower() for name in t.colnames}
    if clash:
        raise ValueError(f"请先重命名冲突列 {sorted(clash)}，主表不会被覆盖。")
    result["local_row"] = np.arange(len(t), dtype=np.int64) + 1
    result["MATCHED"] = found
    result["STATUS"] = np.select([counts == 0, counts > 1], ["NONE", "MULTIPLE"], default="SINGLE")
    result["n_gaia"], result["n_local"] = counts, n_local
    result["SEP_ARCSEC"] = dist * u.arcsec
    candidates["local_row"], candidates["rank"] = i + 1, rank
    candidates["n_gaia"], candidates["n_local"] = counts[i], reverse[j]
    candidates["SEP_ARCSEC"] = d * u.arcsec
    for key, new in mapped.items():
        candidates[new] = g[key][j]
        if key == "source_id":
            ids = np.full(len(t), -1, dtype=np.int64)
            ids[found] = g[key][best]
            result[new] = MaskedColumn(ids, mask=~found, fill_value=-1)
        else:
            data = np.full(len(t), np.nan)
            data[found] = values(g, key)[best]
            result[new] = data
            result[new].unit = g[key].unit
    for table, name in [(result, "GAIA_DR3_NEAREST"), (candidates, "GAIA_DR3_ALL_PAIRS")]:
        table.meta.update(EXTNAME=name, GAIAEPOC=2016.0, GAIA_RAD=radius, GAIA_PM=False)
    stats = dict(rows=len(t), left_rows=len(t), right_rows=len(g), candidate_pairs=len(i),
                 matched=int(found.sum()), unmatched=int((~found).sum()),
                 single=int((counts == 1).sum()), multiple_left=int((counts > 1).sum()),
                 unique_sources=len(np.unique(best)), all_sources=len(np.unique(j)),
                 mutual_unique=int(((counts == 1) & (n_local == 1)).sum()),
                 median_arcsec=float(np.median(d[first])) if len(first) else None,
                 p95_arcsec=float(np.percentile(d[first], 95)) if len(first) else None)
    return result, candidates, stats


def execute(cfg, out, log):
    t = local(cfg["files"]["local"], cfg["ra"], cfg["dec"], cfg["degrees"])
    g = Table.read(cfg["files"]["gaia"])
    cone = [g.meta[key] for key in ("CENRA", "CENDEC", "CONERAD")]
    if g.meta["CATALOG"] != "Gaia DR3" or g.meta["EPOCH"] != 2016.0 or cone != cfg["cone"]:
        raise ValueError("Gaia 表版本或天区与配置不一致。")
    cover(t, cfg["radius"], cone)
    result, pairs, stats = match(t, normalize(g), cfg["radius"], cfg["chunk"])
    log(f"Gaia DR3 {g.meta['PROVIDER']} {stats}")
    for data, file in [(pairs, "candidates.fits"), (result, "result.fits")]:
        data.meta["PROVIDER"] = g.meta["PROVIDER"]
        data.write(out / file)
        reread = Table.read(out / file)
        if len(data) != len(reread) or not np.array_equal(np.ma.filled(data["source_id"], -1),
                                                           np.ma.filled(reread["source_id"], -1)):
            raise ValueError(f"{file} 回读校验失败。")
    return stats
