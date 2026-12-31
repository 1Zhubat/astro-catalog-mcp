"""Integration and regression tests for the original SDSS-priority rule."""
import csv
import io
from pathlib import Path
import subprocess

import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.table import Table

from astro_catalog.catalogs import settings
from astro_catalog.stars import execute


@pytest.fixture
def cfg(tmp_path):
    env = settings()
    if not env["java"] or not Path(env["jar"]).is_file():
        pytest.skip("Install Java and set STILTS_JAR for stellar integration tests")
    return {"task": "star", "java": env["java"], "jar": env["jar"],
            "files": {"sdss": str(tmp_path / "stars.csv"),
                      "lamost": str(tmp_path / "lamost.fits.gz")},
            "bounds": None, "radius": 1., "policy": "sdss", "chunk": 2,
            "keep": True, "test": True}


def _inputs(cfg):
    Path(cfg["files"]["sdss"]).write_text(
        "specObjID,ra,dec,class,subclass\n"
        "876,180,0,STAR,G2\n"
        "18446744073709551614,0,0,STAR,\n"
        "00000000000000000013,0,0,STAR,F\n", encoding="ascii")
    Table({"obsid": [0, 101, 102, 999999, 999999, 105, 106],
           "ra": [0., 359.99998, 0.0001, 0.5, 0.5, 1.5 / 3600, 180.],
           "dec": np.zeros(7), "ra_obs": np.zeros(7),
           "class": ["QSO"] + ["STAR"] * 6,
           "subclass": ["", "F", "G", "K", "K", "G", "A"]}).write(
               cfg["files"]["lamost"], format="fits")


def test_wrap_duplicates_nulls_and_rerun(cfg, tmp_path):
    _inputs(cfg)
    cfg["bounds"] = [359, 1, -1, 1]
    stats = execute(cfg, tmp_path, lambda _: None)
    assert stats["rows"] == 5
    assert stats["lamost_removed"] == sum(stats["separation_hist"]["counts"]) == 2
    result = tmp_path / "result.fits"
    t = Table.read(result)
    assert list(t["source_row"]) == [2, 3, 4, 5, 6]
    assert list(t["specObjID"][:2]) == ["18446744073709551614", "00000000000000000013"]
    assert list(t["obsid"].mask) == [True, True, False, False, False]
    assert list(t["obsid"][2:]) == [999999, 999999, 105]
    assert list(t["specObjID"].mask) == [False, False, True, True, True]
    assert str(t["ra"].unit) == str(t["dec"].unit) == "deg"
    # The historical FITS+ metadata had two conflicting integer null values.
    # Check the Java reader as well as Astropy, including a real obsid=999999.
    output = subprocess.run([cfg["java"], "-jar", cfg["jar"], "-batch", "tpipe",
                             f"in={result.name}", "ofmt=csv"], cwd=result.parent, capture_output=True, text=True,
                            check=True)
    parsed = list(csv.DictReader(io.StringIO(output.stdout)))
    assert [r["obsid"] for r in parsed] == ["", "", "999999", "999999", "105"]
    assert [r["specObjID"] for r in parsed] == list(t["specObjID"][:2]) + [""] * 3
    second = tmp_path / "repeat"
    second.mkdir()
    updated = execute(dict(cfg, radius=2., chunk=1, keep=False), second, lambda _: None)
    assert updated["rows"] == 4
    assert list(Table.read(second / "result.fits")["source_row"]) == [2, 3, 4, 5]
    assert list(second.iterdir()) == [second / "result.fits"]
    assert len(Table.read(result)) == 5
    with pytest.raises(FileExistsError):
        execute(cfg, tmp_path, lambda _: None)


def test_hash_and_unicode_in_path(cfg, tmp_path):
    path = tmp_path / "catalog #1 中文"
    path.mkdir()
    cfg["files"] = {k: str(path / Path(v).name) for k, v in cfg["files"].items()}
    _inputs(cfg)
    stats = execute(cfg, path, lambda _: None)
    assert (stats["sdss_selected"], stats["lamost_retained"], stats["rows"]) == (3, 3, 6)


