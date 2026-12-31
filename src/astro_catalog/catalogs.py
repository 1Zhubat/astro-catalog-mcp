"""Read-only inventory, fingerprints and resource checks. Do not dereference duplicates."""
from __future__ import annotations

import csv
import gzip
import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import psutil
from astropy.io import fits

from . import __version__

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {"star": ("lamost", "sdss"), "sage": ("gri", "uv"), "qso": ("dr16q", "milliquas")}
NOTES = {
    "lamost": "以目录 ra/dec 为准，ra_obs/dec_obs 为光纤指向。obsid 标识观测。",
    "sdss": "原项目按度解释坐标，specObjID 以原始文本保留。",
    "gri": "主表。核实 SAGE_ID 是否跨版本对应。请区分未检出和有效零值。",
    "uv": "补充表。SAGE_ID 的名称相同不能证明对应同一来源。",
    "dr16q": "使用主 RA/DEC 及 Z、SOURCE_Z，保留来源。",
    "milliquas": "注意分类、估计红移和 SDSS 共同来源。"
}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def settings():
    override = os.environ.get("ASTRO_CONFIG")
    path = Path(override) if override else ROOT / "configs/local.json"
    if not override and not path.exists():
        path = ROOT / "configs/example.json"
    cfg = read_json(path)
    base = path.resolve().parent.parent
    root = (base / Path(os.environ.get("ASTRO_DATA") or cfg["data"]).expanduser()).resolve()
    topcat = cfg.get("topcat_jar")
    if topcat:
        topcat = str((base / Path(topcat).expanduser()).resolve())
    jar = Path(os.environ.get("STILTS_JAR") or cfg["jar"])
    jar = jar if jar.is_absolute() else path.resolve().parent.parent / jar
    files = {k: str((root / v).resolve()) for k, v in cfg["catalogs"].items()}
    return {"data": str(root), "files": files, "jar": str(jar.resolve()),
            "java": shutil.which("java") or "", "topcat": topcat}


def fingerprint(path):
    """Small deterministic probes catch content changes without scanning 10 GB per CLI call."""
    file = Path(path)
    st = file.stat()
    digest = hashlib.sha256()
    with file.open("rb") as f:
        for offset in sorted({0, max(0, st.st_size // 2 - 32768), max(0, st.st_size - 65536)}):
            f.seek(offset)
            digest.update(f.read(65536))
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "sample_sha256": digest.hexdigest()}


def versions(env):
    info = {key: importlib.metadata.version(key) for key in
            ("astropy", "numpy", "scipy", "matplotlib", "psutil")}
    info.update(astro_catalog=__version__, python=sys.version.split()[0])
    if env["java"] and Path(env["jar"]).is_file():
        try:
            call = subprocess.run([env["java"], "-jar", env["jar"], "-version"],
                                  capture_output=True, timeout=20, check=True)
            lines = (call.stdout + call.stderr).decode(errors="replace").splitlines()
            info["stilts"] = next(s.strip() for s in lines if "STILTS version" in s)
            info["jvm"] = next(s.strip() for s in lines if "JVM:" in s)
        except (OSError, subprocess.SubprocessError, StopIteration):
            info["stilts"] = "unavailable"
    return info


def header(file):
    p = Path(file)
    if p.suffix.lower() == ".csv":
        with p.open(encoding="utf-8-sig", newline="") as fh:
            names = next(csv.reader(fh))
        return {"format": "csv", "rows": None, "columns": names, "units": {},
                "note": "CSV 首行无类型及单位。运行时统计记录数。"}
    opener = gzip.open if p.suffix.lower() == ".gz" else open
    # Avoid fits.open on gzip here; it may seek to the very end to determine length.
    with opener(p, "rb") as f:
        for hdu in range(64):
            h = fits.Header.fromfile(f)
            if h.get("XTENSION", "").strip() in ("BINTABLE", "TABLE"):
                fields = range(1, h["TFIELDS"] + 1)
                names = [h.get(f"TTYPE{i}", f"col{i}") for i in fields]
                return {"format": "fits.gz" if opener is gzip.open else "fits",
                        "hdu": hdu, "extname": h.get("EXTNAME"), "rows": h["NAXIS2"],
                        "columns": names, "units": {n: h[f"TUNIT{i}"] for i, n in enumerate(names, 1)
                                                    if h.get(f"TUNIT{i}")},
                        "types": {n: h[f"TFORM{i}"] for i, n in enumerate(names, 1)},
                        "frame": h.get("RADESYS", h.get("RADECSYS")), "equinox": h.get("EQUINOX")}
            if h.data_size_padded:
                f.seek(h.data_size_padded, 1)
    raise ValueError(f"找不到 FITS 表扩展 {p}")


def inventory(env, name=None, details=False):
    targets = env["files"] if not name else {name: env["files"].get(name, name)}
    results = {}
    for key, file in targets.items():
        p = Path(file).resolve()
        entry = {"path": str(p), "notes": NOTES.get(key, "")}
        results[key] = entry
        try:
            meta = header(p)
            names = meta["columns"]
            entry.update(size=p.stat().st_size, columns_count=len(names))
            coords = [n for n in names if n.lower() in ("ra", "dec") or
                      n.lower().startswith(("ra_", "dec_")) or n.lower().endswith(("_ra", "_dec"))]
            entry["coordinate_candidates"] = {n: meta["units"].get(n, "未标注") for n in coords}
            if not details:
                for prop in ("columns", "units", "types"):
                    meta.pop(prop, None)
            entry.update(meta)
            dup = p.parent / "scource_file" / p.name
            entry["possible_copies"] = []
            if dup.is_file() and dup.stat().st_size == p.stat().st_size:
                entry["possible_copies"].append(str(dup))
            zpath = p.with_suffix(p.suffix + ".zip")
            if zpath.is_file() and zipfile.is_zipfile(zpath):
                with zipfile.ZipFile(zpath) as z:
                    if any(Path(i.filename).name == p.name for i in z.infolist()):
                        entry["possible_copies"].append(str(zpath))
        except (OSError, ValueError, EOFError, StopIteration) as e:
            entry["error"] = str(e) or "文件为空"
    return results


def resources(dest):
    base = Path(dest).resolve()
    while not base.exists():
        base = base.parent
    return {"free_bytes": shutil.disk_usage(base).free, "available_ram": psutil.virtual_memory().available,
            "writable": base.is_dir() and os.access(base, os.W_OK)}


def doctor(env, dest):
    vers = versions(env)
    res = resources(dest)
    missing = [p for p in [*env["files"].values(), env["jar"]] if not Path(p).is_file()]
    if not env["java"]:
        missing.append("java")
    elif vers.get("stilts") == "unavailable":
        missing.append("STILTS/JVM")
    if not res["writable"]:
        missing.append(str(dest))
    return {"status": "incomplete" if missing else "ok", "python": sys.executable,
            "java": env["java"], "jar": env["jar"], "data": env["data"], "missing": missing,
            "versions": vers, "outputs": str(dest), **res}
