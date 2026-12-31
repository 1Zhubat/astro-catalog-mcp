# Gaia DR3 和 TOPCAT

以下示例为 Python 入口后的命令参数。使用安装目录 runtime.json 中的解释器和入口。跨工作区时传绝对路径。联网和桌面操作须通过当前环境的授权流程。纯本地任务保持离线。

## 选取输入与执行

先根据对话给定的运行编号、输入巡天、行数、天区和半径定位主表。可用 `inspect 路径` 查 FITS 的行数和字段。不能仅按文件修改时间选择。不要把候选对表当主表。若未指定匹配半径且没有沿用的规则，或需要改变匹配历元、唯一性策略，先确认科学选择。

| 请求 | 示例参数 |
| --- | --- |
| 查一个圆形天区 | `gaia_query --cone 147 -0.5 1.82` |
| 分批下载并按 source_id 去重 | `gaia_download --cone 147 0 0.1 --cone 147.1 0 0.1` |
| 只读 TAP 查询 | `adql_query "SELECT TOP 10 source_id,ra,dec FROM gaia.dr3lite" --service gavo` |
| 星表与 DR3 匹配，按要求打开 | `gaia_crossmatch 主表.fits --radius 1 --open` |
| 指定天区，离线复用缓存 | `gaia_crossmatch 主表.fits --radius 1 --cone 147 -0.5 1.82 --network offline` |
| 换半径复跑，再逐行比较最近邻编号 | `rerun last --task gaia --radius 2`，随后 `compare 原运行编号 新运行编号` |
| 打开本地 FITS 或 VOTable | `topcat_open result.fits --label "Gaia DR3 近邻"` |
| 只发给已打开的 TOPCAT | `samp_send candidates.fits --label "Gaia DR3 全部候选"` |
| 传播 Gaia 参考位置至目标儒略年 | `proper_motion result.fits --epoch 2000` |
| 画观测赫罗图，按用户给出的阈值筛选 | `hr_diagram result.fits --min-snr 5 --max-ruwe 1.4` |

赫罗图的阈值默认包含等号。用户明确要求视差信噪比大于 10、RUWE 小于 1.4 时，使用 `--min-snr 10 --strict-snr --max-ruwe 1.4 --strict-ruwe`。通过 MCP 调用时对应参数为 `min_snr=10, strict_snr=true, max_ruwe=1.4, strict_ruwe=true`。该工具的行数表示可绘图的独立源数，缺测源不会进入绘图表。

## 查询和网络

- 检索圆 `--cone RA Dec R` 三个数均为度。匹配半径 `--radius` 为角秒。匹配主表默认列为 ra 和 dec，可传 `--ra RA --dec DEC`。主表须为 ICRS 度，表头无单位时核实后再加 `--degrees`。
- 默认按主表计算带边界余量的检索圆，只发送天区和固定公开字段的查询，主表不上传，在本地做球面匹配。宽天区先分区，跨 0° 会处理环绕。自动圆半径大于 5° 时需明确范围。用户明确的检索圆必须覆盖主表及整圈匹配半径。表过大时按主表分批，单次匹配最多 100 万候选对。
- `--service auto` 优先使用缓存，在线按 GAVO、Harvard VizieR、ESA 顺序尝试。可指定 `gavo`、`vizier`、`esa` 或 `aip`。原始 ADQL 需按服务选择表名，默认 GAVO 的 `gaia.dr3lite`，ESA、AIP 用 `gaiadr3.gaia_source`。不自动改写 ADQL 或转发到其他服务。只发送用户授权的查询内容。采用同步 HTTPS GET，长查询或大量结果分批执行。
- `--network auto` 使用当前网络设置，检测到代理且查询失败时可在工具进程内直连重试。限制只能走代理时指定 `system`，直连指定 `direct`，禁止联网指定 `offline`。不改系统代理，不关闭证书校验。单一站点 503 无需重装 TOPCAT。
- 原始响应写入输出根目录下的 `.gaia_cache`，按请求和服务区分，读取时检查 SHA-256。中断后重复原下载命令即可复用已完成的天区。遇到 TAP OVERFLOW、错误页或达到行数上限不采用该响应。默认 `--maxrec 150000`，缩小范围或按需提高上限，最多 100 万行。每个响应最大 128 MiB。若某一批未完成，不能交付为完整结果。
- 每次查询的 `operation.json` 记录服务、参数、响应摘要和行数。固定字段包含 source_id、位置、视差、自行及误差、G/BP/RP、RUWE 和径向速度。[GAVO DR3 lite](https://dc.g-vo.org/tableinfo/gaia.dr3lite) 是精简字段版本，需更多字段时使用对应服务的 ADQL。[VizieR I/355](https://cdsarc.cds.unistra.fr/viz-bin/cat/I/355) 的字段在工具内统一命名，数值显示精度可能不同。

## 解释结果和打开桌面表

- `result.fits` 保留原行序和未匹配记录。source_id 是 64 位整数，缺失值为空。gaia_ra、gaia_dec 为 J2016.0 的坐标。按角距取最近邻，等距取较小编号。不要将观测记录数当作独立源数。默认不做自行传播和质量筛选。
- `candidates.fits` 包含全部候选对，local_row 从 1 开始，rank 为行内距离排名。TOPCAT 中 `n_gaia > 1` 为多候选，`n_gaia == 0` 为未匹配，`n_gaia == 1 && n_local == 1` 为双向唯一配对。SEP_ARCSEC 为角距。复跑读取已保存的 Gaia 表，若扩大半径后覆盖不足须重新查询。
- `topcat_open` 优先复用本机 SAMP Hub 中的 TOPCAT。未运行时使用 Java 启动，JAR 路径依次取 `--jar`、环境变量 `TOPCAT_JAR`、项目 `configs/local.json` 中的 `topcat_jar`、项目 `tools/topcat-full.jar`。多个实例须用 `--client` 指定。仅发送给本机 TOPCAT。匹配成功但显示失败时用返回的 result 路径单独重试打开，避免重复计算和重复加载。
- `proper_motion` 读取 Gaia 查询表或匹配表，按 pmra（已含 cos Dec）、pmdec，单位 mas/yr，做二维传播。目标年需明确，默认从表头读取参考历元，没有时传 `--from-epoch`。新增 ra_epoch、dec_epoch、pm_applied，缺失自行时留空。该步骤不会自动改写既有匹配，不能补回最初搜索圈外的高自行源。
- `hr_diagram` 从有效 G/BP/RP 和正视差（mas）计算 BP−RP 和 M_G = G + 5 log10(视差) − 10。按 Gaia 编号去重，输出 hr.png 和绘图样本。两项阈值均可选，不擅自设定。标明未改正消光、视差零点及反视差偏差。
