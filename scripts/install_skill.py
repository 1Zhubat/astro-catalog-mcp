"""Install a small Codex entry for the current user. No PATH or registry edits."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
NAME = "astro-catalog"
SOURCE = ROOT / "skills" / NAME


def install(base, update=False):
    target = base / NAME
    if target.is_symlink() or target.resolve().parent != base.resolve():
        raise ValueError("技能位置为链接，请先检查目标目录。")
    marker = target / "runtime.json"
    files = {p.relative_to(SOURCE): p.read_bytes() for p in SOURCE.rglob("*") if p.is_file()}
    config = {"owner": "AstroWorkflow/astro-catalog", "python": sys.executable,
              "entry": str(ROOT / "astro.py"), "project": str(ROOT)}
    files[Path("runtime.json")] = json.dumps(config, ensure_ascii=False, indent=2).encode()
    if target.exists():
        if not marker.is_file() or json.loads(marker.read_text(encoding="utf-8")).get("owner") != config["owner"]:
            raise FileExistsError(f"保留已有的同名技能，未写入 {target}")
        if not update:
            raise FileExistsError(f"{target} 已安装。更新请使用 --update。")
    for rel in files:
        path = target / rel
        if path.is_symlink() or not path.resolve().is_relative_to(target.resolve()):
            raise ValueError(f"检测到非预期的链接 {path}")
    for rel, data in files.items():
        path = target / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and path.read_bytes() == data:
            continue
        path.write_bytes(data)
    for rel, data in files.items():
        if (target / rel).read_bytes() != data:
            raise IOError(f"技能安装校验失败 {rel}")
    print(json.dumps({"installed": str(target), "files": len(files), **config}, ensure_ascii=False))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--update", action="store_true", help="更新本工具之前安装的技能")
    p.add_argument("--base", type=Path, default=Path.home()/".agents"/"skills")
    args = p.parse_args()
    install(args.base, args.update)
