"""Fixed-width survey tables. Scratch partitions live only inside the current run."""
from contextlib import ExitStack
from pathlib import Path

import numpy as np
from astropy.io import fits

from .sky import inside, separation


def bands(names):
    return [(f"{k}_{b}", ">i4" if k == "FLAG" else ">f8") for b in names
            for k in ("MAG", "ERR", "OBS_TIME", "FLAG")]


_coords = [("ROW", ">i8"), ("RA", ">f8"), ("DEC", ">f8")]
_sage = _coords + [("SAGE_ID", "S19")]
SCHEMAS = {
    "gri": np.dtype(_sage + bands("GRI")),
    "uv": np.dtype(_sage + bands("UV")),
    "dr16q": np.dtype(_coords + [("SDSS_NAME", "S24"), ("Z", ">f8"),
                                 ("SOURCE_Z", "S16"), ("ZWARNING", ">i8")]),
    "milliquas": np.dtype(_coords + [("NAME", "S32"), ("TYPE", "S8"), ("Z", ">f8"),
                                     ("ZCITE", "S16"), ("CITE", "S16")]),
}
ID_DTYPE = np.dtype([("SAGE_ID", "S19"), ("RA", ">f8"), ("DEC", ">f8")])
STRIPE = 0.5
NULL_FLAG = -2147483648


class Writer:
    """Emit an ordinary FITS BINTABLE without allocating the whole output."""
    def __init__(self, file, dtype, cfg, left, right):
        self.file, self.dtype = file, dtype
        h = fits.BinTableHDU(np.empty(0, dtype=dtype), name=file.stem.upper()).header
        assert h["NAXIS1"] == dtype.itemsize
        h["PRIMARY1"], h["SECOND2"] = left, right
        h["METHOD"], h["POLICY"] = cfg["method"], cfg["policy"]
        h["RADIUS"] = (float(cfg["radius"]), "Search radius in arcseconds")
        h["TEST"] = bool(cfg.get("test"))
        h["HISTORY"] = "1-based original row numbers. Primary selected by bounds, secondary padded."
        if "DZ" in dtype.names:
            h["HISTORY"] = "DZ = Z_DR16Q - Z_MQ where Z_VALID. May share a redshift source."
            h["HISTORY"] = "Milliquas v8 provenance: heasarc.gsfc.nasa.gov/W3Browse/all/milliquas.html"
        for idx, name in enumerate(dtype.names, 1):
            if name in {"RA", "DEC", "RA_2", "DEC_2"}:
                h[f"TUNIT{idx}"] = "deg"
            elif name == "SEP_ARCSEC":
                h[f"TUNIT{idx}"] = "arcsec"
            elif name.startswith(("MAG_", "ERR_")):
                h[f"TUNIT{idx}"] = "mag"
            elif name.startswith("FLAG_"):
                h[f"TNULL{idx}"] = NULL_FLAG
            elif name == "RIGHT_ROW":
                h[f"TNULL{idx}"] = -1
        self.header, self.rows = h, 0

    def __enter__(self):
        self.fp = self.file.open("xb")
        try:
            self.fp.write(fits.PrimaryHDU().header.tostring().encode("ascii"))
            self.offset = self.fp.tell()
            self.fp.write(self.header.tostring().encode("ascii"))
        except BaseException:
            self.fp.close()
            raise
        return self

    def write(self, a):
        assert a.dtype == self.dtype
        for k in self.dtype.names:
            if a[k].dtype.kind == "b":
                a[k].view("u1")[:] = np.where(a[k], ord("T"), ord("F"))
            elif a[k].dtype.kind == "S":
                # FITS A fields are space-padded, unlike NumPy's null-padded bytes.
                a[k] = np.char.ljust(a[k], a[k].dtype.itemsize, b" ")
        self.fp.write(a.tobytes())
        self.rows += len(a)

    def __exit__(self, kind, error, tb):
        try:
            if not kind:
                self.fp.write(bytes((-self.fp.tell()) % 2880))
                self.header["NAXIS2"] = self.rows
                self.fp.seek(self.offset)
                self.fp.write(self.header.tostring().encode("ascii"))
        finally:
            self.fp.close()


def _partition(data, keys, prefix, streams, stack):
    order = np.argsort(keys, kind="stable")
    sorted_keys = keys[order]
    for section in np.split(order, np.flatnonzero(np.diff(sorted_keys))+1):
        if not len(section):
            continue
        index = int(keys[section[0]])
        if index not in streams:
            streams[index] = stack.enter_context(Path(f"{prefix}-{index}").open("xb"))
        streams[index].write(data[section].tobytes())


def _id_partition(data):
    # Hash only routes to files. Equality is always checked on the complete ID.
    raw = np.ascontiguousarray(data["SAGE_ID"]).view("u1").reshape(len(data), 19)
    return (raw @ (np.arange(19, dtype=np.uint32)**3 + 17)) % 128


