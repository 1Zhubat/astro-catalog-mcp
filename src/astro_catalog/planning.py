"""Validated local operation parameters. Natural-language decisions stay in the skill."""
import math
from pathlib import Path
from .catalogs import SOURCES, read_json, resources

SAMPLES = {"star": [146, 148, -2, 1], "sage": [305, 305.5, 18, 18.5], "qso": [145, 148, 25, 28]}
TASKS = (*SAMPLES, "compose")


class NeedChoice(ValueError):
    pass


def make_plan(args, env):
    if args.task == "compose":
        if not args.recipe:
            raise NeedChoice("请提供 --recipe 指向操作列表和数据路径。")
        if args.sample or args.full or args.bounds or args.radius or args.method or args.policy:
            raise ValueError("自定义任务的范围、匹配半径与规则应写入 recipe 的 steps。")
        path = Path(args.recipe).resolve()
        obj = read_json(path)
        if not isinstance(obj.get("files"), dict):
            raise ValueError("recipe 需要 files 和 steps。")
        files = {k: str((path.parent / v).resolve()) for k, v in obj["files"].items()}
        return check({"task": "compose", "files": files, "steps": obj.get("steps"),
                      "keep": args.keep, "test": False, "chunk": args.chunk})
    if args.recipe:
        raise ValueError("仅 compose 使用 --recipe。")
    task = args.task
    if not (args.full or args.sample or args.bounds):
        raise NeedChoice("需要确定运行范围。--sample 使用试验参数，--bounds 指定天区，--full 表示全量。")
    if not args.sample and task != "star":
        missing = []
        if not args.method and task == "sage":
            missing.append("关联方法 --method sky 或 id（须已核实跨表编号含义）")
        if not args.radius:
            missing.append("匹配或 ID 位置核验半径 --radius（角秒）")
        if not args.policy:
            missing.append("候选规则 --policy unique 或 nearest")
        if task == "sage" and not args.degrees:
            missing.append("两表 RA/DEC 单位已核实为度 --degrees")
        if missing:
            raise NeedChoice("请确定" + "、".join(missing))
    cfg = {"task": task, "files": {k: env["files"][k] for k in SOURCES[task]},
           "bounds": SAMPLES[task] if args.sample else args.bounds,
           "test": args.sample, "keep": args.keep, "chunk": args.chunk,
           "method": args.method or "sky", "policy": args.policy or ("sdss" if task == "star" else "unique"),
           "radius": args.radius if args.radius is not None else 1.0,
           "coordinate_unit": "deg", "degrees_confirmed": bool(args.degrees or task != "sage")}
    if task == "star":
        cfg.update(java=env["java"], jar=env["jar"])
    return check(cfg)


def check(cfg):
    task = cfg["task"]
    if task not in (*TASKS, "gaia"):
        raise ValueError("未知任务")
    if type(cfg["chunk"]) is not int or not 1 <= cfg["chunk"] <= 2_000_000:
        raise ValueError("分块行数需要在 1 到 2000000 之间。")
    if task == "gaia":
        from .gaia import validate
        validate(cfg)
    elif task == "compose":
        from .compose import validate
        validate(cfg)
    else:
        if set(cfg["files"]) != set(SOURCES[task]):
            raise ValueError("输入星表与任务不匹配。")
        rad, b = cfg["radius"], cfg["bounds"]
        if not math.isfinite(rad) or not 0 < rad <= 648000:
            raise ValueError("匹配半径应为 0 到 648000 角秒之间的正数。")
        if b is not None and (len(b) != 4 or not all(math.isfinite(x) for x in b)
                              or not (0 <= b[0] <= 360 and 0 <= b[1] <= 360
                                      and b[0] != b[1] and -90 <= b[2] < b[3] <= 90)):
            raise ValueError("天区格式为 RA起 RA止 DEC下限 DEC上限，单位为度。")
        if cfg["method"] not in (("sky", "id") if task == "sage" else ("sky",)):
            raise ValueError("只有 SAGE 补列支持按已核实的 SAGE_ID 匹配。")
        if cfg["policy"] not in (("sdss",) if task == "star" else ("unique", "nearest")):
            raise ValueError("候选规则与任务不符。")
        if task == "sage" and not cfg["test"] and not cfg["degrees_confirmed"]:
            raise NeedChoice("SAGE 表头缺少单位，请先确认 RA/DEC 单位为度。")
    for path in cfg["files"].values():
        if not Path(path).is_file():
            raise FileNotFoundError(f"缺少输入文件 {path}")
    if task == "star" and (not cfg["java"] or not Path(cfg["jar"]).is_file()):
        raise FileNotFoundError("恒星合成需要 Java 与 STILTS，请运行 doctor。")
    return cfg


def preflight(cfg, dest):
    res = resources(dest)
    if not res["writable"]:
        raise PermissionError(f"输出目录不可写 {dest}")
    if cfg["task"] not in ("compose", "gaia") and cfg["bounds"] is None:
        # Estimate peak scratch + results, not just one input table.
        gib = {"star": 6, "sage": 45, "qso": 3}[cfg["task"]]
    else:
        gib = 0.12
    if res["free_bytes"] < gib * 1024**3:
        raise OSError(f"预估至少需要 {gib:g} GiB 空间，目标盘空间不足。")
    if res["available_ram"] < 256 * 1024**2:
        raise MemoryError("剩余可用内存不足 256 MiB，请释放内存后重试。")
    return dict(res, estimated_disk_gib=gib)
