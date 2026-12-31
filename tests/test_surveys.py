"""End-to-end synthetic BINTABLE checks. No user data are needed."""
import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table

from astro_catalog.surveys import execute


def run(tmp_path, files, **kwargs):
    paths = {}
    for role, table in files.items():
        paths[role] = tmp_path / (role + ".fits")
        table.write(paths[role])
    cfg = dict(task="sage" if "gri" in paths else "qso", files=paths, bounds=None,
               chunk=1, radius=1., policy="unique", method="sky", test=True, keep=True)
    cfg.update(kwargs)
    stats = execute(cfg, tmp_path, lambda _: None)
    table = Table.read(tmp_path/"result.fits", memmap=False)
    table.sort("LEFT_ROW")
    return stats, table


def sage(ids, ra, dec, bands):
    t = Table({"SAGE_ID": np.array(ids, dtype="S19"), "RA": ra, "DEC": dec})
    for band in bands:
        for k, value in (("MAG", 0.), ("ERR", .005), ("OBS_TIME", 58000.), ("FLAG", 0)):
            t[f"{k}_{band}"] = [value]*len(ids)
    return t


@pytest.mark.parametrize("chunk", [1, 5])
@pytest.mark.parametrize("policy", ["nearest", "unique"])
def test_sage_stripes_and_padding(tmp_path, chunk, policy):
    # The 1st two GRI rows share one UV on opposite sides of a stripe boundary.
    # The third has a UV just outside the RA window (and across 360).
    a = sage(["A", "B", "0000000000123456789", "D"], [10., 10., .00005, 9.],
             [-.0001, .0001, .3, .7], "GRI")
    b = sage(["A", "0000000000123456789"], [10., 359.99995], [.00002, .3], "UV")
    a["MAG_I"][2] = a["ERR_I"][2] = -999.9990234375
    a["OBS_TIME_I"][2] = 0.
    b["MAG_U"][1] = b["ERR_U"][1] = -999.98999023
    b["FLAG_V"][1] = 17
    stats, t = run(tmp_path, {"gri": a, "uv": b}, bounds=[0., 11., -1., 1.], policy=policy, chunk=chunk)
    assert len(t) == 4 and stats["candidate_pairs"] == 3 and stats["ambiguous"] == 2
    assert stats["matched"] == (3 if policy == "nearest" else 1)
    assert t["N_REVERSE"].tolist() == [2, 2, 1, 0]
    assert t["MATCHED"].tolist() == [policy == "nearest"]*2 + [True, False]
    assert t["SAGE_ID_UV"][2] == "0000000000123456789"
    assert t["FLAG_V"][2] == 17 and t["FLAG_V"].mask[3]
    assert t["MAG_V"][2] == 0 and t["HAS_V"][2]
    assert not t["HAS_U"][2] and not t["HAS_I"][2]
    assert t["ERR_I"].mask[2] and t["MAG_U"].mask[2] and t["RIGHT_ROW"].mask[3]
    cand = Table.read(tmp_path/"candidates.fits")
    assert sorted(zip(cand["LEFT_ROW"], cand["RIGHT_ROW"])) == [(1, 1), (2, 1), (3, 2)]


def test_id_audit_and_position_veto(tmp_path):
    a = sage(["", "far", "ok", "dup", "dup"], [1., 2., 3., 4., 4.], [0.]*5, "GRI")
    b = sage(["", "far", "ok", "dup"], [1., 2.1, 3., 4.], [0.]*4, "UV")
    stats, t = run(tmp_path, {"gri": a, "uv": b}, method="id", keep=False)
    assert t["MATCHED"].tolist() == [False, False, True, False, False]
    assert not (tmp_path/"candidates.fits").exists()
    assert stats["id_audit"] == dict(left_blank=1, right_blank=1, left_duplicate_rows=2,
                                     right_duplicate_rows=0, shared_ids=3, shared_unique=2, beyond_radius=1)


def test_qso_provenance_and_nulls(tmp_path):
    a = Table(dict(SDSS_NAME=list("ABCDE"), RA=np.arange(5.), DEC=[0.]*5,
                   Z=[2., -999., 0., 1., 1.], Z_PIPE=[7.]*5, GAIA_RA=[90.]*5,
                   SOURCE_Z=["VI"]*5, ZWARNING=[0, 4, 0, 0, -1]))
    b = Table(dict(NAME=list("ABCD"), RA=np.arange(4.), DEC=[0.]*4, Z=[1., 2., 0., np.nan],
                   TYPE=["Q", "q", "q", "B"], ZCITE=["DR16Q", "GAIA3", "GAIA3", "MQ"], CITE=["x"]*4))
    stats, t = run(tmp_path, {"dr16q": a, "milliquas": b})
    assert t["Z_VALID"].tolist() == [True, False, True, False, False]
    assert t["DZ"].mask.tolist() == [False, True, False, True, True]
    assert t["DZ"][0] == 1 and t["DZ"][2] == 0
    # FITS A columns are right-padded with ASCII spaces.
    assert t["ZWARNING"][1] == 4 and t["SOURCE_Z"][0].strip() == "VI"
    assert t["SOURCE_LINK"][0].strip() == "SUSPECT" and t["SOURCE_LINK"][2].strip() == "UNKNOWN"
    assert t["Z_KIND"][2].strip() == "ESTIMATE" and t["Z_KIND"][3].strip() == "MISSING"
    assert stats["valid_z"] == 2 and stats["matched"] == 4
    assert stats["suspected_shared"] == stats["estimated_z"] == 1
    assert stats["mean_dz"] == .5
    with fits.open(tmp_path/"result.fits", memmap=False) as h:
        assert h[1].header["TUNIT3"] == "deg"
        assert h[1].data["RIGHT_ROW"][-1] == -1


def test_empty_auxiliary_retains_all_left_rows(tmp_path):
    a = sage(["A"], [10.], [0.], "GRI")
    b = sage(["B"], [99.], [0.], "UV")
    stats, t = run(tmp_path, {"gri": a, "uv": b}, bounds=[9., 11., -1., 1.])
    assert len(t) == 1 and not t["MATCHED"][0] and stats["matched"] == 0
    assert len(Table.read(tmp_path/"candidates.fits")) == 0
