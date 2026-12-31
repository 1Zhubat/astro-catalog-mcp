"""Bounded Gaia DR3 downloads. Cache only validated, complete public responses."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tempfile
import xml.etree.ElementTree as ET

import numpy as np
import requests
from astropy.table import Table, vstack

from . import sky

TAP = {"gavo": ("https://dc.g-vo.org/tap/sync", "gaia.dr3lite"),
       "esa": ("https://gea.esac.esa.int/tap-server/tap/sync", "gaiadr3.gaia_source"),
       "aip": ("https://gaia.aip.de/tap/sync", "gaiadr3.gaia_source")}
VIZIER = "https://vizier.cfa.harvard.edu/viz-bin/asu-tsv"
COLUMNS = ("source_id ra dec parallax parallax_error pmra pmdec pmra_error pmdec_error "
           "phot_g_mean_mag phot_bp_mean_mag phot_rp_mean_mag ruwe radial_velocity").split()
VIZCOLS = "Source RA_ICRS DE_ICRS Plx e_Plx pmRA pmDE e_pmRA e_pmDE Gmag BPmag RPmag RUWE RV".split()
UNITS = [None, "deg", "deg", "mas", "mas"] + ["mas/yr"] * 4 + ["mag"] * 3 + [None, "km/s"]


def cone_values(cone):
    ra, dec, radius = map(float, cone)
    sky.inside([ra], [dec], None)
    if not 0 < radius <= 180:
        raise ValueError("检索圆半径必须为正数且不超过 180 度。")
    return ra, dec, radius


def tap_request(service, query, limit):
    if not re.match(r"(?i)^\s*select\b", query) or ";" in query.rstrip().removesuffix(";"):
        raise ValueError("仅支持一条只读 ADQL SELECT。")
    return TAP[service][0], dict(REQUEST="doQuery", LANG="ADQL", FORMAT="votable",
                                 QUERY=query.strip().rstrip(";"), MAXREC=limit)


def cone_request(service, cone, limit):
    ra, dec, r = cone_values(cone)
    if service == "vizier":
        return VIZIER, {"-source": "I/355/gaiadr3", "-c": f"{ra:.8f} {dec:+.8f}",
                        "-c.rd": f"{r:.8f}", "-out.max": limit, "-out": ",".join(VIZCOLS)}
    q = (f"SELECT {','.join(COLUMNS)} FROM {TAP[service][1]} WHERE "
         f"1=CONTAINS(POINT('ICRS',ra,dec),CIRCLE('ICRS',{ra:.14g},{dec:.14g},{r:.14g}))")
    return tap_request(service, q, limit)


def votable(raw):
    if re.search(br"<!DOCTYPE|<!ENTITY", raw, re.I):
        raise ValueError("不接受外部 XML 声明。")
    root = ET.fromstring(raw)
    for node in root.iter():
        if node.tag.endswith("STREAM") and any(k.endswith("href") for k in node.attrib):
            raise ValueError("不读取外部数据流。")
    statuses = [e for e in root.iter() if e.get("name") == "QUERY_STATUS"]
    for status in statuses:
        if status.get("value") != "OK":
            raise ValueError(f"TAP {status.get('value')} {(status.text or '')[:240]}")
    if not statuses:
        raise ValueError("缺少 TAP 查询状态。")
    return Table.read(io.BytesIO(raw), format="votable", use_names_over_ids=True)


def vizier_table(raw):
    if (b"#Name: I/355/gaiadr3" not in raw or not raw.endswith(b"\n\n")
            or re.search(br"(?im)^#.*(?:truncated|overflow|error=|error:)", raw)):
        raise ValueError("VizieR 响应缺失、报错或截断。")
    lines = [s for s in raw.decode("utf8").splitlines() if s and not s.startswith("#")]
    if len(lines) < 3 or lines[0].split("\t") != VIZCOLS:
        raise ValueError("VizieR 表头不完整。")
    rows = [line.split("\t") for line in lines[3:]]
    if any(len(r) != len(COLUMNS) for r in rows):
        raise ValueError("VizieR 数据列数不符。")
    t = Table()
    for i, name in enumerate(COLUMNS):
        t[name] = (np.array([int(row[i]) for row in rows], dtype=np.int64) if not i else
                   np.array([float(row[i].strip() or "nan") for row in rows], dtype=float))
    return t


def normalize(t):
    data = Table()
    for name, unit in zip(COLUMNS, UNITS):
        col = t[name]
        if name == "source_id":
            if col.dtype.kind not in "iu" or np.any(np.ma.getmaskarray(col)):
                raise ValueError("Gaia 编号必须是无缺失的整数。")
            data[name] = np.asarray(col, dtype=np.int64)
        else:
            data[name] = np.ma.asarray(col, dtype=float).filled(np.nan)
            data[name].unit = unit
    ids = data["source_id"]
    if np.any(ids <= 0) or len(np.unique(ids)) != len(ids):
        raise ValueError("Gaia DR3 编号无效或重复。")
    sky.inside(data["ra"], data["dec"], None)
    return data


def download(url, params, mode):
    with requests.Session() as client:
        client.trust_env = mode == "system"
        with client.get(url, params=params, timeout=(12, 90), stream=True,
                        allow_redirects=False) as res:
            if res.status_code != 200:
                raise ValueError(f"HTTP {res.status_code}")
            data = bytearray()
            for block in res.iter_content(65536):
                data.extend(block)
                if len(data) > 128 * 1024**2:
                    raise ValueError("响应超过 128 MiB，请分小天区。")
            return bytes(data)


def fetch(cache, network, service, limit, log, *, cone=None, query=None):
    if not 1 <= limit <= 1_000_000:
        raise ValueError("maxrec 须在 1 和 1000000 之间。")
    services = ["gavo", "vizier", "esa"] if service == "auto" else [service]
    errors = []
    pending = []

    def parse(payload, backend):
        t = vizier_table(payload) if backend == "vizier" else votable(payload)
        if len(t) >= limit:
            raise ValueError("结果达到 maxrec，可能截断。请缩小范围或增大上限。")
        return normalize(t) if cone is not None else t

    for backend in services:
        url, params = (cone_request(backend, cone, limit) if cone is not None
                       else tap_request(backend, query, limit))
        key = hashlib.sha256(json.dumps([url, params], sort_keys=True).encode()).hexdigest()
        path = cache / (key + ".raw")
        meta = {"service": backend, "url": url, "params": params, "file": str(path)}
        if path.is_file():
            try:
                digest, raw = path.read_bytes().split(b"\n", 1)
                if digest.decode() != hashlib.sha256(raw).hexdigest():
                    raise ValueError("缓存校验失败")
                table = parse(raw, backend)
                log(f"{backend} cache {len(table)}")
                return table, dict(meta, network="cache", sha256=digest.decode(), rows=len(table))
            except Exception as exc:
                log(f"{backend} 缓存无法使用 {exc}")
        pending.append((backend, url, params, path, meta))
    if network == "offline":
        raise FileNotFoundError("无有效离线缓存。")
    for backend, url, params, path, meta in pending:
        modes = [network]
        if network == "auto":
            modes = ["system", "direct"] if requests.utils.get_environ_proxies(url) else ["system"]
        for mode in modes:
            try:
                raw = download(url, params, mode)
                table = parse(raw, backend)
            except Exception as exc:
                detail = type(exc).__name__ if isinstance(exc, requests.RequestException) else str(exc)[:260]
                errors.append(f"{backend}/{mode} {detail}")
                log(errors[-1])
                continue
            digest = hashlib.sha256(raw).hexdigest()
            cache.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=cache, delete=False) as f:
                f.write(digest.encode() + b"\n" + raw)
            os.replace(f.name, path)
            log(f"{backend}/{mode} {len(table)} rows")
            return table, dict(meta, network=mode, sha256=digest, rows=len(table))
    raise RuntimeError("查询未获得完整响应。" + " | ".join(errors))


def collect(cones, **options):
    # Resume at cone granularity. Each successful request is cached before the next.
    tables, history = [], []
    for cone in cones:
        t, source = fetch(cone=cone, **options)
        tables.append(t)
        history.append(source)
    if not tables:
        raise ValueError("至少指定一个天区。")
    result = vstack(tables, join_type="exact") if len(tables) > 1 else tables[0]
    _, first = np.unique(result["source_id"], return_index=True)
    result = result[np.sort(first)]
    result.meta.update(CATALOG="Gaia DR3", EPOCH=2016.0, RADESYS="ICRS")
    if len(cones) == 1:
        result.meta.update(CENRA=cones[0][0], CENDEC=cones[0][1], CONERAD=cones[0][2],
                           PROVIDER=history[0]["service"])
    return result, history
