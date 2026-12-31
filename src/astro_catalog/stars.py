"""SDSS-priority stellar union. Cross-survey suppression is per observation."""

from __future__ import annotations

import csv
from contextlib import nullcontext
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import traceback
from typing import Callable
from zlib import crc32

import numpy as np
from astropy.io import fits
from scipy.spatial import cKDTree

from .sky import separation


# Fixed-width FITS rows, big endian on disk. Do not let a CSV parser convert
# specObjID to float or use Astropy's default integer null (999999 is real).
_OBS_NULL = -1
_ROW = np.dtype([
    ("name", "S20"), ("ra", ">f8"), ("dec", ">f8"), ("class", "S4"),
    ("subclass", "S32"), ("source_survey", "S6"), ("obsid", ">i8"),
    ("specObjID", "S20"), ("source_row", ">i8"),
])
_CSV = ("specObjID", "ra", "dec", "class", "subclass")
_ARCSEC = 180 * 3600 / np.pi


def _write_table(path, blocks, cfg, *, merged=False):
    """Write once in bounded chunks. Only the fixed-size row count changes."""
    header = fits.BinTableHDU(np.empty(0, dtype=_ROW), name="STARS").header
    header["TUNIT2"] = header["TUNIT3"] = "deg"
    header["TNULL7"] = _OBS_NULL
    header["TTYPE9"] = ("source_row", "Original 1-based record index within survey")
    header["TEST"] = bool(cfg.get("test"))
    if merged:
        header["POLICY"] = "sdss"
        header["RADIUS"] = (float(cfg["radius"]), "Search radius in arcseconds")
        header["HISTORY"] = "Both inputs clipped before matching. No within-survey deduplication."
    checksum = 0
    n = 0
    with path.open("xb") as stream:
        stream.write(fits.PrimaryHDU().header.tostring().encode("ascii"))
        pos = stream.tell()
        stream.write(header.tostring().encode("ascii"))
        for block in blocks:
            if block.dtype != _ROW:
                raise TypeError("Unexpected normalized stellar schema")
            data = block.tobytes()
            stream.write(data)
            checksum = crc32(data, checksum)
            n += len(block)
        stream.write(b"\0" * (-stream.tell() % 2880))
        header["NAXIS2"] = n
        stream.seek(pos)
        stream.write(header.tostring().encode("ascii"))
    # Verify on-disk record order, original IDs and null values across all rows.
    with fits.open(path, character_as_bytes=True) as hdus:
        table = hdus[1]
        if table.columns["obsid"].null != _OBS_NULL or len(table.data) != n:
            raise RuntimeError("Unexpected obsid null value or stellar row count")
        check = 0
        for start in range(0, n, cfg["chunk"]):
            check = crc32(np.asarray(table.data[start:start + cfg["chunk"]]), check)
        if check != checksum:
            raise RuntimeError("Stellar data changed during FITS writing")
    return n


def _sdss_blocks(path, bounds, chunk):
    buf = np.empty(chunk, dtype=_ROW)
    n = 0
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        fields = next(reader, [])
        if not set(_CSV).issubset(fields) or len(fields) != len(set(fields)):
            raise ValueError(f"SDSS CSV requires unique columns {_CSV}")
        cols = [fields.index(k) for k in _CSV]
        for i, row in enumerate(reader, 1):
            if len(row) != len(fields):
                raise ValueError(f"Invalid SDSS field count at row {i}")
            ident, ra, dec, cls, sub = (row[k].strip() for k in cols)
            ra, dec = float(ra), float(dec)
            if not (0 <= ra < 360 and -90 <= dec <= 90):
                raise ValueError(f"Invalid SDSS coordinates at row {i}")
            if not ident.isascii() or not ident.isdecimal() or len(ident) > 20:
                raise ValueError(f"Invalid SDSS specObjID at row {i}")
            if cls.upper() != "STAR" or not sub.isascii() or len(sub) > 32:
                raise ValueError(f"Invalid SDSS class/subclass at row {i}")
            if bounds is not None:
                a, b, c, d = bounds
                inside = a <= ra <= b if a <= b else ra >= a or ra <= b
                if not inside or not c <= dec <= d:
                    continue
            buf[n] = (ident, ra, dec, "STAR", sub, "SDSS", _OBS_NULL, ident, i)
            n += 1
            if n == chunk:
                yield buf
                n = 0
        if n:
            yield buf[:n]


