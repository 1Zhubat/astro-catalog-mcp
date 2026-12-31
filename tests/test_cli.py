"""Verify the public CLI and reproducibility contract, including cross-workspace use."""
import json
from pathlib import Path

import pytest
from astropy.table import Table

from astro_catalog import cli, planning, runs
from astro_catalog.catalogs import ROOT, header, read_json


def cli_call(capsys, *args, success=True):
    code = cli.main([str(x) for x in args])
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert code == (0 if success else 2), result
    return result


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    path = tmp_path / "跨项目 验收"
    path.mkdir()
    monkeypatch.chdir(path)
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "font-cache"))
    monkeypatch.setattr(cli, "versions", lambda env: {"astro_catalog": "test"})
    return path


def test_requests_choices_and_leaves_no_partial_run(workspace, capsys):
    for args in (["run", "qso", "--full"], ["plan", "sage", "--bounds", 1, 2, 3, 4], ["run", "star"]):
        result = cli_call(capsys, *args, success=False)
        assert result["status"] == "needs_input"
    assert not (workspace / "outputs").exists()


def test_plan_and_run_same_in_two_workspaces(workspace, capsys, monkeypatch):
    task = ["compose", "--recipe", ROOT / "configs" / "demo.json"]
    plan = cli_call(capsys, "plan", *task)
    assert plan["status"] == "ready" and not (workspace / "outputs").exists()
    base = cli_call(capsys, "run", *task)
    d = Path(base["directory"])
    assert d.parent == workspace / "outputs"
    assert not (d / "intermediate").exists()
    assert (d / "figures/quality.png").stat().st_size > 1000
    assert (d / "run.log").is_file() and "5 行" in (d/"report.md").read_text(encoding="utf8")
    assert list(Table.read(base["result"])["id"]) == ["S1", "S2", "S3", "L3", "L4"]
    assert header(base["result"])["rows"] == 5
    source = Path(base["config"])
    old = source.read_bytes()
    monkeypatch.chdir(workspace.parent)
    failed = cli_call(capsys, "rerun", "last", "--task", "compose", success=False)
    assert failed["status"] == "error"
    replay = cli_call(capsys, "rerun", source, "--keep")
    assert Path(replay["directory"]).parent == workspace.parent / "outputs"
    assert read_json(replay["config"])["parent"] == str(source)
    assert list((Path(replay["directory"])/"intermediate").glob("*.fits"))
    delta = cli_call(capsys, "compare", source, replay["run_id"])
    assert delta["added"] == delta["removed"] == delta["changed"] == 0
    assert old == source.read_bytes()
    # If an artifact changes after the run, it cannot be compared as the original.
    Path(replay["result"]).write_bytes(b"modified test output")
    assert cli_call(capsys, "compare", source, replay["run_id"], success=False)["status"] == "error"


def test_history_ignores_failed_and_rejects_changed_sources(workspace, capsys):
    f = workspace/"input.csv"
    f.write_text("id,x\nx001,123\n")
    cfg = {"files": {"a": str(f)}, "steps": [{"op": "select", "in": "a", "out": "sel", "columns": ["id"]}]}
    path = workspace/"r.json"
    runs.save(path, cfg)
    r = cli_call(capsys, "run", "compose", "--recipe", path)
    cfg["steps"][0]["columns"] = ["missing_column"]
    runs.save(path, cfg)
    cli_call(capsys, "run", "compose", "--recipe", path, success=False)
    _, last = runs.load_run("last", workspace/"outputs", "compose")
    assert last["run_id"] == r["run_id"]
    f.write_text("id,x\nx002,123\n")
    assert cli_call(capsys, "rerun", "last", "--task", "compose", success=False)["status"] == "needs_input"


def test_resource_guard(workspace, capsys, monkeypatch):
    monkeypatch.setattr(planning, "resources", lambda target: {
        "free_bytes": 128, "writable": True, "available_ram": 1024**3})
    r = cli_call(capsys, "run", "compose", "--recipe", ROOT/"configs/demo.json", success=False)
    assert "空间不足" in r["error"] and not (workspace / "outputs").exists()


def test_raw_data_output_guard(workspace, capsys, monkeypatch):
    monkeypatch.setenv("ASTRO_DATA", str(workspace))
    r = cli_call(capsys, "run", "compose", "--recipe", ROOT/"configs/demo.json", success=False)
    assert "原始星表目录之外" in r["error"]


def test_interrupted_run_not_selected(workspace, monkeypatch):
    from astro_catalog import compose
    cfg = planning.make_plan(cli.parser().parse_args(["run","compose","--recipe",
                                                     str(ROOT/"configs/demo.json")]), {})
    def interrupt(*args):
        raise KeyboardInterrupt()
    monkeypatch.setattr(compose, "execute", interrupt)
    with pytest.raises(KeyboardInterrupt):
        runs.execute(cfg, workspace/"outputs", {})
    assert read_json(next((workspace/"outputs").glob("*/workflow.json")))["status"] == "failed"
    with pytest.raises(FileNotFoundError):
        runs.load_run("last", workspace/"outputs", "compose")
