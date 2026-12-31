"""SAGES photometric enrichment and DR16Q / Milliquas redshift comparison."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from astropy.io import fits

from .sky import resolve
from .survey_io import STRIPE, NULL_FLAG, Writer, audit_ids, bands, load_stripe, stage


_COMMON = [("LEFT_ROW", ">i8"), ("RIGHT_ROW", ">i8"), ("RA", ">f8"), ("DEC", ">f8"),
           ("RA_2", ">f8"), ("DEC_2", ">f8"), ("N_MATCH", ">i8"), ("N_REVERSE", ">i8"),
           ("MATCHED", "?"), ("SEP_ARCSEC", ">f8"), ("STATUS", "S12")]
_SAGE = [("SAGE_ID_GRI", "S19"), ("SAGE_ID_UV", "S19"), ("ID_EQUAL", "?")]
_QSO = [("SDSS_NAME", "S24"), ("NAME_MQ", "S32"), ("TYPE_MQ", "S8"),
        ("SOURCE_Z", "S16"), ("ZWARNING", ">i8"), ("CITE", "S16"), ("ZCITE", "S16"),
        ("Z_DR16Q", ">f8"), ("Z_MQ", ">f8"), ("DZ", ">f8"), ("Z_VALID", "?"),
        ("SOURCE_LINK", "S8"), ("Z_KIND", "S12")]
_FORMATS = {"sage": np.dtype(_COMMON + _SAGE + bands("GRIUV") + [("HAS_"+b, "?") for b in "GRIUV"]),
            "qso": np.dtype(_COMMON + _QSO)}
_PAIR = np.dtype([("LEFT_ROW", ">i8"), ("RIGHT_ROW", ">i8"), ("SEP_ARCSEC", ">f8")])


def _base(dtype, ix, left, right, match):
    out = np.zeros(len(ix), dtype)
    valid = match.accepted[ix]
    j = match.nearest[ix[valid]]
    out["LEFT_ROW"] = left["ROW"][ix]
    out["RIGHT_ROW"] = -1
    out["RIGHT_ROW"][valid] = right["ROW"][j]
    for k in ("RA", "DEC"):
        out[k] = left[k][ix]
        out[k+"_2"] = np.nan
        out[k+"_2"][valid] = right[k][j]
    out["MATCHED"] = valid
    out["N_MATCH"] = match.count[ix]
    out["N_REVERSE"] = match.reverse[ix]
    out["SEP_ARCSEC"] = match.distance[ix]
    out["STATUS"] = b"NO_MATCH"
    out["STATUS"][valid] = b"UNIQUE"
    out["STATUS"][match.ambiguous[ix]] = b"NEAREST" if valid[match.ambiguous[ix]].any() else b"AMBIGUOUS"
    return out, j


def _photometry(out, a, b, stats):
    ok = out["MATCHED"]
    out["SAGE_ID_GRI"] = a["SAGE_ID"]
    out["SAGE_ID_UV"][ok] = b["SAGE_ID"]
    equal = ok & (out["SAGE_ID_UV"] != b"") & (out["SAGE_ID_GRI"] == out["SAGE_ID_UV"])
    out["ID_EQUAL"] = equal
    stats["matched_same_id"] += int(equal.sum())
    for band in "GRIUV":
        left = band in "GRI"
        for key in ("MAG_", "ERR_", "OBS_TIME_", "FLAG_"):
            k = key + band
            if left:
                out[k] = a[k]
            else:
                out[k] = NULL_FLAG if key == "FLAG_" else np.nan
                out[k][ok] = b[k]
        mag, err, t = (out[p+band] for p in ("MAG_", "ERR_", "OBS_TIME_"))
        # The two releases encode undetected bands differently (-999.99...
        # vs -999.999... plus zero time). Zero by itself is never a null.
        mag[~np.isfinite(mag) | (mag <= -999)] = np.nan
        err[~np.isfinite(err) | (err <= -999)] = np.nan
        t[~np.isfinite(t) | (t <= -999) | ((t == 0) & np.isnan(mag) & np.isnan(err))] = np.nan
        # Leave finite but suspect SExtractor values in place for inspection.
        # HAS denotes usable measurement, not a scientific quality cut on FLAG.
        has = np.isfinite(mag) & np.isfinite(err) & (err >= 0) & (err < 99)
        out["HAS_"+band] = has
        stats["missing_bands"][band] += int((~has).sum())


def _redshifts(out, a, b, stats):
    ok = out["MATCHED"]
    for k in ("SDSS_NAME", "SOURCE_Z", "ZWARNING"):
        out[k] = a[k]
    for dest, source in (("NAME_MQ", "NAME"), ("TYPE_MQ", "TYPE"), ("CITE", "CITE"), ("ZCITE", "ZCITE")):
        out[dest][ok] = b[source]
    out["Z_DR16Q"] = a["Z"]
    out["Z_MQ"] = np.nan
    out["Z_MQ"][ok] = b["Z"]
    for k in ("Z_DR16Q", "Z_MQ"):
        z = out[k]
        z[~np.isfinite(z) | (z < 0)] = np.nan
    valid = np.isfinite(out["Z_DR16Q"]) & np.isfinite(out["Z_MQ"])
    out["Z_VALID"] = valid
    out["DZ"] = out["Z_DR16Q"] - out["Z_MQ"]
    # Milliquas v8: https://heasarc.gsfc.nasa.gov/W3Browse/all/milliquas.html
    # An SDSS citation is a warning, not proof that the redshifts are identical.
    # Never deduce independence, or photo-z from rounding or 'MQ' alone.
    shared = np.isin(out["ZCITE"], [b"DR16Q", b"DR16", b"DR14Q", b"DR12Q", b"DR7Q", b"SDSS"])
    out["SOURCE_LINK"] = b"UNKNOWN"
    out["SOURCE_LINK"][shared] = b"SUSPECT"
    tag = out["TYPE_MQ"].astype("S1")
    spectro = np.isin(tag, [b"Q", b"A", b"K", b"N"])
    estimated = (tag == b"q") & ((out["ZCITE"] == b"GAIA3") |
                                (out["CITE"] == b"GAIA3") |
                                np.isclose(out["Z_MQ"]*10, np.rint(out["Z_MQ"]*10), rtol=0, atol=1e-5))
    out["Z_KIND"] = b"UNKNOWN"
    out["Z_KIND"][spectro] = b"SPEC_GRISM"
    out["Z_KIND"][estimated] = b"ESTIMATE"
    out["Z_KIND"][~np.isfinite(out["Z_MQ"])] = b"MISSING"
    stats["valid_z"] += int(valid.sum())
    stats["suspected_shared"] += int((shared & valid).sum())
    stats["estimated_z"] += int((estimated & valid).sum())
    stats["unknown_z_kind"] += int(((out["Z_KIND"] == b"UNKNOWN") & valid).sum())
    stats["sum_dz"] += float(out["DZ"][valid].sum())
    stats["sum_abs_dz"] += float(np.abs(out["DZ"][valid]).sum())


def _stripe(cfg, scratch, key, roles, writer, candidates, stats):
    radius = cfg["radius"]
    left = load_stripe(scratch, roles[0], key, 2*radius)
    right = load_stripe(scratch, roles[1], key, radius)
    # Left padding participates only in reverse multiplicity counts. Each
    # actual output row (and candidate) has exactly one emitting stripe.
    owner = np.floor((left["DEC"]+90) / STRIPE) == key

    def emit(i, j, sep):
        own = owner[i]
        rows = np.empty(int(own.sum()), _PAIR)
        rows["LEFT_ROW"], rows["RIGHT_ROW"] = left["ROW"][i[own]], right["ROW"][j[own]]
        rows["SEP_ARCSEC"] = sep[own]
        candidates.write(rows)

    match = resolve(left, right, radius, cfg["chunk"], cfg["policy"], cfg["method"],
                    emit if candidates else None)
    indices = np.flatnonzero(owner)
    stats["candidate_pairs"] += int(match.count[indices].sum())
    stats["matched"] += int(match.accepted[indices].sum())
    stats["ambiguous"] += int(match.ambiguous[indices].sum())
    stats["no_candidate"] += int((match.count[indices] == 0).sum())
    stats["multiple_left"] += int((match.count[indices] > 1).sum())
    stats["shared_right"] += int((match.reverse[indices] > 1).sum())
    step = min(cfg["chunk"], 100_000)
    transform = _photometry if cfg["task"] == "sage" else _redshifts
    for pos in range(0, len(indices), step):
        ix = indices[pos:pos+step]
        out, j = _base(writer.dtype, ix, left, right, match)
        transform(out, left[ix], right[j], stats)
        writer.write(out)


def execute(cfg: dict, out: Path, log=print) -> dict:
    task = cfg["task"]
    roles = ("gri", "uv") if task == "sage" else ("dr16q", "milliquas")
    path = out / "result.fits"
    stats = dict(matched=0, ambiguous=0, candidate_pairs=0, no_candidate=0,
                 multiple_left=0, shared_right=0, padding_arcsec=cfg["radius"])
    with TemporaryDirectory(prefix="partitions-", dir=out) as temp, ExitStack() as stack:
        scratch = Path(temp)
        stats["left_rows"], keys = stage(cfg["files"][roles[0]], roles[0], scratch, cfg, 0, log)
        stats["right_rows"], _ = stage(cfg["files"][roles[1]], roles[1], scratch, cfg, cfg["radius"], log)
        if task == "sage":
            log("检查两表编号的缺测、重复、交集和位置差异")
            stats.update(id_audit=audit_ids(scratch, cfg["radius"]),
                         matched_same_id=0, missing_bands=dict.fromkeys("GRIUV", 0))
        else:
            stats.update(valid_z=0, suspected_shared=0, estimated_z=0, unknown_z_kind=0,
                         sum_dz=0., sum_abs_dz=0.)
        writer = stack.enter_context(Writer(path, _FORMATS[task], cfg, *roles))
        candidates = None
        if cfg["keep"]:
            candidates = stack.enter_context(Writer(out/"candidates.fits", _PAIR, cfg, *roles))
        for index, key in enumerate(sorted(keys), 1):
            _stripe(cfg, scratch, key, roles, writer, candidates, stats)
            if index == len(keys) or index % 10 == 0:
                log(f"完成赤纬分区 {index}/{len(keys)}，累计 {writer.rows:,} 行")
        if writer.rows != stats["left_rows"] or (candidates and candidates.rows != stats["candidate_pairs"]):
            raise RuntimeError("赤纬分区汇总行数不一致。")
        stats["rows"] = writer.rows
        stats["unmatched"] = writer.rows - stats["matched"]
        if task == "qso":
            for key in ("dz", "abs_dz"):
                zsum = stats.pop("sum_"+key)
                stats["mean_"+key] = zsum / stats["valid_z"] if stats["valid_z"] else None
    with fits.open(path, memmap=True) as result:
        result.verify("exception")
        if len(result[1].data) != stats["rows"]:
            raise RuntimeError("FITS 行数核验失败。")
    return stats
