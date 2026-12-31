"""Offline regression tests for Gaia matching, network safeguards and local SAMP."""
import io
import json
from pathlib import Path
from unittest.mock import MagicMock

import astropy.units as u
import numpy as np
import pytest
from astropy.table import Table

from astro_catalog import cli, gaia, gaia_online as net, topcat
from astro_catalog.gaia_analysis import propagate, hr_sample
from astro_catalog.planning import NeedChoice


ID = 3826712472283836928


def sample(n=3):
    t = Table()
    for key in net.COLUMNS:
        t[key] = np.arange(n, dtype=np.int64) + ID if key == "source_id" else np.ones(n)
    t["ra"], t["dec"] = np.zeros(n), np.zeros(n)
    return net.normalize(t)


def vot(n=3):
    out = io.BytesIO()
    sample(n).write(out, format="votable")
    return out.getvalue().replace(b"</RESOURCE>", b'<INFO name="QUERY_STATUS" value="OK"/></RESOURCE>')


def test_boundary_shared_tie_and_long_ids(tmp_path):
    t = Table({"ra": [0., .00002, 1.], "dec": [0., 0., 0.]})
    g = sample()[::-1]
    g["ra"] = [1 / 3600., 0., 0.]
    b, c, s = gaia.match(t, g, 1., 1)
    assert (b["n_gaia"] == [3, 3, 0]).all()
    assert list(c["rank"]) == [1, 2, 3, 1, 2, 3]
    assert (c["n_local"] == 2).all()
    assert s["unique_sources"] == 1 and s["unmatched"] == 1
    b.write(tmp_path / "result.fits")
    reread = Table.read(tmp_path / "result.fits")
    assert list(reread["source_id"][:2]) == [ID, ID]
    assert reread["source_id"].mask.tolist() == [False, False, True]
    assert np.ma.is_masked(reread["gaia_ra"][-1])


def test_no_candidates_or_empty_sky():
    t = Table({"ra": [1.], "dec": [12.]})
    for g in [sample(), sample(0)]:
        b, c, s = gaia.match(t, g, 1)
        assert len(b) == 1 and not len(c) and b["STATUS"][0] == "NONE"
        assert s["median_arcsec"] is None and s["matched"] == 0


def test_ra_wrap_and_insufficient_coverage():
    t = Table({"ra": [359.99, .01], "dec": [-.02, .02]})
    assert gaia.cover(t, 1)[0] == 0 and gaia.cover(t, 1)[2] < .1
    with pytest.raises(ValueError, match="边界"):
        gaia.cover(t, 100, [0, 0, .03])
    with pytest.raises(ValueError):
        gaia.cover(t, float("nan"))


def test_preflight_no_network(tmp_path):
    path = tmp_path / "input.csv"
    path.write_text("RA,Dec\n0,0\n", encoding="utf8")
    with pytest.raises(NeedChoice):
        gaia.local(path, "RA", "Dec", False)
    t = gaia.local(path, "RA", "Dec", True)
    assert t["ra"].unit == u.deg
    t["source_id"] = [42]
    with pytest.raises(ValueError, match="冲突"):
        gaia.match(t, sample(), 1)


def test_incomplete_responses_and_bad_ids():
    for flag in ["OVERFLOW", "ERROR"]:
        with pytest.raises(ValueError, match=flag):
            net.votable(vot().replace(b'value="OK"', f'value="{flag}"'.encode()))
    with pytest.raises(ValueError):
        net.vizier_table(b"#Name: I/355/gaiadr3\n")
    with pytest.raises(ValueError):
        net.votable(b"<VOTABLE/>")
    g = sample()
    g["source_id"] = np.zeros(3)
    with pytest.raises(ValueError, match="整数"):
        net.normalize(g)
    with pytest.raises(ValueError):
        net.tap_request("gavo", "SELECT 1; DROP TABLE x", 100)


def test_vizier_blanks_preserve_integer():
    header = "#Name: I/355/gaiadr3\n" + "\t".join(net.VIZCOLS) + "\n \n---\n"
    row = "\t".join([str(ID + 1), "0", "0"] + [""] * 11)
    t = net.vizier_table((header + row + "\n\n").encode())
    assert t["source_id"][0] == ID + 1 and np.isnan(t["parallax"][0])


