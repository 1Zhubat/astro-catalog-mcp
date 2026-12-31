"""Render two diagnostic panels from a bounded, deterministic sample."""
import os
from pathlib import Path

import numpy as np
from astropy.io import fits

TITLES = {"star": "恒星合成", "sage": "SAGE 多波段测光", "qso": "类星体红移对照", "compose": "自定义星表处理", "gaia": "Gaia DR3 交叉匹配"}
LABELS = {"sdss_selected": "入选 SDSS", "lamost_selected": "入选 LAMOST",
          "lamost_removed": "排除的 LAMOST", "lamost_retained": "保留的 LAMOST",
          "rows": "结果行数", "left_rows": "主表行数", "right_rows": "参与搜索的副表行数",
          "candidate_pairs": "候选对数", "matched": "采用匹配的主表行", "unmatched": "未采用匹配的主表行",
          "ambiguous": "多候选或歧义", "valid_z": "可比较红移",
          "no_candidate": "无候选的主表行", "multiple_left": "有多个候选的主表行",
          "single": "仅有一个候选的主表行", "unique_sources": "最近邻中的不同 Gaia 编号",
          "all_sources": "全部候选中的不同 Gaia 编号", "mutual_unique": "双方均只有一个候选的主表行",
          "matched_same_id": "已匹配且编号相同", "suspected_shared": "疑似同源的红移",
          "estimated_z": "估计红移", "unknown_z_kind": "红移类型不明"}
AUDIT = {"left_blank": "主表空编号", "right_blank": "副表空编号",
         "left_duplicate_rows": "主表编号重复的记录", "right_duplicate_rows": "副表编号重复的记录",
         "shared_ids": "两表共有编号", "shared_unique": "两侧都唯一的共有编号",
         "beyond_radius": "唯一共有编号中位置差超过半径的数量"}
NOTES = {
    "gaia": "按主表原顺序保留每条记录，选角距离最近的 Gaia DR3 源，等距时按编号升序。多个观测可对应同一 Gaia 编号。按输入坐标与 Gaia ICRS J2016.0 匹配，未做自行传播或测光质量筛选。高自行星可能漏配，近邻可能是偶合。",
    "star": "两表先按相同范围裁切。保留全部入选 SDSS，仅追加半径内没有入选 SDSS 近邻的 LAMOST 观测。巡天内重复观测仍保留。结果行数不能直接当作独立恒星数。未做自行传播。",
    "sage": "以 gri 为主表，保留未匹配行。检出状态和测光质量请结合各波段误差与 FLAG 判断。同名编号不能单独证明跨版本对应。未做自行传播。",
    "qso": "主表为 DR16Q。Δz = Z_DR16Q − Z_MQ，仅统计双方红移均有效的已匹配记录。Milliquas 可能引用同一 SDSS 测量，不能据此宣称独立验证。",
    "compose": "按配置顺序处理输入，输出保留来源与原行号。多候选展开时一行输入可能产生多行结果。"
}


