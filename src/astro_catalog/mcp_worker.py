"""One isolated science operation. Only trusted launch settings select the output and input roots."""
from __future__ import annotations

import base64
import contextlib
import csv
from itertools import islice
import json
import math
from pathlib import Path
import re
import sys

import numpy as np
from astropy.table import Table

from . import cli
from .catalogs import ROOT, read_json, settings, versions
from .mcp_tools import TOOLS
from .planning import NeedChoice, check, preflight
from .runs import as_native, execute, load_run

FORMATS = (".fits", ".fits.gz", ".fit", ".csv", ".vot", ".votable", ".gz")
ALIASES = {"inspect_catalog": "inspect", "plan_catalog": "plan", "run_catalog": "run"}


def local_name(value):
    if not isinstance(value, str) or not value or value.startswith(("\\", "//")) or "\0" in value:
        raise ValueError("请提供本机文件路径。")
    path = Path(value)
    if ":" in value[len(path.drive):] or (path.drive and not path.is_absolute()) or path.is_reserved():
        raise ValueError("不接受设备、流、网址或驱动器相对路径。")
    return path


def cell(v):
    if np.ma.is_masked(v):
        return None
    if isinstance(v, (bytes, np.bytes_)):
        v = v.decode("utf8", "replace")
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, (int, np.integer)):
        return str(v) if abs(int(v)) >= 2**53 else int(v)
    if isinstance(v, (float, np.floating)):
        return float(v) if math.isfinite(v) else None
    return str(v)[:256]


def preview(file, columns=None, limit=5):
    if file.stat().st_size > 96 * 1024**2:
        raise ValueError("预览限 96 MiB 以内的小表。请先用 inspect_catalog 检查表头。")
    if file.suffix.lower() == ".csv":
        with file.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            names = reader.fieldnames or []
            rows = list(islice(reader, limit))
    else:
        fmt = "votable" if file.suffix.lower() in (".vot", ".votable") else "fits"
        t = Table.read(file, format=fmt)
        names, rows = t.colnames, t[:limit]
    keys = columns or names[:16]
    if not set(keys).issubset(names):
        raise ValueError(f"未知列 {sorted(set(keys) - set(names))}。")
    return dict(status="ok", file=file, columns=keys,
                preview=[{key: cell(row[key]) for key in keys} for row in rows])


