"""Opt-in Gaia diagnostics. No changes to matching or to input rows."""
import os
import warnings

import numpy as np
import astropy.units as u
from astropy.coordinates import SkyCoord
from astropy.table import Table
from astropy.time import Time
from astropy.utils import iers

from .gaia import values
from .planning import NeedChoice


def propagate(t, epoch, origin=None):
    if origin is None:
        origin = t.meta.get("GAIAEPOC", t.meta.get("EPOCH"))
    if origin is None:
        raise NeedChoice("请核实输入坐标的儒略年并指定 --from-epoch。")
    if not np.isfinite([origin, epoch]).all():
        raise ValueError("请提供有限的儒略年。")
    if set(t.colnames) & {"ra_epoch", "dec_epoch", "pm_applied"}:
        raise ValueError("已有传播结果列，请使用原表。")
    coords = ("gaia_ra", "gaia_dec") if "gaia_ra" in t.colnames else ("ra", "dec")
    ra, dec, pmra, pmdec = (values(t, key) for key in (*coords, "pmra", "pmdec"))
    valid = np.isfinite([ra, dec, pmra, pmdec]).all(axis=0)
    x, y = np.full(len(t), np.nan), np.full(len(t), np.nan)
    if valid.any():
        # No inferred distances or radial velocities for the 2D propagation.
        with iers.conf.set_temp("auto_download", False), warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=".*distance overridden.*")
            start = SkyCoord(ra[valid]*u.deg, dec[valid]*u.deg,
                             pm_ra_cosdec=pmra[valid]*u.mas/u.yr, pm_dec=pmdec[valid]*u.mas/u.yr,
                             obstime=Time(origin, format="jyear", scale="tcb"))
            moved = start.apply_space_motion(new_obstime=Time(epoch, format="jyear", scale="tcb"))
        x[valid], y[valid] = moved.ra.deg, moved.dec.deg
    t["ra_epoch"], t["dec_epoch"], t["pm_applied"] = x*u.deg, y*u.deg, valid
    t.meta.update(PMSTART=origin, PMEND=epoch, PMMODEL="2D pmra = dRA/dt * cos(dec); no RV")
    return dict(propagated=int(valid.sum()), missing=int((~valid).sum()), epoch=epoch, origin=origin)


def hr_sample(t, snr, ruwe, *, strict_snr=False, strict_ruwe=False):
    if (strict_snr and snr is None) or (strict_ruwe and ruwe is None):
        raise ValueError("严格边界需要同时提供对应的质量阈值。")
    if any(v is not None and (not np.isfinite(v) or v <= 0) for v in (snr, ruwe)):
        raise ValueError("质量阈值应为有限正数。")
    p, g, bp, rp = [values(t, k) for k in
                    ("parallax", "phot_g_mean_mag", "phot_bp_mean_mag", "phot_rp_mean_mag")]
    good = np.isfinite([p, g, bp, rp]).all(axis=0) & (p > 0)
    if snr is not None:
        err = values(t, "parallax_error")
        good &= np.isfinite(err) & (err > 0) & ((p > snr * err) if strict_snr else (p >= snr * err))
    if ruwe is not None:
        r = values(t, "ruwe")
        good &= np.isfinite(r) & (r > 0) & ((r < ruwe) if strict_ruwe else (r <= ruwe))
    indices = np.flatnonzero(good)
    if "source_id" in t.colnames:
        ids = t["source_id"]
        if ids.dtype.kind not in "iu":
            raise ValueError("source_id 必须保留为整数。")
        indices = indices[~np.ma.getmaskarray(ids)[indices]]
        _, first = np.unique(ids[indices], return_index=True)
        indices = indices[np.sort(first)]
    if not len(indices):
        raise ValueError("没有满足测光、正视差与所选质量条件的数据。")
    sample = t[indices]
    sample["BP_RP_HR"] = (bp[indices] - rp[indices]) * u.mag
    sample["M_G_HR"] = (g[indices] + 5*np.log10(p[indices]) - 10) * u.mag
    return sample


def plot_hr(sample, out):
    os.environ.setdefault("MPLCONFIGDIR", str(out / ".mpl"))
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    fig, ax = plt.subplots(figsize=(6.6, 7.4))
    fig.subplots_adjust(left=.14, right=.97, top=.9, bottom=.16)
    ax.scatter(sample["BP_RP_HR"], sample["M_G_HR"], s=6, linewidths=0, alpha=.55, color="#176587")
    ax.invert_yaxis()
    ax.set(xlabel="BP − RP  (mag)", ylabel="Absolute G  (mag)")
    ax.set_title(f"Gaia DR3   /   {len(sample):,} sources", loc="left", fontsize=16, pad=16)
    ax.grid(alpha=.15)
    ax.set_axisbelow(True)
    fig.text(.14, .035, "Inverse parallax · no extinction or zero-point correction",
             ha="left", fontsize=8, color="#506577")
    fig.savefig(out / "hr.png", dpi=160, bbox_inches="tight", pad_inches=.2)
    plt.close(fig)


def analyze(args, out, log):
    t = Table.read(args.file)
    if args.command == "proper_motion":
        info = propagate(t, args.epoch, args.from_epoch)
        log("按 pmra = dRA/dt × cos(Dec)、pmdec（mas/yr）做二维传播。原坐标保留。")
    else:
        t = hr_sample(t, args.min_snr, args.max_ruwe,
                      strict_snr=args.strict_snr, strict_ruwe=args.strict_ruwe)
        plot_hr(t, out)
        info = dict(figure=str(out / "hr.png"))
        log("仅使用有效测光与正视差，按 Gaia 编号去重。反视差估算绝对星等，未改正消光和视差零点。")
    t.write(out / "result.fits")
    return dict(info, rows=len(t), result=str(out / "result.fits"))