def panels(record, out):
    os.environ.setdefault("MPLCONFIGDIR", str(out / ".mpl"))
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib import font_manager
    from matplotlib.ticker import MaxNLocator
    font = next((f for f in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC")
                 if any(t.name == f for t in font_manager.fontManager.ttflist)), None)
    if font:
        plt.rcParams["font.family"] = font
    def t(zh, en):
        return zh if font else en
    plt.rcParams.update({"axes.unicode_minus": False, "axes.spines.top": False,
                         "axes.spines.right": False, "axes.edgecolor": "#a1b1bf",
                         "axes.labelcolor": "#314455", "text.color": "#182f47",
                         "xtick.color": "#516779", "ytick.color": "#516779",
                         "axes.titlepad": 14, "font.size": 10})
    cfg, stats = record["config"], record["stats"]
    task, n = cfg["task"], int(stats["rows"])
    idx = np.linspace(0, max(0, n-1), min(n, 40000), dtype=np.int64)
    with fits.open(out / "result.fits", memmap=True) as h:
        tab = h[1].data[idx]
    names = {s.upper(): s for s in tab.names}
    fig, (a, b) = plt.subplots(1, 2, figsize=(11.2, 4.65))
    fig.subplots_adjust(left=.085, right=.97, bottom=.18, top=.73, wspace=.32)
    title = t(TITLES[task], task.upper())
    fig.text(.036, .91, title, fontsize=17, weight="bold")
    fig.text(.036, .835, f"{n:,} " + t("行", "rows") + f"    /    " +
             t(f"绘图取样 {len(idx):,} 行", f"Plot sample {len(idx):,}") + "    /    " +
             ("PILOT" if cfg["test"] else "RUN"), fontsize=10, color="#557080")
    blue, teal = "#24599a", "#00857a"
    if task == "compose":
        steps = stats["steps"]
        ix = np.arange(len(steps))
        a.bar(ix, [x["rows"] for x in steps], color=blue)
        a.set_xticks(ix, [str(i+1) for i in ix])
        a.set(xlabel=t("操作序号", "Step"), ylabel=t("输出行数", "Rows"))
        src = list(stats["inputs"])
        b.barh(range(len(src)), list(stats["inputs"].values()), color=teal)
        b.set_yticks(range(len(src)), src)
        b.set_xlabel(t("输入行数", "Input rows"))
    else:
        if task == "star":
            groups = [("SDSS", tab["source_survey"] == "SDSS", blue),
                      ("LAMOST", tab["source_survey"] == "LAMOST", teal)]
        else:
            m = np.asarray(tab["MATCHED"], dtype=bool)
            groups = [(t("未匹配", "Unmatched"), ~m, "#b5c0cb"), (t("已匹配", "Matched"), m, teal)]
        for name, sel, color in groups:
            x = np.array(tab[names["RA"]][sel], dtype=float)
            if cfg["bounds"] and cfg["bounds"][0] > cfg["bounds"][1]:
                x[x > 180] -= 360
            a.scatter(x, tab[names["DEC"]][sel], color=color, s=6, alpha=.65, label=name, linewidths=0)
        a.set(xlabel="RA (°)", ylabel="Dec (°)")
        a.invert_xaxis()
        a.xaxis.set_major_locator(MaxNLocator(nbins=5))
        b.yaxis.set_major_locator(MaxNLocator(integer=True, nbins=6))
        a.legend(frameon=True, fontsize=8, loc="best", markerscale=2)
        if task == "star":
            h = stats["separation_hist"]
            b.stairs(h["counts"], h["edges"], fill=True, color=blue)
            b.set_xlabel(t("排除记录的最近角距（角秒）", "Nearest separation, removed rows (arcsec)"))
        elif task in ("sage", "gaia"):
            x = tab["SEP_ARCSEC"][m]
            b.hist(x[np.isfinite(x)], bins=25, color=blue)
            b.set_xlabel(t("匹配角距（角秒）", "Separation (arcsec)"))
        else:
            valid = tab["Z_VALID"].astype(bool) & np.isfinite(tab["DZ"])
            z, delta = tab["Z_DR16Q"][valid], tab["DZ"][valid]
            b.axhline(0, color="#a9b5c0", linewidth=1, zorder=0)
            b.scatter(z, delta, color=blue, s=8, alpha=.62, linewidths=0)
            b.set_xlabel("z  (DR16Q)")
            b.set_ylabel("Δz  (DR16Q − Milliquas)")
            if len(delta) and np.max(abs(delta)) > .01:
                b.set_yscale("symlog", linthresh=.001, linscale=1.8)
                b.set_title(t("纵轴为对称对数刻度", "Symmetric log scale"),
                            loc="right", pad=5, fontsize=8, color="#435e77")
        if task != "qso":
            b.set_ylabel(t("记录数", "Rows"))
    for ax in (a, b):
        ax.grid(alpha=.16)
        ax.set_axisbelow(True)
    (out / "figures").mkdir(exist_ok=True)
    fig.savefig(out / "figures" / "quality.png", dpi=160)
    plt.close(fig)


