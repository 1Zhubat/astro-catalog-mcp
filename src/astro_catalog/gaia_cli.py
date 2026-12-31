"""Public commands for the Gaia archive, local analysis and TOPCAT."""
from datetime import datetime
import json
import os
from pathlib import Path

from .catalogs import fingerprint, versions
from .planning import check
from .runs import directory, execute, save

COMMANDS = ("gaia_query", "gaia_download", "adql_query", "gaia_crossmatch",
            "topcat_open", "samp_send", "proper_motion", "hr_diagram")


def register(sub):
    for command, help_text in zip(COMMANDS, (
        "查询 Gaia DR3 圆形天区", "按多个检索圆缓存并合并 DR3", "执行 TAP 只读 SELECT",
        "保留所有主表记录并做 Gaia DR3 球面匹配", "启动或复用 TOPCAT 并确认加载",
        "向正在运行的 TOPCAT 发送本地表", "按 Gaia 自行传播至指定历元", "绘制 Gaia 观测赫罗图"
    )):
        p = sub.add_parser(command, help=help_text)
        if command in ("gaia_crossmatch", "topcat_open", "samp_send", "proper_motion", "hr_diagram"):
            p.add_argument("file", type=Path)
        if command in ("topcat_open", "samp_send", "gaia_crossmatch"):
            p.add_argument("--label")
            p.add_argument("--client")
            if command != "samp_send":
                p.add_argument("--jar", type=Path)
        if command in ("gaia_crossmatch", "gaia_query", "gaia_download", "adql_query"):
            services = ["gavo", "esa", "aip"]
            if command != "adql_query":
                services = ["auto", "vizier"] + services
            p.add_argument("--service", choices=services, default=services[0])
            p.add_argument("--network", choices=["auto", "system", "direct", "offline"], default="auto")
            p.add_argument("--maxrec", type=int, default=150000)
            if command == "adql_query":
                p.add_argument("query", help="单条 ADQL SELECT")
            else:
                p.add_argument("--cone", type=float, nargs=3, metavar=("RA", "DEC", "R_DEG"),
                               action="append" if command == "gaia_download" else "store",
                               required=command != "gaia_crossmatch")
        if command == "gaia_crossmatch":
            p.add_argument("--ra", default="ra")
            p.add_argument("--dec", default="dec")
            p.add_argument("--degrees", action="store_true")
            p.add_argument("--radius", type=float, required=True, help="角秒")
            p.add_argument("--open", action="store_true", help="结果在 TOPCAT 中打开")
        if command == "proper_motion":
            p.add_argument("--epoch", required=True, type=float, help="目标儒略年")
            p.add_argument("--from-epoch", type=float, help="默认读取 Gaia 表的 J2016.0")
        if command == "hr_diagram":
            p.add_argument("--min-snr", type=float)
            p.add_argument("--max-ruwe", type=float)
            p.add_argument("--strict-snr", action="store_true", help="排除等于最小视差信噪比的记录")
            p.add_argument("--strict-ruwe", action="store_true", help="排除等于最大 RUWE 的记录")


def display(args, env, path):
    from .topcat import open_table
    return open_table(path, launch=args.command != "samp_send", label=args.label, client=args.client,
                      jar=getattr(args, "jar", None) or os.getenv("TOPCAT_JAR") or env["topcat"])


def process(args, dest, out, record, log, cone):
    if args.command in ("proper_motion", "hr_diagram"):
        from .gaia_analysis import analyze
        return analyze(args, out, log)
    from . import gaia_online
    options = dict(cache=dest / ".gaia_cache", service=args.service, network=args.network,
                   limit=args.maxrec, log=log)
    if args.command == "adql_query":
        table, source = gaia_online.fetch(query=args.query, **options)
        record["sources"] = [source]
        file = out / "result.vot"
        table.write(file, format="votable")
    else:
        cones = args.cone if args.command == "gaia_download" else [cone or args.cone]
        table, record["sources"] = gaia_online.collect(cones, **options)
        file = out / "result.fits"
        table.write(file)
    return {"result": str(file), "rows": len(table)}


def handle(args, env, dest):
    if args.command in ("topcat_open", "samp_send"):
        return display(args, env, args.file)
    cross = args.command == "gaia_crossmatch"
    cone = None
    if cross:
        from . import gaia
        t = gaia.local(args.file, args.ra, args.dec, args.degrees)
        cone = gaia.cover(t, args.radius, args.cone)
    out = directory(dest, "gaia_query" if cross else args.command)
    record = {"status": "running", "arguments": vars(args), "cwd": str(Path.cwd()),
              "started": datetime.now().astimezone().isoformat()}
    def log(message):
        with (out / "run.log").open("a", encoding="utf8") as stream:
            print(f"{datetime.now():%H:%M:%S}  {message}", file=stream)
    try:
        if hasattr(args, "file"):
            record["input"] = fingerprint(args.file)
        if args.command in ("gaia_query", "gaia_download", "gaia_crossmatch", "adql_query"):
            import requests
            record["requests_version"] = requests.__version__
        log(json.dumps(vars(args), ensure_ascii=False, default=str))
        res = process(args, dest, out, record, log, cone)
        record.update(result=res, fingerprint=fingerprint(res["result"]), status="ok")
        log("完成")
    except BaseException as exc:
        record.update(status="failed", error=str(exc))
        log(str(exc))
        raise
    finally:
        record.update(finished=datetime.now().astimezone().isoformat())
        save(out / "operation.json", record)
    if not cross:
        return dict(res, status="ok", directory=str(out), config=str(out / "operation.json"))
    cfg = check(dict(task="gaia", files={"local": str(args.file.resolve()), "gaia": res["result"]},
                     radius=args.radius, cone=cone, provider=record["sources"][0]["service"],
                     ra=args.ra, dec=args.dec, degrees=args.degrees, bounds=None,
                     method="sky", policy="nearest", test=False, keep=True, chunk=100000))
    result = execute(cfg, dest, versions(env))
    result.update(candidates=str(Path(result["directory"]) / "candidates.fits"),
                  query=str(out / "operation.json"), service=cfg["provider"])
    if args.open:
        try:
            result["topcat"] = display(args, env, result["result"])
        except Exception as exc:
            result.update(status="display_failed", error=str(exc))
    return result
