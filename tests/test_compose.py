from pathlib import Path
import json
import re

from astropy.table import Table
import numpy as np
import pytest

from astro_catalog import compose


def recipe(left, right, *steps):
    return {"task": "compose", "files": {"a": str(left), "b": str(right)}, "steps": list(steps)}


def run(tmp_path, cfg):
    stats = compose.execute(cfg, tmp_path, lambda x: None)
    json.dumps(stats, allow_nan=False)
    result = Table.read(tmp_path/"result.fits")
    assert len(result) == stats["rows"]
    return result, stats["steps"][-1]


SKY = {"op": "join", "in": "a", "right": "b", "out": "ab", "on": "sky",
       "left_coords": ["ra", "dec", "deg"], "right_coords": ["ra", "dec", "deg"],
       "radius": 1, "how": "left", "policy": "unique"}
ID = {"op": "join", "in": "a", "right": "b", "out": "ab", "on": "id",
      "left_key": "id", "right_key": "key", "how": "left", "policy": "unique"}


def test_demo_stack_anti(tmp_path):
    data = Path(__file__).resolve().parents[1]/"data"
    step = dict(SKY, how="anti")
    step.pop("policy")
    cfg = recipe(data/"lamost_demo.csv", data/"sdss_demo.csv", step,
                 {"op": "stack", "in": "b", "right": "ab", "out": "merged"})
    cfg["keep"] = True
    t, _ = run(tmp_path, cfg)
    assert list(t["id"]) == ["S1", "S2", "S3", "L3", "L4"]
    assert list(t["aw_row"]) == [1, 2, 3, 3, 4]
    assert list(t["aw_source"]) == ["b", "b", "b", "a", "a"]
    assert len(Table.read(tmp_path/"intermediate"/"001_ab.fits")) == 2


@pytest.mark.parametrize("policy", ["unique", "nearest", "all"])
def test_sky(tmp_path, policy):
    a, b = tmp_path/"a.csv", tmp_path/"b.fits"
    a.write_text("ra,dec\n359.99995,0\n0,89.99995\n35,25\n")
    secondary = Table({"ra": np.radians([0, .0001, 180]), "dec": np.radians([0, 0, 89.99995]),
                       "obsid": [999999, 21, 0]})
    secondary["ra"].unit = secondary["dec"].unit = "rad"
    secondary.write(b)
    cfg = recipe(a, b, dict(SKY, policy=policy, right_coords=["ra", "dec", "rad"]))
    t, stat = run(tmp_path, cfg)
    assert stat["pairs"] == 3 and stat["multiple"] == 1
    assert t["r_nmatch"][0] == 2
    assert t["r_obsid"][-2] == 0
    assert t["r_obsid"].mask[-1]
    assert t["r_sep_arcsec"][-2] == pytest.approx(0.36)
    assert t["r_sep_arcsec"].mask[-1]
    if policy == "unique":
        assert t["r_obsid"].mask[0]
    else:
        assert t["r_obsid"][0] == 999999
    assert len(t) == (4 if policy == "all" else 3)


def test_filters_and_id(tmp_path):
    a, b = tmp_path/"长 编号.csv", tmp_path/"test.csv"
    a.write_text("id,value,obsid_num\n99999999999999999999,4,999999\n"
                 "0001,5,1\n,3,2\n002,7,3\nskip,,4\n")
    b.write_text("key,mag\n99999999999999999999,20.5\n1,10\n,3\n002,1\n002,2\n")
    cfg = recipe(a, b, {"op": "filter", "in": "a", "out": "x", "column": "value", "cmp": "ge", "value": 3},
                 {"op": "rename", "in": "x", "out": "y", "mapping": {"obsid_num": "obs"}},
                 {"op": "select", "in": "y", "out": "z", "columns": ["id", "obs"]},
                 dict(ID, **{"in": "z"}))
    t, stat = run(tmp_path, cfg)
    assert "value" not in t.colnames
    assert t["obs"][0] == 999999
    assert t["id"][0] == "99999999999999999999"
    assert t["id"][1] == "0001"
    assert list(t["r_nmatch"]) == [1, 0, 0, 2]
    assert list(t["r_mag"].mask) == [False, True, True, True]
    assert t["r_mag"][0] == 20.5 and stat["unmatched"] == 2


def test_empty_right(tmp_path):
    a, b = tmp_path/"a.csv", tmp_path/"b.csv"
    a.write_text("ra,dec\n0,0\n")
    b.write_text("ra,dec\n")
    t, stat = run(tmp_path, recipe(a, b, SKY))
    assert stat["unmatched"] == 1
    assert t["r_aw_row"].mask[0]