def test_resume_rejects_corruption_and_deduplicates(monkeypatch, tmp_path):
    downloads = []
    def get(url, params, mode):
        downloads.append(mode)
        if len(downloads) == 2:
            raise ValueError("HTTP 503")
        return vot()
    monkeypatch.setattr(net, "download", get)
    kwargs = dict(cache=tmp_path, limit=10, network="direct", service="gavo", log=lambda x: None)
    cones = [[0., 0., .1], [.01, 0., .1]]
    with pytest.raises(RuntimeError, match="503"):
        net.collect(cones, **kwargs)
    data, history = net.collect(cones, **kwargs)
    assert len(data) == 3 and len(downloads) == 3 and history[0]["network"] == "cache"
    kwargs["network"] = "offline"
    net.collect(cones, **kwargs)
    Path(history[1]["file"]).write_bytes(b"altered")
    with pytest.raises(FileNotFoundError):
        net.collect(cones, **kwargs)
    assert len(downloads) == 3


def test_auto_fallback_and_maxrec(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(net.requests.utils, "get_environ_proxies", lambda url: {"https": "example"})
    def get(url, params, mode):
        calls.append((url, mode))
        if mode == "system":
            raise ValueError("HTTP 503")
        return vot()
    monkeypatch.setattr(net, "download", get)
    for limit in (9, 3):
        args = [tmp_path, "auto", "gavo", limit, lambda line: None]
        if limit == 9:
            assert net.fetch(*args, cone=[0, 0, .1])[1]["network"] == "direct"
        else:
            with pytest.raises(RuntimeError, match="maxrec"):
                net.fetch(*args, cone=[0, 0, .1])
    assert [c[1] for c in calls] == ["system", "direct"] * 2
    assert len(list(tmp_path.glob("*.raw"))) == 1


def test_propagation_missing_and_cosdec():
    t = sample()
    t["dec"] = [60., 0., 0.]
    t["pmra"] = [100., np.nan, 0.]
    t["pmdec"] = [0., 0., 0.]
    assert propagate(t, 2026., 2016.)["propagated"] == 2
    assert t["ra_epoch"][0] * 3600 == pytest.approx(2., abs=1e-6)
    assert np.isnan(t["ra_epoch"][1]) and t["ra"][0] == 0.


def test_hr_filters_and_source_deduplication():
    t = sample(5)
    t["source_id"][1] = ID
    t["parallax"] = [10., 10., -2., 1., 11.]
    t["ruwe"][-1] = 2
    t["phot_g_mean_mag"] = [15.] * 5
    hr = hr_sample(t, 5, 1.4)
    assert len(hr) == 1 and hr["M_G_HR"][0] == 10.


def test_samp_confirms_only_selected_topcat(monkeypatch, tmp_path):
    path = tmp_path / "science data.fits"
    sample().write(path)
    (tmp_path/".samp").write_text("samp.hub.xmlrpc.url=http://127.0.0.1:22334/\nsamp.secret=fake\n")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    proxy = MagicMock()
    hub = proxy.return_value.__enter__.return_value.samp.hub
    monkeypatch.setattr(topcat, "ServerProxy", proxy)
    hub.register.return_value = {"samp.private-key": "test"}
    hub.getRegisteredClients.return_value = ["other", "tc"]
    hub.getMetadata.side_effect = lambda key, c: {"samp.name": "TOPCAT" if c == "tc" else "Other"}
    hub.callAndWait.return_value = {"samp.status": "samp.ok"}
    assert topcat.open_table(path, launch=False)["ack"] == "samp.ok"
    args = hub.callAndWait.call_args.args
    assert args[1] == "tc" and args[2]["samp.params"]["url"] == path.as_uri()
    hub.callAndWait.return_value = {"samp.status": "samp.error"}
    with pytest.raises(RuntimeError):
        topcat.open_table(path, launch=False)
    assert hub.unregister.call_count == 2


def test_cli_pipeline_and_offline_replay(monkeypatch, tmp_path, capsys):
    from astro_catalog import gaia_cli
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "mpl"))
    monkeypatch.setattr(net, "download", lambda *a: vot())
    monkeypatch.setattr(gaia_cli, "versions", lambda env: {})
    monkeypatch.setattr(cli, "versions", lambda env: {})
    def invoke(*args):
        rc = cli.main(["--output-root", str(tmp_path), *map(str, args)])
        reply = json.loads(capsys.readouterr().out)
        assert rc == 0, reply
        return reply
    path = tmp_path / "source.fits"
    Table({"ra": [0, .01]*u.deg, "dec": [0, 0]*u.deg}).write(path)
    r = invoke("gaia_crossmatch", path, "--radius", 1)
    assert r["stats"]["matched"] == 1 and len(Table.read(r["candidates"])) == 3
    assert Path(r["report"]).exists()
    monkeypatch.setattr(net, "download", lambda *args: pytest.fail("unexpected network"))
    rerun = invoke("rerun", "last", "--task", "gaia")
    assert invoke("compare", r["directory"], rerun["directory"])["changed"] == 0