def stage(file, role, scratch, cfg, margin, log):
    """Scan unscaled, fixed-width FITS in file order once, selecting only relevant columns."""
    dtype = SCHEMAS[role]
    stripes, buckets = {}, {}
    selected = 0
    # Read just the FITS headers. Touching hdu.data would create a FITS_rec
    # mapping of the whole file and keep its backing store alive during staging.
    with fits.open(file, memmap=False, lazy_load_hdus=True, character_as_bytes=True) as hdus, ExitStack() as stack:
        hdu = next(h for h in hdus if isinstance(h, fits.BinTableHDU))
        cols = hdu.columns
        for name in dtype.names[1:]:
            if name not in cols.names:
                raise ValueError(f"{role} 缺少列 {name}")
            col = cols[name]
            if col.bscale not in (None, 1) or col.bzero not in (None, 0):
                raise ValueError(f"{role}.{name} 有额外缩放，需核实后转换。")
            if name in ("RA", "DEC") and (col.unit or "deg").lower() not in ("deg", "degree", "degrees"):
                raise ValueError(f"{role}.{name} 的单位不是度。")
            if col.null is not None and not name.startswith("FLAG_"):
                raise ValueError(f"{role}.{name} 含自定义空值 {col.null}，需明确映射。")
        rawtype = cols.dtype.newbyteorder(">")
        if (rawtype.itemsize != hdu.header["NAXIS1"] or rawtype.hasobject
                or any(str(col.format).lstrip("0123456789").startswith(("P", "Q", "X")) for col in cols)):
            raise ValueError(f"{role} 需要无变长数组的固定行宽 FITS 表。")
        nrows = hdu.header["NAXIS2"]
        chunk = min(cfg["chunk"], max(1, 48*1024**2 // rawtype.itemsize))
        log(f"{role} 读取 {nrows:,} 行，按 {chunk:,} 行分块选择天区")
        with open(file, "rb") as stream:
            stream.seek(hdu.fileinfo()["datLoc"])
            for start in range(0, nrows, chunk):
                n = min(chunk, nrows-start)
                raw = np.fromfile(stream, rawtype, count=n)
                if len(raw) != n:
                    raise OSError(f"{role} FITS 表数据截断。")
                idx = np.flatnonzero(inside(raw["RA"], raw["DEC"], cfg["bounds"], margin))
                if not len(idx):
                    continue
                data = np.empty(len(idx), dtype)
                data["ROW"] = idx + start + 1
                for name in dtype.names[1:]:
                    values = raw[name][idx]
                    target = dtype[name]
                    if target.kind == "S":
                        if values.dtype.kind != "S":
                            raise ValueError(f"{role}.{name} 应为文本，禁止经过浮点转换。")
                        values = np.char.strip(values)
                        if values.dtype.itemsize > target.itemsize and np.any(np.char.str_len(values) > target.itemsize):
                            raise ValueError(f"{role}.{name} 超出输出宽度。")
                    elif target.kind == "i":
                        limits = np.iinfo(target)
                        if values.dtype.kind not in "iu" or (values.min() < limits.min or values.max() > limits.max):
                            raise ValueError(f"{role}.{name} 无法按整数无损保存。")
                    data[name] = values
                    if cols[name].null is not None:
                        data[name][values == cols[name].null] = NULL_FLAG
                selected += len(data)
                k = np.floor((data["DEC"]+90) / STRIPE).astype("i4")
                _partition(data, k, scratch/role, stripes, stack)
                if "SAGE_ID" in dtype.names:
                    ids = np.empty(len(data), ID_DTYPE)
                    for name in ID_DTYPE.names:
                        ids[name] = data[name]
                    _partition(ids, _id_partition(ids), scratch/(role+"id"), buckets, stack)
    log(f"{role} 选中 {selected:,} 行")
    return selected, set(stripes)


def load_stripe(scratch, role, index, margin):
    """A 2r left halo accounts for competitors for all rights within r."""
    lo = index * STRIPE - 90
    side = int(np.ceil(margin / (3600 * STRIPE)))
    chunks = []
    dtype = SCHEMAS[role]
    total = 0
    for j in range(max(0, index-side), min(360, index+side)+1):
        p = scratch / f"{role}-{j}"
        if not p.exists():
            continue
        with p.open("rb") as f:
            while len(a := np.fromfile(f, dtype, count=100000)):
                if j != index:
                    d = a["DEC"]
                    a = a[(d >= lo-margin/3600-1e-12) & (d <= lo+STRIPE+margin/3600+1e-12)]
                total += len(a)
                if total > 2_500_000:
                    raise MemoryError("当前赤纬带及缓冲区超过 250 万行。请缩小天区或匹配半径。")
                if len(a):
                    chunks.append(a)
    return np.concatenate(chunks, dtype=dtype) if chunks else np.empty(0, dtype)


def audit_ids(scratch, radius):
    """Distinct shared IDs, multiplicity and agreement for unambiguous IDs only."""
    report = dict(left_blank=0, right_blank=0, left_duplicate_rows=0, right_duplicate_rows=0,
                  shared_ids=0, shared_unique=0, beyond_radius=0)
    for bucket in range(128):
        tables, ids, indices, counts = [], [], [], []
        for side, key in (("left", "gri"), ("right", "uv")):
            path = scratch / f"{key}id-{bucket}"
            data = np.fromfile(path, ID_DTYPE) if path.exists() else np.empty(0, ID_DTYPE)
            ok = data["SAGE_ID"] != b""
            report[side+"_blank"] += int((~ok).sum())
            table = data[ok]
            val, idx, num = np.unique(table["SAGE_ID"], return_index=True, return_counts=True)
            report[side+"_duplicate_rows"] += int(num[num > 1].sum())
            tables.append(table)
            ids.append(val)
            indices.append(idx)
            counts.append(num)
        _, i, j = np.intersect1d(*ids, assume_unique=True, return_indices=True)
        keep = (counts[0][i] == 1) & (counts[1][j] == 1)
        report["shared_ids"] += len(i)
        report["shared_unique"] += int(keep.sum())
        a, b = tables[0][indices[0][i[keep]]], tables[1][indices[1][j[keep]]]
        dist = separation(a["RA"], a["DEC"], b["RA"], b["DEC"])
        report["beyond_radius"] += int((dist > radius+1e-9).sum())
    return report
