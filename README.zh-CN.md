# Astro Catalog MCP · 天文星表助手

[English](README.md) · [离线演示](#离线演示) · [接入 AI 客户端](#接入-ai-客户端) · [复现案例](#复现案例) · [全部 17 个工具](docs/mcp.md#tools)

用自然语言或 Python 命令行合成星表、匹配 Gaia DR3、绘制赫罗图，并把结果送到 TOPCAT。支持能通过 stdio 启动本地 MCP 服务的 AI 客户端，也可以单独安装 Codex Skill。

## 从两份巡天星表到一张赫罗图

下面跟踪同一天区的 **4,831 条观测**，看它们如何经过位置匹配、质量筛选和去重，最终成为赫罗图上的 **1,919 个独立源**。三张图均由真实观测结果绘制。手边没有巡天数据时，可以先用 [7 条模拟观测离线试跑](#离线演示)。

### 1. 合成 SDSS 与 LAMOST 恒星表

![同一天区的两幅分布图，左图为保留的 265 条 SDSS 观测，右图为保留的 4,566 条 LAMOST 观测](docs/images/catalog.png)

这块天区的赤经为 146° 至 148°，赤纬为 −2° 至 +1°。两幅图的赤经都向左增大，同一天体的多次观测可能在图上重叠。

本例优先保留全部 **265 条 SDSS 观测**。4,619 条 LAMOST 观测中，有 53 条在 1″ 内找到了 SDSS 近邻，排除后剩下 **4,566 条**。两个巡天各自内部的重复观测仍保留，因此合成表 `result.fits` 的行数不能直接当成独立恒星数。加上 `--keep` 后，可从 `intermediates/removed.csv` 查到每条排除记录及其最近角距。

> **可以这样问 AI**
>
> 用恒星合成的预设小天区，按 1 角秒、SDSS 优先的规则先检查计划。输入齐全就执行，保留中间文件，展示天区分布图，并说明两个巡天各保留了多少条观测。

### 2. 对比 Gaia DR3 的 1″ 与 2″ 匹配

![最近邻角距的对数频数直方图，青色为 1 角秒内的 4,658 条匹配，橙色为放宽至 2 角秒后新增的 61 条](docs/images/gaia.png)

两次匹配使用同一份包含 **45,734 个 Gaia DR3 源**的天区表。图中每条匹配观测只贡献一个最近邻角距。纵轴采用对数刻度，便于看清 1″ 以外较少的新增匹配。

| 指标 | 1″ | 2″ |
| --- | ---: | ---: |
| 匹配观测 | 4,658（96.42%） | 4,719（97.68%） |
| 无候选观测 | 173 | 112 |
| 有多个候选的观测 | 43 | 98 |
| 全部候选对 | 4,701 | 4,818 |
| 最近邻中不同的 Gaia 编号 | 3,259 | 3,292 |

**扩大半径多找到了多少个源？** 原来 4,658 条匹配的最近邻编号全部保持不变。新匹配的 61 条观测只带来 33 个此前没有出现过的最近邻编号。另外，原本只有一个候选的 55 条观测现在有多个候选。评估是否采用更大半径时，还应检查偶然近邻。

`result.fits` 保留主表原来的 4,831 行及行序。在 TOPCAT 中用 `n_gaia > 1` 查看多候选观测，用 `n_gaia == 0` 找出未匹配观测。需要逐对检查时打开 `candidates.fits`。本例直接用输入坐标匹配 Gaia J2016.0 位置，没有做自行传播。

> **可以这样问 AI**
>
> 用刚合成的星表，通过 GAVO 查询以赤经 147°、赤纬 −0.5° 为中心、半径 1.82° 的 Gaia DR3 天区。先做 1 角秒匹配，再复用同一份 Gaia 表做 2 角秒匹配。比较两次结果，并在 TOPCAT 打开 2 角秒主表。

### 3. 绘制 Gaia 赫罗图

![1,919 个独立 Gaia 源的颜色星等图，密集点带从左上延伸至右下，上方还可看到较亮的分支](docs/images/hr.png)

回到 **1″ 最近邻匹配主表**，要求 **RUWE < 1.4**、视差误差为正且 **视差 / 视差误差 > 10**。2,895 条观测通过筛选，按 Gaia `source_id` 去重后剩 1,922 个源。其中 3 个源的 G、BP、RP 测光不全，最终绘制 **1,919 个点**。

每个点对应一个 Gaia 编号。横轴是 BP − RP 色指数，越往右越红，点的颜色也表示这个量。纵轴为绝对 G 星等，越亮越靠上。计算采用 `M_G = G + 5 log10(以毫角秒计的视差) − 10`，未改正消光和视差零点。

> **可以这样问 AI**
>
> 回到 1 角秒匹配结果，严格筛选 RUWE 小于 1.4、视差信噪比大于 10 的恒星。每个 Gaia 编号只画一个点，展示赫罗图并给出绘图样本表。

## 离线演示

下载并解压[当前源码](https://github.com/1Zhubat/astro-catalog-mcp/archive/refs/heads/main.zip)，在项目根目录打开终端。以下为 Windows PowerShell 示例，需要 Python 3.10 或更高版本。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[mcp,test]"
python astro.py plan compose --recipe configs/demo.json
python astro.py run compose --recipe configs/demo.json
```

如果终端不允许激活脚本，可以跳过激活步骤，此后将 `python` 换成 `.\.venv\Scripts\python.exe`。macOS 和 Linux 可用 `python3 -m venv .venv` 和 `source .venv/bin/activate`。

安装依赖后，演示无需联网、Java、真实星表或模型密钥。[示例配方](configs/demo.json)中，4 条模拟 LAMOST 观测里有两条距同一个 SDSS 源约 0.54″，按 1″ 规则排除。剩余两条与 3 条模拟 SDSS 观测合并，最终行序为 **S1、S2、S3、L3、L4**。在命令返回的目录里查看 FITS、质量图、报告和复跑配置。

## 接入 AI 客户端

```powershell
python scripts/install_mcp.py
python scripts/verify_mcp.py
```

先生成本机配置并测试，再按[接入说明](docs/mcp.md)选择客户端。不要直接复制其他电脑的解释器路径。安装脚本只有在明确选择客户端后才会修改其配置。验证脚本通过本机回环测试 SAMP，不会打开 TOPCAT。

> 用 astro-catalog 的内置 demo 先检查计划，再合成星表，显示质量图，并说明哪两行被排除。

如需单独安装 Codex Skill，可运行 `python scripts/install_skill.py`。它会在用户技能目录登记当前解释器和入口。请保留源码目录和虚拟环境。

## 复现案例

请使用包含[示例绘图脚本](examples/plot_workflow.py)的 [main 分支源码](https://github.com/1Zhubat/astro-catalog-mcp/tree/main)。仓库未附原始巡天星表或 Gaia 缓存。输入数据版本或覆盖范围不同，结果数量也会不同。

1. 将 [configs/example.json](configs/example.json) 复制为 `configs/local.json`，设置 `data`、`catalogs.sdss` 和 `catalogs.lamost`。相对数据根目录按项目目录解析。
2. 准备**只包含恒星的 SDSS CSV**，需要 `specObjID, ra, dec, class, subclass` 列。LAMOST FITS 需要 `obsid, ra, dec, class, subclass` 列，程序会选取 `class == "STAR"` 的行。两表的 ICRS 赤经和赤纬均使用度。
3. 安装 Java 和 [STILTS](https://www.star.bristol.ac.uk/~mbt/stilts/)，设置配置项 `jar` 或环境变量 `STILTS_JAR`。在项目根目录的同一个 PowerShell 会话中按顺序执行。前三行检查列名、单位和运行计划，计划返回 `ready` 后再继续。

```powershell
python astro.py inspect sdss
python astro.py inspect lamost
python astro.py plan star --sample --radius 1 --keep
$stars = python astro.py run star --sample --radius 1 --keep | ConvertFrom-Json
$one = python astro.py gaia_crossmatch $stars.result --radius 1 --cone 147 -0.5 1.82 --service gavo | ConvertFrom-Json
$two = python astro.py rerun $one.run_id --radius 2 | ConvertFrom-Json
python astro.py compare $one.run_id $two.run_id
$hr = python astro.py hr_diagram $one.result --max-ruwe 1.4 --strict-ruwe --min-snr 10 --strict-snr | ConvertFrom-Json
python examples/plot_workflow.py $stars.directory $one.directory $two.directory $hr.directory
```

- `--sample` 从你的真实文件选取第一张图中的天区。两次 1″ 分别用于排除跨巡天重叠观测和寻找 Gaia 近邻。
- `--cone` 使用**度**，`--radius` 使用**角秒**。没有缓存时，程序会向 GAVO 发送天区查询，在本机匹配。第二次复跑沿用已保存的 Gaia 表。两个 `--strict-*` 选项排除了恰好等于阈值的记录。
- `$hr.figure` 和 `$hr.result` 分别指向默认的 `hr.png` 与绘图样本表。最后一行将本页三张展示图输出到 `outputs/gallery/`。如需查看 2″ 主表，先配置 `topcat_jar` 或启动 [TOPCAT](https://www.star.bristol.ac.uk/~mbt/topcat/)，再执行 `python astro.py topcat_open $two.result`。

若只想匹配自己的小天区 ICRS 星表，可将 `$stars.result` 换成文件路径，并省略示例的 `--cone` 参数，让程序自动估算检索范围。展示图脚本专用于上述预设天区和筛选条件。其他小型 FITS 或 CSV 的合成方式见[自定义星表配方](docs/composition.md)。[Gaia 和 TOPCAT 操作细节](skills/astro-catalog/references/gaia.md)涵盖离线缓存、历元和多候选检查。

## 数据与隐私

仓库只附模拟星表。联网查询会把检索天区或 ADQL 发给所选服务。AI 客户端可能把返回的文件路径、表格样本和图片传给模型提供方。请将个人配置、科研数据和输出留在本机。

示例使用 SDSS、LAMOST 观测数据和欧洲空间局 Gaia 任务的数据。Gaia 数据由 DPAC 处理，通过 [GAVO Gaia DR3 lite](https://dc.g-vo.org/tableinfo/gaia.dr3lite) 获取。发表科研成果前，请核对各巡天的数据使用和引用要求，包括 [Gaia DR3 致谢说明](https://gea.esac.esa.int/archive/documentation/GDR3/Miscellaneous/sec_credit_and_citation_instructions/)。

## 许可证

本项目采用 [MIT 许可证](LICENSE)。第三方工具和巡天数据各自遵循其原有的使用条款。