def _select_lamost(cfg, dest, log):
    # Evaluate $0 before either filter. ra_obs/dec_obs are fibre positions.
    steps = ["addcol source_row $0", """select 'class=="STAR"'"""]
    if cfg["bounds"] is not None:
        a, b, c, d = map(float, cfg["bounds"])
        op = "&&" if a <= b else "||"
        steps.append(f"select '(ra>={a} {op} ra<={b}) && dec>={c} && dec<={d}'")
    steps.append('keepcols "source_row obsid ra dec class subclass"')
    # A literal '#' is otherwise interpreted by STILTS as a table selector.
    source = Path(cfg["files"]["lamost"]).resolve()
    location = source.as_uri() if "#" in str(source) else str(source)
    cmd = [str(cfg["java"]), f"-Djava.io.tmpdir={dest.parent.resolve()}",
           "-jar", str(Path(cfg["jar"]).resolve()), "-batch", "-disk", "tpipe",
           f"in={location}", "ifmt=fits", "istream=true",
           "cmd=" + "; ".join(steps), f"out={dest.name}", "ofmt=fits"]
    log("STILTS tpipe: " + cmd[-3])
    proc = subprocess.run(cmd, cwd=dest.parent, capture_output=True, text=True, errors="replace")
    if proc.stderr:
        log(proc.stderr.strip())
    if proc.returncode:
        raise RuntimeError(f"STILTS tpipe failed ({proc.returncode}): {proc.stderr[-1000:]}")


def _unit_vectors(rows):
    ra = np.deg2rad(rows["ra"], dtype=np.float64)
    dec = np.deg2rad(rows["dec"], dtype=np.float64)
    cd = np.cos(dec)
    return np.column_stack((cd * np.cos(ra), cd * np.sin(ra), np.sin(dec)))


def _union(sdss, lamost, chunk, edges, counts, removed):
    for start in range(0, len(sdss), chunk):
        yield np.asarray(sdss[start:start+chunk]).view(_ROW)
    # Keep only the smaller SDSS spatial index in memory. Chord length on
    # the unit sphere is monotone in separation from 0 through 180 degrees.
    tree = cKDTree(_unit_vectors(sdss))
    max_chord = 2 * np.sin(edges[-1] / (2 * _ARCSEC))
    obs_null = lamost.columns["obsid"].null
    for key in ("ra", "dec"):
        if (lamost.columns[key].unit or "deg").lower() not in {"deg", "degree", "degrees"}:
            raise ValueError(f"LAMOST {key} must be in degrees")
    sdss_rows, sdss_ids = sdss["source_row"], sdss["specObjID"]
    for start in range(0, len(lamost), chunk):
        part = lamost[start:start+chunk]
        obs = part["obsid"]
        if obs.dtype.kind not in "iu" or np.any(obs < 0) or np.any(obs > np.iinfo("i8").max) or (
                obs_null is not None and np.any(obs == obs_null)):
            raise ValueError("LAMOST obsid must be a valid non-negative integer")
        ra, dec = part["ra"], part["dec"]
        if not np.all((ra >= 0) & (ra < 360) & (dec >= -90) & (dec <= 90)):
            raise ValueError("Invalid LAMOST coordinates")
        chord, idx = tree.query(_unit_vectors(part), distance_upper_bound=max_chord + 1e-14)
        sep = np.full(len(part), np.inf)
        ok = np.isfinite(chord)
        sep[ok] = separation(ra[ok], dec[ok], sdss["ra"][idx[ok]], sdss["dec"][idx[ok]])
        # Same 1-nanoarcsec boundary tolerance as the shared sky matcher.
        matched = sep <= edges[-1] + 1e-9
        counts += np.histogram(np.minimum(sep[matched], edges[-1]), bins=edges)[0]
        if removed is not None:
            source_rows = part["source_row"]
            for j in np.flatnonzero(matched):
                removed.writerow((source_rows[j], obs[j], sdss_rows[idx[j]],
                                  sdss_ids[idx[j]].decode("ascii").strip(), sep[j]))
        keep = part[~matched]
        result = np.zeros(len(keep), dtype=_ROW)
        for k in ("obsid", "ra", "dec", "source_row"):
            result[k] = keep[k]
        sub = np.char.strip(keep["subclass"])
        if np.any(np.char.str_len(sub) > 32):
            raise ValueError("LAMOST subclass too long")
        result["subclass"] = sub
        result["name"] = result["obsid"].astype("S20")
        result["class"] = "STAR"
        result["source_survey"] = "LAMOST"
        yield result


