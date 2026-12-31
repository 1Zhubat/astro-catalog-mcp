"""Install verified, local stdio launch definitions. Never replace a conflicting server."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
try:
    import tomllib
except ImportError:
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[1]
NAME = "astro-catalog"
CLIENTS = ("vscode", "claude", "codex")


def locations():
    home = Path.home()
    base = Path(os.getenv("APPDATA", home/"AppData/Roaming"))
    if sys.platform == "darwin":
        base = home/"Library/Application Support"
    elif os.name != "nt":
        base = Path(os.getenv("XDG_CONFIG_HOME", home/".config"))
    code = base / "Code/User/mcp.json"
    return dict(vscode=code, claude=home/".claude.json", codex=home/".codex/config.toml")


def definition(python):
    script = ROOT / "astro_mcp.py"
    base = dict(command=str(Path(sys.executable).absolute()),
                args=["-I", "-X", "utf8", str(script), "--python", str(python.absolute())])
    return dict(type="stdio", **base)


def config_for(client, launch):
    if client == "codex":
        return "mcp_servers", {key: launch[key] for key in ("command", "args")} | {
            "startup_timeout_sec": 30, "tool_timeout_sec": 1800}
    return ("servers" if client == "vscode" else "mcpServers"), launch


def decode(client, raw):
    if not raw.strip():
        return {}
    text = raw.decode("utf-8-sig")
    return tomllib.loads(text) if client == "codex" else json.loads(text)


def render(client, raw, launch):
    obj = decode(client, raw)
    key, entry = config_for(client, launch)
    servers = obj.setdefault(key, {})
    if NAME in servers:
        if servers[NAME] != entry:
            raise ValueError(f"{client} 已有不同的 {NAME} 配置，保留原设置。")
        return raw
    servers[NAME] = entry
    if client == "codex":
        section = f"\n[{key}.{NAME}]\n" + "".join(
            f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in entry.items())
        updated = raw + section.encode("utf8")
    else:
        updated = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf8")
    if decode(client, updated) != obj:
        raise ValueError(f"{client} 原有配置未能无损保留，未保存。")
    return updated


def register(client, path, launch, check=False):
    if path.is_symlink():
        raise ValueError(f"拒绝覆盖配置链接 {path}")
    old = path.read_bytes() if path.exists() else b""
    updated = render(client, old, launch)
    if old == updated:
        return {"path": str(path), "status": "verified"}
    if check:
        raise ValueError(f"缺少 {client} 中的 {NAME} 配置。")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = path.with_name(f"{path.name}.before-{NAME}-{datetime.now():%Y%m%d%H%M%S%f}.bak")
        shutil.copy2(path, backup)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(updated)
    try:
        if (path.read_bytes() if path.exists() else b"") != old:
            raise RuntimeError(f"{path} 在安装期间发生变化，未覆盖。")
        os.replace(temp, path)
        if path.read_bytes() != updated:
            raise RuntimeError(f"回读配置失败 {path}")
    finally:
        temp.unlink(missing_ok=True)
    return {"path": str(path), "status": "installed"}


def main():
    p = argparse.ArgumentParser(description="为 AstroWorkflow 生成 MCP 启动配置，可选用户级安装")
    p.add_argument("--client", choices=CLIENTS, action="append", default=[])
    p.add_argument("--python", type=Path, default=Path(sys.executable), help="天文环境的 Python")
    p.add_argument("--check", action="store_true", help="只核对已安装配置")
    args = p.parse_args()
    launch = definition(args.python)
    import mcp  # Fail before changing client settings if this interpreter has no SDK.
    subprocess.run([str(args.python), "-I", "-X", "utf8", str(ROOT/"astro.py"), "--help"],
                   cwd=ROOT, stdout=subprocess.DEVNULL, check=True, timeout=30)
    dest = ROOT / "dist/mcp"
    if not args.check:
        dest.mkdir(parents=True, exist_ok=True)
        for client, filename in zip(CLIENTS, ("vscode.json", "astro-catalog.json", "codex.toml")):
            (dest/filename).write_bytes(render(client, b"", launch))
    paths = locations()
    result = {c: register(c, paths[c], launch, args.check) for c in args.client}
    print(json.dumps({"status":"ok", "clients":result, "templates":str(dest)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
