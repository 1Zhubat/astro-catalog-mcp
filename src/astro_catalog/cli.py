"""Single JSON response per invocation; operations write progress into run.log."""
from __future__ import annotations
import argparse
import contextlib
import json
import sys
from pathlib import Path

from .catalogs import doctor, inventory, settings, versions
from .planning import TASKS, make_plan, preflight, NeedChoice
from .runs import as_native, compare, execute, replay
from . import gaia_cli


def parser():
    root = argparse.ArgumentParser(prog="astro-catalog", description="可复现的本地星表处理")
    root.add_argument("--output-root", type=Path, default=Path("outputs"), help="新运行的存放位置")
    sub = root.add_subparsers(dest="command", required=True)
    gaia_cli.register(sub)
    sub.add_parser("doctor", help="依赖和磁盘自检")
    p = sub.add_parser("inspect", help="检查表头和疑似副本")
    p.add_argument("name", nargs="?", help="数据别名或路径，省略时列出全部")
    p.add_argument("--details", action="store_true", help="输出全部列及类型")
    for mode in ("plan", "run"):
        p = sub.add_parser(mode, help="只检查配置" if mode == "plan" else "执行新任务")
        p.add_argument("task", choices=TASKS)
        group = p.add_mutually_exclusive_group()
        group.add_argument("--sample", action="store_true", help="真实小样本验收预设")
        group.add_argument("--bounds", type=float, nargs=4, metavar=("RA1", "RA2", "DEC1", "DEC2"))
        group.add_argument("--full", action="store_true", help="显式选择全量处理")
        p.add_argument("--method", choices=("sky", "id"))
        p.add_argument("--degrees", action="store_true", help="SAGE 已核实两表坐标为度")
        p.add_argument("--radius", type=float, help="匹配半径（角秒）")
        p.add_argument("--policy", choices=("sdss", "unique", "nearest"))
        p.add_argument("--keep", action="store_true", help="保留中间记录")
        p.add_argument("--chunk", type=int, default=100000)
        p.add_argument("--recipe", help="自定义组合 JSON")
    p = sub.add_parser("rerun", help="读取历史配置并重跑")
    p.add_argument("ref", help="目录、运行编号、workflow.json 或 last")
    p.add_argument("--task", choices=(*TASKS, "gaia"), help="使用 last 必填")
    p.add_argument("--radius", type=float)
    p.add_argument("--keep", action="store_true")
    p.add_argument("--chunk", type=int)
    p = sub.add_parser("compare", help="比较同类型任务结果")
    p.add_argument("base")
    p.add_argument("other")
    return root


def handle(args):
    env = settings()
    dest = args.output_root.resolve()
    if args.command == "doctor":
        return doctor(env, dest)
    if args.command == "inspect":
        inputs = inventory(env, args.name, args.details or bool(args.name))
        return {"status": "incomplete" if any("error" in t for t in inputs.values()) else "ok",
                "catalogs": inputs}
    if dest.is_relative_to(Path(env["data"]).resolve()):
        raise ValueError("请把输出位置放在原始星表目录之外。")
    if args.command in gaia_cli.COMMANDS:
        return gaia_cli.handle(args, env, dest)
    if args.command == "compare":
        return compare(args.base, args.other, dest)
    parent = None
    if args.command == "rerun":
        ver = versions(env)
        cfg, parent = replay(args, env, dest, ver)
    else:
        cfg = make_plan(args, env)
        if args.command == "plan":
            return {"status": "ready", "config": cfg, "output_root": str(dest),
                    "resources": preflight(cfg, dest)}
        ver = versions(env)
    return execute(cfg, dest, ver, parent)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            res = handle(args)
    except NeedChoice as e:
        res = {"status": "needs_input", "question": str(e)}
    except Exception as e:
        res = {"status": "error", "type": type(e).__name__, "error": str(e)}
    print(json.dumps(res, ensure_ascii=False, default=as_native, allow_nan=False, indent=2))
    return 0 if res["status"] in ("ok", "ready") else 2


if __name__ == "__main__":
    raise SystemExit(main())