def _merge(cfg, work, log, edges, counts):
    chunk = cfg["chunk"]
    sdss = work / "SDSS_STAR.fits"
    lamost = work / "LAMOST_STAR.fits"
    ns = _write_table(sdss, _sdss_blocks(cfg["files"]["sdss"], cfg["bounds"], chunk), cfg)
    log(f"SDSS STAR: {ns:,}")
    _select_lamost(cfg, lamost, log)
    audit = (work / "removed.csv").open("x", newline="", encoding="ascii") if cfg.get("keep") else nullcontext()
    with audit as f, fits.open(sdss, character_as_bytes=True) as s, \
            fits.open(lamost, character_as_bytes=True) as l:
        nl = l[1].header["NAXIS2"]
        log(f"LAMOST STAR: {nl:,}")
        writer = csv.writer(f) if f else None
        if writer:
            writer.writerow(("lamost_row", "obsid", "sdss_row", "specObjID", "sep_arcsec"))
        blocks = _union(s[1].data, l[1].data, chunk, edges, counts, writer)
        rows = _write_table(work / "pending.fits", blocks, cfg, merged=True)
    return ns, nl, rows


def execute(cfg: dict, out: Path, log: Callable[[str], None]) -> dict:
    """Keep every selected SDSS row, then every LAMOST row without an SDSS neighbour."""
    radius = float(cfg["radius"])
    chunk = int(cfg["chunk"])
    if cfg.get("policy", "sdss") != "sdss":
        raise ValueError("Only SDSS priority is supported for the stellar union")
    if not 0 < radius <= 648000 or chunk < 1:
        raise ValueError("Expected 0 < radius <= 648000 arcsec and a positive chunk size")
    result = out / "result.fits"
    if result.exists():
        raise FileExistsError(result)
    keep = cfg.get("keep", False)
    edges = np.linspace(0, radius, 21)
    counts = np.zeros(len(edges) - 1, dtype=np.int64)
    work = out / "intermediates"
    if keep:
        work.mkdir()
    with (nullcontext(work) if keep else TemporaryDirectory(dir=out)) as tmp:
        try:
            ns, nl, rows = _merge(cfg, Path(tmp), log, edges, counts)
        except BaseException as exc:
            # Windows cannot remove mapped scratch files while failed frames
            # still hold FITS slices. Preserve the error and traceback locations.
            traceback.clear_frames(exc.__traceback__)
            raise
        removed = int(counts.sum())
        if rows != ns + nl - removed:
            raise RuntimeError("Star union row count mismatch")
        (Path(tmp) / "pending.fits").rename(result)
    log(f"Removed {removed:,} LAMOST rows, retained {rows:,} total rows")
    return {"sdss_selected": ns, "lamost_selected": nl, "lamost_removed": removed,
            "lamost_retained": nl - removed, "rows": rows, "radius_arcsec": radius,
            "separation_hist": {"edges": edges.tolist(), "counts": counts.tolist()}}
