"""One new directory per invocation. Never run commands supplied by saved JSON."""
from __future__ import annotations

import copy
import csv
from datetime import datetime
import importlib
import json
import os
from pathlib import Path
import secrets
import threading
import time
import traceback

import numpy as np
import psutil
from astropy.io import fits

from .catalogs import fingerprint, read_json, versions
from .planning import NeedChoice, check, preflight


def as_native(v):
    if isinstance(v, np.ndarray):
        return v.tolist()
    if isinstance(v, np.generic):
        return v.item()
    if isinstance(v, Path):
        return str(v)
    raise TypeError(type(v).__name__)


def save(path, obj):
    tmp = path.with_suffix(".new")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=as_native,
                              allow_nan=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def directory(dest, task):
    name = f"{datetime.now():%Y%m%d_%H%M%S_%f}_{task}_{secrets.token_hex(2)}"
    out = dest / name
    out.mkdir(parents=True, exist_ok=False)
    return out


def sample_process(stop, results, out):
    process = psutil.Process()
    peak = 0
    max_files = 0
    while True:
        try:
            total = process.memory_info().rss
            for child in process.children(recursive=True):
                try:
                    total += child.memory_info().rss
                except psutil.Error:
                    pass
            peak = max(peak, total)
            max_files = max(max_files, sum(f.stat().st_size for f in out.rglob("*") if f.is_file()))
        except (OSError, psutil.Error):
            pass
        if stop.wait(0.5):
            results.update(peak_rss_mib=round(peak / 1048576, 1),
                           peak_output_tree_mib=round(max_files / 1048576, 1))
            return


def signatures(cfg):
    return {k: fingerprint(v) for k, v in cfg["files"].items()}


def load_run(ref, dest, task=None):
    if str(ref) == "last":
        files = sorted(dest.glob("*/workflow.json"), reverse=True)
        for f in files:
            try:
                entry = read_json(f)
                if entry["status"] == "ok" and (not task or entry["config"]["task"] == task):
                    if not task:
                        raise NeedChoice("使用 last 时请指定 --task，或给出运行编号。")
                    ref = f
                    break
            except (KeyError, OSError, json.JSONDecodeError):
                continue
        else:
            raise FileNotFoundError("当前工作区没有对应的成功记录。请指定原 workflow.json。")
    path = Path(ref)
    if not path.is_absolute() and len(path.parts) == 1 and (dest / path).is_dir():
        path = dest / path
    path = path.resolve()
    if path.is_dir():
        path = path / "workflow.json"
    entry = read_json(path)
    if entry.get("status") != "ok" or entry.get("schema") != 1:
        raise ValueError(f"非成功记录或版本不兼容 {path}")
    if task and task != entry["config"]["task"]:
        raise ValueError("历史任务类型不匹配。")
    return path, entry


def replay(args, env, dest, ver):
    path, old = load_run(args.ref, dest, args.task)
    cfg = copy.deepcopy(old["config"])
    if cfg["task"] == "star":
        cfg.update(java=env["java"], jar=env["jar"])
    if args.radius is not None:
        if cfg["task"] == "compose":
            raise ValueError("通用组合的半径请在 recipe 中指定。")
        cfg["radius"] = args.radius
    if args.keep:
        cfg["keep"] = True
    if args.chunk is not None:
        cfg["chunk"] = args.chunk
    check(cfg)
    changed = []
    if signatures(cfg) != old["inputs"]:
        changed.append("输入文件")
    if ver != old["versions"]:
        changed.append("运行环境")
    if changed:
        raise NeedChoice(f"{'、'.join(changed)}与历史记录不一致。请核实后建立新任务。")
    return cfg, str(path)


def execute(cfg, dest, ver, parent=None):
    resources = preflight(cfg, dest)
    if cfg["task"] == "star" and ver.get("stilts") in (None, "unavailable"):
        raise RuntimeError("STILTS 自检失败。")
    record = {"schema": 1, "status": "running", "config": cfg, "inputs": signatures(cfg),
              "versions": ver, "parent": parent, "resources": resources,
              "started": datetime.now().astimezone().isoformat()}
    out = directory(dest, cfg["task"])
    record["run_id"] = out.name
    manifest = out / "workflow.json"
    save(manifest, record)
    start = time.monotonic()
    stop = threading.Event()
    sampler = threading.Thread(target=sample_process, args=(stop, resources, out), daemon=True)
    sampler.start()

    def log(msg):
        with (out / "run.log").open("a", encoding="utf-8") as fh:
            print(f"{datetime.now():%H:%M:%S}  {msg}", file=fh)
    try:
        log(json.dumps(cfg, ensure_ascii=False))
        module = {"star": "stars", "sage": "surveys", "qso": "surveys",
                  "compose": "compose", "gaia": "gaia"}[cfg["task"]]
        op = importlib.import_module("." + module, __package__)
        stats = op.execute(cfg, out, log)
        record["stats"] = stats
        file = out / "result.fits"
        with fits.open(file, memmap=True) as hdus:
            table = next(h for h in hdus if isinstance(h, fits.BinTableHDU))
            if stats["rows"] != table.header["NAXIS2"]:
                raise RuntimeError("FITS 行数与运行统计不符。")
        if signatures(cfg) != record["inputs"]:
            raise RuntimeError("处理过程中输入文件发生变化。")
        from .reporting import report
        report(record, out)
        record["result"] = fingerprint(file)
        record["status"] = "ok"
        log("完成 FITS 重读、输入一致性检查和报告。")
    except BaseException as e:
        record.update(status="failed", error=str(e))
        log(traceback.format_exc())
        if isinstance(e, KeyboardInterrupt):
            raise
        raise RuntimeError(f"{e}。失败记录 {manifest}") from e
    finally:
        stop.set()
        sampler.join()
        resources["elapsed_s"] = round(time.monotonic() - start, 2)
        record["finished"] = datetime.now().astimezone().isoformat()
        save(manifest, record)
    return {"status": "ok", "run_id": out.name, "directory": str(out),
            "stats": {k: v for k, v in stats.items() if k not in ("separation_hist", "columns")},
            "resources": resources, "result": str(file), "report": str(out / "report.md"),
            "config": str(manifest)}