class Worker:
    def __init__(self, output, extra_roots=()):
        self.env = settings()
        self.output = Path(output).resolve()
        data = Path(self.env["data"]).resolve()
        if self.output.is_relative_to(data):
            raise ValueError("输出目录不可位于原始数据目录内。")
        self.roots = [data, (ROOT / "data").resolve(), self.output]
        self.roots.extend(Path(p).resolve() for p in extra_roots)

    def file(self, raw):
        raw = self.env["files"].get(raw, raw)
        p = (ROOT / local_name(raw)).resolve()
        if not any(p.is_relative_to(r) for r in self.roots) or not p.name.lower().endswith(FORMATS):
            raise ValueError("输入必须为允许目录内的本地星表，请用 doctor 查看可读目录。")
        if not p.is_file():
            raise FileNotFoundError(f"找不到星表 {p}")
        return p

    def folder(self, raw):
        p = local_name(raw)
        if p.name in ("workflow.json", "operation.json"):
            p = p.parent
        if not p.is_absolute():
            p = (self.output if len(p.parts) == 1 else ROOT) / p
        p = p.resolve()
        if p.parent != self.output or not re.fullmatch(r"\d{8}_[\w-]+", p.name) or not p.is_dir():
            raise ValueError("请使用 list_runs 返回的运行编号或目录。")
        return p

    @staticmethod
    def artifact(folder, filename):
        path = (folder / filename).resolve()
        if not path.is_relative_to(folder):
            raise ValueError("产物路径越界。")
        return path

    def summary(self, folder):
        for name in ("workflow.json", "operation.json"):
            manifest = self.artifact(folder, name)
            if manifest.is_file():
                break
        else:
            return None
        obj = read_json(manifest)
        if obj.get("status") != "ok":
            return None
        kind = obj.get("config", {}).get("task") or obj.get("arguments", {}).get("command")
        if "_gaia_query_" in folder.name:
            kind = "gaia_query"
        elif "_gaia_hr_" in folder.name:
            kind = "hr_diagram"
        stats = obj.get("stats") or obj.get("result", {})
        info = dict(run_id=folder.name, task=kind, directory=folder, config=manifest,
                    rows=stats.get("rows", stats.get("quality_sources")))
        for label, name in (("result", "result.fits"), ("result", "result.vot"), ("figure", "hr.png"),
                            ("figure", "figures/quality.png"), ("candidates", "candidates.fits"),
                            ("report", "report.md")):
            p = self.artifact(folder, name)
            if p.is_file():
                info[label] = p
        return info

    def history(self, task=None, limit=10):
        rows = []
        for p in sorted(self.output.glob("20*_*"), reverse=True):
            try:
                item = self.summary(self.folder(str(p)))
            except (OSError, ValueError, TypeError, AttributeError):
                continue
            if item and (not task or item["task"] == task):
                rows.append(item)
                if len(rows) == limit:
                    break
        return dict(status="ok", runs=rows)

    def workflow(self, ref, task=None):
        if ref == "last":
            if not task:
                raise NeedChoice("使用 last 时请指定 task。")
            for row in self.history(task, 50)["runs"]:
                if row["config"].name == "workflow.json":
                    ref = row["run_id"]
                    break
            else:
                raise FileNotFoundError(f"没有可复跑的 {task} 记录。")
        folder = self.folder(ref)
        manifest, entry = load_run(self.artifact(folder, "workflow.json"), self.output, task)
        self.artifact(folder, "result.fits")
        for filename in entry["config"]["files"].values():
            self.file(filename)
        return str(manifest)

    def compose(self, command, args):
        if set(args) - {"task", "recipe", "demo", "keep", "chunk"}:
            raise ValueError("compose 范围和匹配规则应写入 recipe.steps。")
        if args.get("demo"):
            if "recipe" in args:
                raise ValueError("demo 与 recipe 不能同时使用。")
            recipe = read_json(ROOT / "configs/demo.json")
            base = ROOT / "configs"
        else:
            if "recipe" not in args:
                raise NeedChoice("请提供结构化 recipe 或明确选择 demo=true。")
            recipe, base = args["recipe"], ROOT
        files = {}
        for k, value in recipe["files"].items():
            raw = value if value in self.env["files"] else str(base / local_name(value))
            files[k] = str(self.file(raw))
        cfg = check(dict(task="compose", files=files, steps=recipe["steps"], test=False,
                         keep=args.get("keep", False), chunk=args.get("chunk", 100000)))
        if command == "plan":
            return dict(status="ready", config=cfg, output_root=self.output, resources=preflight(cfg, self.output))
        result = execute(cfg, self.output, versions(self.env))
        result["figure"] = str(Path(result["directory"]) / "figures/quality.png")
        return result

    def invoke(self, name, arguments):
        if name not in TOOLS or set(arguments) - TOOLS[name]["inputSchema"]["properties"].keys():
            raise ValueError("未注册的工具或选项。")
        a = dict(arguments)
        if name == "list_runs":
            return self.history(**a)
        if name == "show_plot":
            info = self.summary(self.folder(a["ref"]))
            if not info or "figure" not in info:
                raise ValueError("未找到成功运行的图。")
            path = info["figure"]
            if path.stat().st_size > 3 * 1024**2:
                raise ValueError(f"图像过大，请从本地读取 {path}")
            data = path.read_bytes()
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("图像格式不符。")
            return dict(status="ok", figure=path, image=base64.b64encode(data).decode())
        if "file" in a:
            a["file"] = self.file(a["file"])
        if name == "preview_table":
            return preview(**a)

        # Parse defaults only. All option values come from the closed, typed MCP schema.
        command = ALIASES.get(name, name)
        argv = [command]
        if command in ("plan", "run"):
            if a["task"] == "compose":
                return self.compose(command, a)
            if "recipe" in a or a.pop("demo", False):
                raise ValueError("recipe 和 demo 仅用于 compose。")
            if sum(bool(a.get(k)) for k in ("sample", "bounds", "full")) > 1:
                raise ValueError("sample、bounds 和 full 互斥。")
            argv.append(a["task"])
        elif command == "inspect" and a.get("name") and a["name"] not in self.env["files"]:
            a["name"] = str(self.file(a["name"]))
        elif command == "rerun":
            a["ref"] = self.workflow(a["ref"], a.get("task"))
            argv.append(a["ref"])
        elif command == "compare":
            for k in ("base", "other"):
                a[k] = self.workflow(a[k])
                argv.append(a[k])
        elif command == "adql_query":
            from .gaia_online import tap_request
            tap_request(a.get("service", "gavo"), a["query"], a.get("maxrec", 150000))
            argv.append(a["query"])
        elif command in ("gaia_download", "gaia_query"):
            if command == "gaia_download":
                a["cone"] = a.pop("cones")
            cone = a["cone"][0] if command == "gaia_download" else a["cone"]
            argv.extend(["--cone", *map(str, cone)])
        elif "file" in a:
            argv.append(str(a["file"]))
            for key in ("radius", "epoch"):
                if key in a:
                    argv.append(f"--{key}={a[key]}")
        args = cli.parser().parse_args(argv)
        args.output_root = self.output
        for key, value in a.items():
            if key not in vars(args):
                raise ValueError(f"未知参数 {key}")
            setattr(args, key, value)
        res = cli.handle(args)
        if name == "doctor":
            res.update(read_roots=self.roots, topcat_jar=self.env.get("topcat"))
        if res.get("directory"):
            folder = Path(res["directory"])
            res.setdefault("run_id", folder.name)
            for key, filename in (("figure", "figures/quality.png"), ("candidates", "candidates.fits")):
                if (folder / filename).is_file():
                    res[key] = str(folder / filename)
        return res


def main():
    try:
        req = json.load(sys.stdin)
        with contextlib.redirect_stdout(sys.stderr):
            worker = Worker(req["output"], req["roots"])
            result = worker.invoke(req["name"], req["arguments"])
        payload = json.dumps(result, ensure_ascii=False, allow_nan=False, default=as_native)
    except NeedChoice as exc:
        payload = json.dumps({"status": "needs_input", "question": str(exc)}, ensure_ascii=False)
    except Exception as exc:
        payload = json.dumps({"status": "error", "type": type(exc).__name__, "error": str(exc)}, ensure_ascii=False)
    print(payload)