@pytest.mark.parametrize("step", [dict(SKY, radius=float("nan")), dict(ID, policy="nearest"),
                                  dict(SKY, policy=""), dict(ID, out="b"), dict(SKY, how="anti"),
                                  dict(SKY, left_coords=["ra", "dec"]), dict(ID, where="eval()"),
                                  {"op": "shell", "in": "a", "out": "x"}])
def test_invalid(step):
    with pytest.raises(ValueError):
        compose.validate(recipe("a", "b", step))


def test_bounds_and_collisions(tmp_path, monkeypatch):
    a, b = tmp_path/"a.csv", tmp_path/"b.csv"
    a.write_text("ra,dec,r_ra\n0,0,1\n")
    b.write_text("ra,dec\n0,0\n")
    with pytest.raises(ValueError, match="重复"):
        run(tmp_path, recipe(a, b, SKY))
    monkeypatch.setattr(compose, "MAX_PAIRS", 0)
    with pytest.raises(ValueError, match="预算"):
        run(tmp_path, recipe(a, b, SKY))


def test_multimatch_exact_tie(tmp_path):
    a, b = tmp_path/"a.csv", tmp_path/"b.csv"
    a.write_text("ra,dec\n0,0\n")
    b.write_text("ra,dec\n0,0\n0,0\n")
    t, stat = run(tmp_path, recipe(a, b, dict(SKY, policy="nearest")))
    assert stat["selected_pairs"] == 0 and t["r_nmatch"][0] == 2
    assert t["r_aw_row"].mask[0]


def test_reusing_result_and_subsets(tmp_path):
    a, b = tmp_path/"a.csv", tmp_path/"b.csv"
    a.write_text("id,num\nX,1\nY,2\nZ,\n")
    b.write_text("key,other\nX,0\nX,1\nY,2\n")
    first, _ = run(tmp_path, recipe(a, b, dict(ID, policy="all", how="inner")))
    other = tmp_path/"again"
    other.mkdir()
    step = {"op": "filter", "in": "a", "out": "kept", "column": "id", "cmp": "eq", "value": "X"}
    second, _ = run(other, recipe(tmp_path/"result.fits", b, step))
    assert list(first["r_other"]) == [0, 1, 2]
    assert list(second["prior_aw_row"]) == [1, 1]
    assert list(second["aw_row"]) == [1, 2]


def test_unsigned_and_logical_missing(tmp_path):
    a, b = tmp_path/"a.csv", tmp_path/"b.fits"
    a.write_text("id\nX\nY\n")
    Table({"key": ["X"], "u64": np.array([2**64-1], dtype="u8"),
           "u16": np.array([65535], dtype="u2"), "logical": [False]}).write(b)
    t, _ = run(tmp_path, recipe(a, b, ID))
    for col in ["r_u64", "r_u16", "r_logical"]:
        assert list(t[col].mask) == [False, True]
    assert t["r_u64"][0] == str(2**64-1)
    assert t["r_u16"][0] == 65535
    assert t["r_logical"][0] == 0


def test_documented_recipes(tmp_path):
    root = Path(__file__).resolve().parents[1]
    guide = (root/"docs"/"composition.md").read_text(encoding="utf-8")
    examples = re.findall(r"```json\s*(.*?)\s*```", guide, re.DOTALL)
    tables = []
    for i, snippet in enumerate(examples):
        obj = json.loads(snippet)
        obj["files"] = {key: root / f for key, f in obj["files"].items()}
        dest = tmp_path/str(i)
        dest.mkdir()
        t, _ = run(dest, obj)
        tables.append(t)
    assert list(tables[0]["id"]) == ["S1", "S2", "S3", "L3", "L4"]
    assert list(tables[1]["south_dec"].mask) == [True, True, False, True]
    assert tables[1]["south_dec"][2] == -1


def test_bad_units_and_coordinates(tmp_path):
    a, b = tmp_path/"a.fits", tmp_path/"b.csv"
    source = Table({"ra": [100.], "dec": [0.]})
    source["ra"].unit = "deg"
    source.write(a)
    b.write_text("ra,dec\n0,91\n")
    with pytest.raises(ValueError, match="表头单位"):
        run(tmp_path, recipe(a, b, dict(SKY, left_coords=["ra", "dec", "rad"])))
    with pytest.raises(ValueError, match="超出范围"):
        run(tmp_path, recipe(a, b, SKY))
