"""Rebuild the three README figures from the four run directories in the example."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.lines import Line2D
from matplotlib.ticker import StrMethodFormatter
import numpy as np
from astropy.table import Table

from astro_catalog.catalogs import fingerprint


BG, PANEL, RULE = "#0c192c", "#101f35", "#31445d"
INK, MUTED, CYAN, GOLD = "#f4f8ff", "#b1c3da", "#62e4d0", "#ffbf78"


def read_run(folder, task):
    hr = task == "hr_diagram"
    log = folder / ("operation.json" if hr else "workflow.json")
    record = json.loads(log.read_text(encoding="utf-8"))
    kind = record["arguments"]["command"] if hr else record["config"]["task"]
    result = folder / "result.fits"
    if (kind != task or record["status"] != "ok" or
            fingerprint(result) != record["fingerprint" if hr else "result"]):
        raise ValueError(f"Expected an intact {task} run in {folder}")
    return record, Table.read(result)


def canvas(label, headline, subtitle, rows):
    fig = plt.figure(figsize=(12, 5.8), facecolor=BG)
    fig.text(.045, .855, label, fontsize=14, weight="bold", color=CYAN)
    fig.text(.04, .645, headline, fontsize=58, weight="bold", color=INK)
    fig.text(.045, .55, subtitle, fontsize=16, color=INK)
    for y, (key, value) in zip([.395, .27, .145], rows):
        fig.add_artist(Line2D([.045, .371], [y+.072]*2, transform=fig.transFigure,
                              color=RULE, lw=.8))
        fig.text(.045, y, key, color=MUTED, fontsize=13, va="center")
        fig.text(.371, y, value, color=INK, fontsize=14, weight="bold",
                 va="center", ha="right")
    return fig


def axes(fig, rect):
    ax = fig.add_axes(rect, facecolor=PANEL)
    ax.tick_params(colors=MUTED, labelsize=12, length=0, pad=8)
    for edge in ax.spines.values():
        edge.set_color(RULE)
    ax.set_axisbelow(True)
    ax.grid(color=RULE, alpha=.7, linewidth=.7)
    return ax


def save(fig, path):
    fig.savefig(path, dpi=150, facecolor=BG)
    plt.close(fig)


def sky(table, stats, out):
    fig = canvas("01   /   STELLAR CATALOG", f"{len(table):,}", "observations retained", [
        ("SDSS kept", f"{stats['sdss_selected']:,}"),
        ("LAMOST kept", f"{stats['lamost_retained']:,}"),
        ("LAMOST excluded", f"{stats['lamost_removed']:,}")])
    for x, name, color in [(.465, "SDSS", GOLD), (.748, "LAMOST", CYAN)]:
        ax = axes(fig, [x, .19, .205, .64])
        group = table[table["source_survey"] == name]
        ax.scatter(group["ra"], group["dec"], color=color, linewidths=0,
                   s=11 if name == "SDSS" else 3.4, alpha=.9 if name == "SDSS" else .68)
        ax.set(xlim=(148, 146), ylim=(-2, 1), xticks=[148, 147, 146], yticks=[-2, -1, 0, 1])
        ax.set_title(name, color=color, fontsize=15, weight="bold", pad=12)
        ax.set_xlabel("RA (deg)", color=MUTED, fontsize=13, labelpad=8)
        if name == "SDSS":
            ax.set_ylabel("Dec (deg)", color=MUTED, fontsize=13, labelpad=6)
    save(fig, out / "catalog.png")


def match(one, two, out):
    old, new = (np.asarray(t["n_gaia"]) > 0 for t in (one, two))
    if not np.array_equal(one["source_id"][old], two["source_id"][old]):
        raise ValueError("The nearest source changed for an existing match")
    gained = new & ~old
    fig = canvas("02   /   GAIA DR3 MATCH", f"+{gained.sum():,}", "matches beyond 1″", [
        ("Matched within 1″", f"{old.sum():,}"),
        ("Matched within 2″", f"{new.sum():,}"),
        ("Still unmatched", f"{(~new).sum():,}")])
    ax = axes(fig, [.49, .2, .465, .641])
    # Each observation contributes just its nearest separation. Count 1″ in the first group.
    for rows, start, color in [(old, 0, CYAN), (gained, 1, GOLD)]:
        edges = np.linspace(start, start + 1, 21)
        counts, _ = np.histogram(two["SEP_ARCSEC"][rows], bins=edges)
        positive = counts > 0
        ax.bar((edges[:-1]+.025)[positive], counts[positive]-.6, bottom=.6, width=.042,
               color=color, linewidth=0)
    ax.axvline(1, ls="--", lw=1.2, color=INK)
    ax.set(xlim=(0, 2), xticks=[0, .5, 1, 1.5, 2], yscale="log")
    ax.set_ylim(bottom=.6, top=max(1500, ax.get_ylim()[1]))
    ax.yaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
    ax.minorticks_off()
    ax.set_xlabel("Nearest separation (arcsec)", color=MUTED, fontsize=13, labelpad=8)
    ax.set_ylabel("Rows per 0.05″ bin", color=MUTED, fontsize=13, labelpad=6)
    for x, text, color in [(.25, "Within 1″", CYAN), (.75, "Added at 2″", GOLD)]:
        ax.text(x, 1.055, text, color=color, transform=ax.transAxes, ha="center",
                fontsize=14, weight="bold")
    save(fig, out / "gaia.png")


def diagram(one, sample, out):
    def values(name):
        return np.asarray(np.ma.filled(one[name], np.nan), dtype=float)

    p, err, ruwe = (values(k) for k in ("parallax", "parallax_error", "ruwe"))
    good = (np.isfinite([p, err, ruwe]).all(axis=0) & (err > 0) & (p > 10 * err)
            & (ruwe > 0) & (ruwe < 1.4) & (one["n_gaia"] > 0))
    sources = len(np.unique(one["source_id"][good]))
    fig = canvas("03   /   HR DIAGRAM", f"{len(sample):,}", "distinct Gaia DR3 sources", [
        ("Rows passing cuts", f"{good.sum():,}"),
        ("Distinct source IDs", f"{sources:,}"),
        ("Missing photometry", f"{sources-len(sample):,}")])
    ax = axes(fig, [.485, .185, .47, .682])
    color = np.asarray(sample["BP_RP_HR"])
    palette = LinearSegmentedColormap.from_list(
        "bp_rp", ["#659bff", "#84d6ff", "#e4f6ff", "#ffdc9b", "#ff9d66", "#ff6355"])
    ax.scatter(color, sample["M_G_HR"], s=10, c=color, cmap=palette, alpha=.82, linewidths=0)
    ax.invert_yaxis()
    ax.set_xlabel("BP − RP (mag)", color=MUTED, fontsize=13, labelpad=8)
    ax.set_ylabel("Absolute G (mag)", color=MUTED, fontsize=13, labelpad=6)
    save(fig, out / "hr.png")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("stars", "one", "two", "hr"):
        parser.add_argument(name, type=Path, help=f"Directory of the {name} run")
    parser.add_argument("--out", type=Path, default=Path("outputs/gallery"))
    args = parser.parse_args()
    star, table = read_run(args.stars, "star")
    a, one = read_run(args.one, "gaia")
    b, two = read_run(args.two, "gaia")
    h, sample = read_run(args.hr, "hr_diagram")
    cuts = dict(min_snr=10, strict_snr=True, max_ruwe=1.4, strict_ruwe=True)
    if (star["config"]["bounds"] != [146, 148, -2, 1] or star["config"]["radius"] != 1
            or a["inputs"]["local"] != star["result"] or a["inputs"] != b["inputs"]
            or a["config"]["radius"] != 1 or b["config"]["radius"] != 2
            or h["input"] != a["result"] or any(h["arguments"][k] != v for k, v in cuts.items())):
        parser.error("Use the same field, inputs, radii and strict HR cuts as the README example.")
    args.out.mkdir(exist_ok=True, parents=True)
    sky(table, star["stats"], args.out)
    match(one, two, args.out)
    diagram(one, sample, args.out)
    print(args.out.resolve())


if __name__ == "__main__":
    main()