def test_empty_sdss_and_empty_selection(cfg, tmp_path):
    _inputs(cfg)
    for lower, expected in [(0.2, 2), (1.1, 0)]:
        out = tmp_path / str(lower)
        out.mkdir()
        stats = execute(dict(cfg, bounds=[lower, 2, -1, 1]), out, lambda _: None)
        assert stats["sdss_selected"] == stats["lamost_removed"] == 0
        assert stats["rows"] == len(Table.read(out / "result.fits")) == expected


def test_exact_boundary_and_invalid_obsid_cleanup(cfg, tmp_path):
    _inputs(cfg)
    first = tmp_path / "boundary"
    first.mkdir()
    stats = execute(dict(cfg, radius=1.5, keep=False), first, lambda _: None)
    assert stats["lamost_removed"] == 4
    assert stats["separation_hist"]["counts"][-1] == 1
    invalid = tmp_path / "invalid.fits.gz"
    Table({"obsid": [-1], "ra": [1.0], "dec": [2.0], "class": ["STAR"],
           "subclass": ["K"]}).write(invalid)
    cfg["files"]["lamost"] = str(invalid)
    failed = tmp_path / "failed"
    failed.mkdir()
    with pytest.raises(ValueError, match="obsid"):
        execute(dict(cfg, keep=False), failed, lambda _: None)
    assert not list(failed.iterdir())


@pytest.mark.real
def test_historical_star_selection_against_independent_spherical_distances(cfg, tmp_path):
    """Replay the already selected real records, never alter the original files."""
    pilot = Path(__file__).resolve().parents[1] / "local-data" / "pilot"
    if not (pilot / "STAR_merged.fits").is_file():
        pytest.skip("Local historical pilot unavailable")
    sdss = Table.read(pilot / "SDSS_STAR.fits")
    lamost = Table.read(pilot / "LAMOST_STAR.fits")
    legacy = Table.read(pilot / "STAR_merged.fits")
    sdss[["specObjID", "ra", "dec", "class", "subclass"]].write(
        cfg["files"]["sdss"], format="ascii.csv")
    lamost[["obsid", "ra", "dec", "class", "subclass"]].write(
        cfg["files"]["lamost"], format="fits")
    stats = execute(dict(cfg, chunk=517, bounds=[146., 148., -2., 1.]), tmp_path,
                    lambda _: None)
    assert (stats["sdss_selected"], stats["lamost_selected"], stats["lamost_removed"],
            stats["lamost_retained"], stats["rows"]) == (265, 4619, 53, 4566, 4831)
    # Independent full pairwise great-circle matrix for this small patch.
    s = SkyCoord(sdss["ra"], sdss["dec"], unit="deg")
    l = SkyCoord(lamost["ra"], lamost["dec"], unit="deg")
    nearest = l[:, None].separation(s[None, :]).arcsec.min(axis=1)
    removed = nearest <= 1.
    with (tmp_path / "intermediates" / "removed.csv").open() as f:
        audit = list(csv.DictReader(f))
    assert [int(r["lamost_row"]) for r in audit] == list(np.flatnonzero(removed) + 1)
    np.testing.assert_allclose([float(r["sep_arcsec"]) for r in audit], nearest[removed],
                               rtol=0, atol=1e-9)
    merged = Table.read(tmp_path / "result.fits")
    np.testing.assert_array_equal(merged["obsid"][len(sdss):], lamost["obsid"][~removed])
    np.testing.assert_array_equal(merged["name"], legacy["name"])
    np.testing.assert_array_equal(merged["source_survey"], legacy["source_survey"])
    with fits.open(tmp_path / "result.fits") as hdus:
        hdus.verify("exception")