def _membership(tbl, survey):
    # Source numbers are 1-based. Chunked bitmaps avoid a set of millions of string keys.
    seen = np.zeros(1, dtype=bool)
    for start in range(0, len(tbl), 100000):
        block = tbl[start:start+100000]
        ids = block["source_row"][block["source_survey"] == survey].astype(np.int64)
        if not len(ids):
            continue
        if ids.min() < 1 or ids.max() > 100_000_000:
            raise ValueError("来源行号超出支持范围。")
        if ids.max() >= len(seen):
            seen.resize(max(len(seen)*2, int(ids.max()) + 1), refcheck=False)
        seen[ids] = True
    return seen


def compare(ref_a, ref_b, dest):
    a, b = [load_run(x, dest) for x in (ref_a, ref_b)]
    ca, cb = a[1]["config"], b[1]["config"]
    task = ca["task"]
    if cb["task"] != task:
        raise ValueError("请选择相同任务类型。")
    for path, data in (a, b):
        if fingerprint(path.parent / "result.fits") != data["result"]:
            raise ValueError(f"结果文件自运行后已变化 {path.parent}")
    mismatch = [key for key in ("files", "bounds", "steps") if ca.get(key) != cb.get(key)]
    if a[1]["inputs"] != b[1]["inputs"]:
        mismatch.append("input_versions")
    summary = {"status": "ok", "base": str(a[0]), "other": str(b[0]),
               "different_scope": mismatch, "task": task,
               "rows": [x[1]["stats"]["rows"] for x in (a, b)],
               "radius": [c.get("radius") for c in (ca, cb)]}
    if mismatch:
        return dict(summary, status="incomparable", warning="输入或选择范围不同，仅展示各自行数。")
    out = directory(dest, "compare")
    summary["directory"] = str(out)
    counts = {"added": 0, "removed": 0, "changed": 0}
    with fits.open(a[0].parent / "result.fits") as fa, fits.open(b[0].parent / "result.fits") as fb, \
            (out / "changes.csv").open("w", encoding="utf-8-sig", newline="") as f:
        ta, tb = fa[1].data, fb[1].data
        writer = csv.writer(f)
        writer.writerow(["source", "row", "change", "old_right", "new_right"])
        if task == "star":
            for survey in ("SDSS", "LAMOST"):
                old, new = (_membership(tab, survey) for tab in (ta, tb))
                n = max(len(old), len(new))
                old.resize(n, refcheck=False)
                new.resize(n, refcheck=False)
                for idx in np.flatnonzero(old != new):
                    action = "added" if new[idx] else "removed"
                    counts[action] += 1
                    writer.writerow([survey, idx, action, "", ""])
        elif task in ("sage", "qso", "gaia"):
            left, right = ("local_row", "source_id") if task == "gaia" else ("LEFT_ROW", "RIGHT_ROW")
            if len(ta) != len(tb):
                raise ValueError("主表行数不一致。")
            for start in range(0, len(ta), 100000):
                x, y = (t[start:start+100000] for t in (ta, tb))
                if not np.array_equal(x[left], y[left]):
                    raise ValueError("主表行顺序不一致，停止按行比较。")
                for i in np.flatnonzero(x[right] != y[right]):
                    u, v = x[right][i], y[right][i]
                    action = "added" if u <= 0 else "removed" if v <= 0 else "changed"
                    writer.writerow([task, x[left][i], action, u, v])
                    counts[action] += 1
        else:
            from collections import Counter
            old, new = (Counter(zip(t["aw_source"], t["aw_row"])) for t in (ta, tb))
            for action, delta in (("added", new-old), ("removed", old-new)):
                for src, row in delta.elements():
                    writer.writerow([src, row, action, "", ""])
                    counts[action] += 1
    summary.update(counts, changes=str(out / "changes.csv"))
    save(out / "comparison.json", summary)
    return summary