def report(record, out: Path):
    cfg, stats = record["config"], record["stats"]
    panels(record, out)
    task = cfg["task"]
    scope = "主表全部记录" if task == "gaia" else "自定义操作" if task == "compose" else (
        "全量" if cfg["bounds"] is None else ("验收样本" if cfg["test"] else "指定天区"))
    lines = [f"# {TITLES[task]} · {scope}", "", f"运行编号 \u0060{out.name}\u0060", "",
             f"**输出 {stats['rows']:,} 行。** " + NOTES[task], ""]
    if task != "compose":
        if cfg["bounds"]:
            lo, hi, bottom, top = cfg["bounds"]
            lines.extend([f"主表范围为 RA {lo}° 至 {hi}°，Dec {bottom}° 至 {top}°。", ""])
        lines += [f"匹配方法 {cfg['method']}，半径 {cfg['radius']:g} 角秒，规则 {cfg['policy']}。", ""]
        if cfg["policy"] == "unique":
            lines += ["只有双方都唯一的候选才补入主表，歧义项保留标记。", ""]
        if cfg["test"]:
            lines += ["本次仅验证小天区。试验参数不自动沿用为其他科学任务的规则。", ""]
        if task == "sage" and not cfg["degrees_confirmed"]:
            lines += ["本次测试假设两表 RA/DEC 单位为度。正式处理前需确认单位。", ""]
    lines += ["## 数量核对", "", "| 项目 | 记录数 |", "| --- | ---: |"]
    for k, label in LABELS.items():
        if k in stats:
            lines.append(f"| {label} | {stats[k]:,} |")
    if task == "compose":
        for i, step in enumerate(stats["steps"], 1):
            lines.append(f"| {i}. {step['op']} | {step['rows']:,} |")
    if task in ("sage", "qso", "gaia") and stats.get("left_rows"):
        lines += ["", f"已采用的匹配占主表 {stats['matched']/stats['left_rows']:.2%}。"]
        lines += ["", "副表包含边界外的近邻搜索带。歧义和多候选统计可能重叠，不能相加作为总数。"]
    if task == "gaia":
        ra, dec, radius = cfg["cone"]
        lines += ["", f"数据服务 {cfg['provider']}，检索圆中心 RA {ra:g}°，Dec {dec:g}°，半径 {radius:g}°。"]
        if stats["matched"]:
            lines += ["", f"最近邻角距中位数 {stats['median_arcsec']:.4f} 角秒，95 分位 {stats['p95_arcsec']:.4f} 角秒。"]
        lines += ["", "在 TOPCAT 中使用 `n_gaia > 1` 检查多候选，`n_gaia == 0` 检查无匹配，"
                  "`n_gaia == 1 && n_local == 1` 选择双向唯一配对。n_local 统计该 Gaia 源半径内全部主表记录。",
                  "", "[全部候选对](candidates.fits) 按 local_row（从 1 开始）和 rank 排序。"
                  "source_id 为 Gaia DR3 原始 64 位整数，缺失值留空。"]
    if task == "qso":
        lines += ["", f"未进入红移比较的已匹配记录有 {stats['matched'] - stats['valid_z']:,} 条。"]
        if stats["valid_z"]:
            lines += ["", f"有效配对的平均 Δz 为 {stats['mean_dz']:.6g}，平均 |Δz| 为 {stats['mean_abs_dz']:.6g}。"]
    if task == "sage":
        lines += ["", "各波段缺测或误差不可用的行数（含未补入测光的主表行）", "",
                  " · ".join(f"{k}　{v:,}" for k, v in stats["missing_bands"].items())]
    if stats.get("id_audit"):
        lines += ["", "### 编号交叉检查", ""]
        for k, v in stats["id_audit"].items():
            lines.append(f"- {AUDIT.get(k, k)}　{v:,}")
    lines += ["", "![质量检查](figures/quality.png)", "", "## 输入与复现", ""]
    for key, path in cfg["files"].items():
        lines.append(f"- {key}　\u0060{path}\u0060")
    lines += ["", "[最终星表](result.fits) · [处理配置和完整统计](workflow.json) · [运行日志](run.log)", ""]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
