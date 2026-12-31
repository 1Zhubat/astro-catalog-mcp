# Astro Catalog MCP · 天文星表助手

[English](README.md) · [MCP 配置及工具清单](docs/mcp.md) · [自定义星表配方](docs/composition.md)

使用自然语言或命令行合成天文星表、查询 Gaia DR3、比较不同匹配半径，并在 TOPCAT 中查看结果。支持本机 stdio MCP 客户端及可选的 Codex Skill。

## 从七条模拟观测开始

下载并解压项目，在根目录打开终端。以下为 Windows PowerShell 示例，使用 Python 3.10 或更高版本。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[mcp,test]"
python astro.py plan compose --recipe configs/demo.json
python astro.py run compose --recipe configs/demo.json
```

如果终端不允许激活脚本，可以跳过激活步骤，此后将 python 换成 `.\.venv\Scripts\python.exe`。macOS 和 Linux 可用 `python3 -m venv .venv` 和 `source .venv/bin/activate`。

安装依赖后，演示无需联网、Java、真实星表或模型密钥。4 条模拟 LAMOST 观测中有两条距同一个 SDSS 源约 0.54″，按 1″ 去重规则排除。保留的两条与 3 条模拟 SDSS 观测合并，最终行序是 **S1、S2、S3、L3、L4**。从命令返回的路径查看 FITS、质量图、报告和复跑配置。

## 供 AI 客户端调用

```powershell
python scripts/install_mcp.py
python scripts/verify_mcp.py
```

先生成本机配置并测试，再按[配置说明](docs/mcp.md)选择客户端。不要直接复制其他电脑的解释器路径。以下指令可用于第一次对话。

> 用 astro-catalog 的内置 demo 先检查计划，再合成星表，显示质量图，并说明哪两行被剔除。

如需单独安装 Codex Skill，可运行 `python scripts/install_skill.py`。它会在用户技能目录登记当前解释器和入口。保留源码目录和虚拟环境。

## 处理研究数据

1. 将 `configs/example.json` 复制为 `configs/local.json`。按实际目录修改 data 和 catalogs。相对数据目录按项目根目录解析，建议个人数据放在 local-data 下。
2. 使用 `python astro.py inspect` 检查列名和单位。按固定格式合成 LAMOST 与 SDSS 恒星需要 Java 和 [STILTS](https://www.star.bristol.ac.uk/~mbt/stilts/)。需要图形界面时配置 [TOPCAT](https://www.star.bristol.ac.uk/~mbt/topcat/)。
3. `python astro.py doctor` 会检查所有预设巡天和 Java。只使用部分功能时，未配置的其他输入可能使该命令返回 incomplete，教学演示可以单独运行。
4. 联网示例为 `python astro.py gaia_query --cone 147 -0.5 0.02`。检索圆半径为度，交叉匹配半径为角秒。使用 `--network offline` 时只读取已有的相同请求缓存。[Gaia 和 TOPCAT 操作细节](skills/astro-catalog/references/gaia.md)
5. 观测条数与独立天体数分别统计。默认位置匹配不传播自行。赫罗图采用正视差估算绝对星等，未改正消光和视差零点。

**隐私与引用**　Gaia 查询会把检索天区或 ADQL 发给所选服务。AI 客户端可能把返回的文件路径、表格样本和图片传给模型提供方。公开成果前，请根据相应巡天和数据服务的要求确认数据使用与引用方式。仓库只附模拟数据。

## 许可证

本项目采用 [MIT 许可证](LICENSE)。第三方工具和巡天数据各自遵循其原有的使用条款。
