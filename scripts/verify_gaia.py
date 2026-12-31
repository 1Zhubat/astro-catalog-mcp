"""Recompute the complete pair set independently with Astropy, optionally using a second archive."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord, search_around_sky
from astropy.table import Table

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from astro_catalog.catalogs import fingerprint, read_json
from astro_catalog.gaia import local
from astro_catalog.gaia_online import vizier_table


def verify(out, vizier=None, stilts=None):
    record = read_json(out / "workflow.json")
    cfg = record["config"]
    if record["status"] != "ok" or cfg["task"] != "gaia":
        raise ValueError("请输入成功的 gaia 运行目录。")
    for key, file in cfg["files"].items():
        np.testing.assert_equal(fingerprint(file), record["inputs"][key])
    np.testing.assert_equal(fingerprint(out / "result.fits"), record["result"])
    left = local(cfg["files"]["local"], cfg["ra"], cfg["dec"], cfg["degrees"])
    right = Table.read(cfg["files"]["gaia"])
    result = Table.read(out / "result.fits")
    pairs = Table.read(out / "candidates.fits")
    for key in left.colnames:
        np.testing.assert_array_equal(np.ma.getmaskarray(left[key]), np.ma.getmaskarray(result[key]))
        np.testing.assert_array_equal(np.ma.asarray(left[key]).compressed(),
                                      np.ma.asarray(result[key]).compressed())

    def coords(t):
        return SkyCoord(t["ra"], t["dec"], unit="deg")
    checks = {"input": len(left), "gaia": len(right), "pairs": len(pairs)}
    if vizier:
        second = vizier_table(vizier.read_bytes())
        right.sort("source_id")
        second.sort("source_id")
        np.testing.assert_array_equal(right["source_id"], second["source_id"])
        delta = coords(right).separation(coords(second)).arcsec
        np.testing.assert_allclose(delta, 0., atol=1e-6)
        checks["vizier_max_offset_arcsec"] = float(delta.max(initial=0))
        right = second
    i, j, sep, _ = search_around_sky(coords(left), coords(right), cfg["radius"] * u.arcsec)
    order = np.lexsort((right["source_id"][j], sep.arcsec, i))
    i, j, d = i[order], j[order], sep.arcsec[order]
    np.testing.assert_array_equal(pairs["local_row"], i + 1)
    np.testing.assert_array_equal(pairs["source_id"], right["source_id"][j])
    np.testing.assert_allclose(pairs["SEP_ARCSEC"], d, atol=1e-6, rtol=0)
    counts = np.bincount(i, minlength=len(left))
    hits = counts > 0
    np.testing.assert_array_equal(result["n_gaia"], counts)
    np.testing.assert_array_equal(result["MATCHED"], hits)
    np.testing.assert_array_equal(np.ma.getmaskarray(result["source_id"]), ~hits)
    np.testing.assert_array_equal(pairs["n_local"], np.bincount(j)[j])
    first = np.flatnonzero(np.diff(i, prepend=-1))
    np.testing.assert_array_equal(result["source_id"][hits], right["source_id"][j[first]])
    np.testing.assert_allclose(result["SEP_ARCSEC"][hits], d[first], atol=1e-6, rtol=0)
    if stilts:
        comparison = Table.read(stilts)
        comparison.sort(["local_row", "Separation", "source_id"])
        for name in ("local_row", "source_id"):
            np.testing.assert_array_equal(comparison[name], pairs[name])
        np.testing.assert_allclose(comparison["Separation"], pairs["SEP_ARCSEC"], atol=1e-6, rtol=0)
        checks["stilts_pairs"] = len(comparison)
    return dict(status="ok", matched=int(hits.sum()), **checks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("--vizier", type=Path, help="同一天区 I/355/gaiadr3 的 ASU-TSV 原始响应")
    parser.add_argument("--stilts", type=Path, help="独立 tmatch2 find=all 输出")
    args = parser.parse_args()
    print(json.dumps(verify(args.run, args.vizier, args.stilts), ensure_ascii=False))
