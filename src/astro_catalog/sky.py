"""Bounded spherical matching. Coordinates are in degrees, distances in arcsec."""
from dataclasses import dataclass
import math

import numpy as np
from scipy.spatial import cKDTree


def inside(ra, dec, bounds, margin=0.0):
    """Conservative spherical dilation of an RA/Dec box; margin is arcsec."""
    ra, dec = np.asarray(ra), np.asarray(dec)
    if not np.all(np.isfinite(ra) & np.isfinite(dec) & (ra >= 0) & (ra < 360)
                  & (dec >= -90) & (dec <= 90)):
        raise ValueError("RA/DEC 必须为有限度数，0 ≤ RA < 360，−90 ≤ DEC ≤ 90。")
    if bounds is None:
        return np.ones(ra.shape, dtype=bool)
    a, b, c, d = bounds
    r = margin / 3600.
    selected = (dec >= c-r) & (dec <= d+r)
    extreme = max(abs(c), abs(d))
    if margin and extreme + r >= 90:
        return selected
    extra = math.degrees(math.asin(math.sin(math.radians(r)) /
                                   math.cos(math.radians(extreme)))) if margin else 0.
    span = b-a if b > a else b+360-a
    if span + 2 * extra < 360:
        lo, hi = (a-extra) % 360, (b+extra) % 360
        selected &= ((ra >= lo) & (ra <= hi)) if lo <= hi else ((ra >= lo) | (ra <= hi))
    return selected


def _xyz(ra, dec):
    x, y = np.deg2rad(np.asarray(ra, 'd')), np.deg2rad(np.asarray(dec, 'd'))
    c = np.cos(y)
    return np.column_stack((c*np.cos(x), c*np.sin(x), np.sin(y)))


def separation(ra1, dec1, ra2, dec2):
    """Use atan2 to retain precision at both tiny and near-antipodal distances."""
    a, b = _xyz(ra1, dec1), _xyz(ra2, dec2)
    return np.rad2deg(np.arctan2(np.linalg.norm(np.cross(a, b), axis=1),
                                 np.einsum("ij,ij->i", a, b))) * 3600.


def _batches(counts, limit=500_000):
    # Each right tree has <= limit rows, so even coincident objects fit.
    end = np.cumsum(counts, dtype=np.int64)
    i = 0
    while i < len(end):
        budget = limit + (end[i-1] if i else 0)
        j = int(np.searchsorted(end, budget, side="right"))
        yield i, j
        i = j


def pairs(left, right, radius, chunk):
    """Yield candidate indices once, even for crowded fields and repeated positions."""
    if not 0 < radius <= 648000 or chunk < 1:
        raise ValueError("角秒半径或分块大小不合法。")
    if not len(left) or not len(right):
        return
    chord = 2 * np.sin(np.deg2rad(radius / 3600) / 2) + 2e-15
    # A tree is bounded independently of the size of a declination stripe.
    step = min(chunk, 64_000)
    for base in range(0, len(right), 500_000):
        r = right[base:base+500_000]
        tree = cKDTree(_xyz(r["RA"], r["DEC"]))
        for offset in range(0, len(left), step):
            l = left[offset:offset+step]
            xyz = _xyz(l["RA"], l["DEC"])
            counts = tree.query_ball_point(xyz, chord, return_length=True)
            for a, b in _batches(counts):
                active = np.flatnonzero(counts[a:b]) + a
                if not len(active):
                    continue
                js = tree.query_ball_point(xyz[active], chord, return_sorted=False)
                j = np.concatenate(js).astype(np.int64, copy=False)
                i = np.repeat(active, counts[active])
                dist = separation(l["RA"][i], l["DEC"][i], r["RA"][j], r["DEC"][j])
                ok = dist <= radius + 1e-9  # roundoff at the exact boundary
                if ok.any():
                    yield offset+i[ok], base+j[ok], dist[ok]


@dataclass
class Matches:
    nearest: np.ndarray
    accepted: np.ndarray
    count: np.ndarray
    reverse: np.ndarray
    distance: np.ndarray
    ambiguous: np.ndarray


def resolve(left, right, radius, chunk, policy="unique", method="sky", emit=None):
    """Count both directions before selecting. ROW is the original 1-based row."""
    if policy not in ("unique", "nearest") or method not in ("sky", "id"):
        raise ValueError("不支持的候选规则或匹配方法。")
    n = len(left)
    count = np.zeros(n, np.int64)
    nright = np.zeros(len(right), np.int64)
    nearest = np.full(n, -1, np.int64)
    distance = np.full(n, np.inf)
    for i, j, sep in pairs(left, right, radius, chunk):
        # A verified shared ID still has to pass the positional check. Empty
        # identifiers never form pairs. Separate ID auditing counts distant IDs.
        if method == "id":
            ids = left["SAGE_ID"][i]
            ok = (ids != b"") & (ids == right["SAGE_ID"][j])
            i, j, sep = i[ok], j[ok], sep[ok]
        if not len(i):
            continue
        if emit is not None:
            emit(i, j, sep)
        np.add.at(count, i, 1)
        np.add.at(nright, j, 1)
        order = np.lexsort((right["ROW"][j], sep, i))
        first = order[np.r_[True, np.diff(i[order]) != 0]]
        ii, jj, ss = i[first], j[first], sep[first]
        better = ((ss < distance[ii]) |
                  ((ss == distance[ii]) &
                   (right["ROW"][jj] < right["ROW"][nearest[ii]])))
        nearest[ii[better]] = jj[better]
        distance[ii[better]] = ss[better]
    has = count > 0
    reverse = np.zeros(n, np.int64)
    reverse[has] = nright[nearest[has]]
    ambiguous = (count > 1) | (reverse > 1)
    accepted = has & ~ambiguous if policy == "unique" else has
    distance[~accepted] = np.nan
    return Matches(nearest, accepted, count, reverse, distance, ambiguous)
