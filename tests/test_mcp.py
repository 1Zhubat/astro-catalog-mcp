"""Unit tests for the science worker and lossless client registration. No network or GUI."""
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest
from astropy.table import Table

from astro_catalog.catalogs import ROOT
from astro_catalog.gaia_analysis import hr_sample
from astro_catalog.mcp_worker import Worker, cell
from astro_catalog.mcp_tools import TOOLS
from astro_catalog.planning import NeedChoice
from astro_catalog import topcat


@pytest.fixture
def worker(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path/"mpl"))
    return Worker(tmp_path/"outputs", [tmp_path/"allowed"])


def test_schemas_are_closed():
    assert len(TOOLS) == 17
    for info in TOOLS.values():
        schema = info["inputSchema"]
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) <= schema["properties"].keys()
        assert not set(schema["properties"]).intersection({"jar","command","output_root","python","env"})


def test_cross_workspace_and_choice(worker):
    assert worker.invoke("inspect_catalog", {"name":"data/lamost_demo.csv"})["status"] == "ok"
    info = worker.invoke("plan_catalog", {"task":"compose","demo":True})
    assert info["status"] == "ready"
    assert not worker.output.exists()
    with pytest.raises(NeedChoice):
        worker.invoke("plan_catalog", {"task":"qso"})
    with pytest.raises(ValueError):
        worker.invoke("run_catalog", {"task":"star", "sample":True, "full":True})


def test_closed_files_and_operations(worker, tmp_path):
    path = tmp_path / "other.csv"
    path.write_text("id\n7\n")
    for target in [str(path), "https://example.org/catalog.fits", r"\\host\share\a.csv",
                   "data/../configs/local.json", "data/lamost_demo.csv:other.csv"]:
        with pytest.raises(ValueError):
            worker.invoke("preview_table", {"file":target})
    with pytest.raises(ValueError):
        worker.invoke("run_catalog", {"task":"compose","recipe":{"files":{"a":str(path)},"steps":[]}})
    for name, options in [("shell", {}), ("doctor", {"command":"cmd"}),
                          ("topcat_open", {"jar":"other.jar"}), ("adql_query", {"query":"delete from stars"})]:
        with pytest.raises(ValueError):
            worker.invoke(name, options)
    with pytest.raises(ValueError):
        worker.invoke("show_plot", {"ref":str(tmp_path)})


def test_inline_recipe_and_history(worker):
    plan = {"task":"compose","recipe":{"files":{"a":"data/lamost_demo.csv"},
            "steps":[{"op":"select","in":"a","out":"small","columns":["id"]}]}}
    assert worker.invoke("plan_catalog", plan)["status"] == "ready"
    done = worker.invoke("run_catalog", plan)
    latest = worker.invoke("list_runs", {"task":"compose"})["runs"][0]
    assert latest["run_id"] == done["run_id"]
    saved = worker.invoke("preview_table", {"file":done["result"],"limit":1})
    assert len(saved["preview"]) == 1
    assert worker.invoke("show_plot", {"ref":done["run_id"]})["image"].startswith("iVBOR")


def test_custom_read_root_and_identifiers(worker, tmp_path):
    folder = tmp_path/"allowed"
    folder.mkdir()
    path = folder/"test.fits"
    Table({"source_id":[3827777624172790785],"value":[np.nan]}).write(path)
    result = worker.invoke("preview_table", {"file":str(path)})
    assert result["preview"] == [{"source_id":"3827777624172790785", "value":None}]
    assert cell(0) == 0


@pytest.mark.parametrize("name,launch", [("samp_send",False),("topcat_open",True)])
def test_display_dispatch(worker, monkeypatch, tmp_path, name, launch):
    worker.output.mkdir()
    path = worker.output/"sample.fits"
    Table({"n":[1]}).write(path)
    def send(file, **opts):
        assert file == path and opts["launch"] is launch and opts["label"]=="Test"
        return dict(status="ok", ack="samp.ok")
    monkeypatch.setattr(topcat,"open_table",send)
    assert worker.invoke(name,dict(file=str(path),label="Test"))["ack"] == "samp.ok"


def test_strict_thresholds():
    t = Table(dict(source_id=[1,2,3], parallax=[10.,11.,11.], parallax_error=[1.,1.,1.],
                   ruwe=[1.,1.4,1.], phot_g_mean_mag=[10.]*3, phot_bp_mean_mag=[11.]*3,
                   phot_rp_mean_mag=[9.]*3))
    assert len(hr_sample(t,10.,1.4))==3
    assert list(hr_sample(t,10.,1.4,strict_snr=True,strict_ruwe=True)["source_id"]) == [3]


@pytest.mark.parametrize("client", ["claude","vscode","codex"])
def test_install_preserves_settings_and_rejects_conflicts(tmp_path, client):
    spec = importlib.util.spec_from_file_location("install_mcp",ROOT/"scripts/install_mcp.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    path = tmp_path/"config"
    obj = {"other":"保留"}
    launch = module.definition(Path(module.sys.executable))
    path.write_text('other = "保留"\n' if client=="codex" else json.dumps(obj), encoding="utf8")
    assert module.register(client,path,launch)["status"]=="installed"
    assert module.decode(client,path.read_bytes())["other"] == "保留"
    before=path.read_bytes()
    assert module.register(client,path,launch)["status"]=="verified"
    with pytest.raises(ValueError):
        module.register(client,path,dict(launch,command="other"))
    assert path.read_bytes()==before and len(list(tmp_path.glob("*.bak")))==1
