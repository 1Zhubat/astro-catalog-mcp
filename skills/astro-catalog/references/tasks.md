# 本地命令与数据约定

以下写的是入口后的参数。保留调用者的工作目录，所有新结果默认写在该目录的 `outputs` 下。指定其他目标时把 `--output-root 路径` 放在子命令前。可在 `run` 前将其替换为 `plan` 检查配置，后者不会生成星表。

## 入口选择

- `inspect` 盘点六个主输入。传入 lamost、sdss、gri、uv、dr16q、milliquas 或文件路径可查看列。避免计入疑似副本。
- `run star --sample` 复现原规则。默认两表均先裁切到 RA 146–148°、Dec −2–1°。1 角秒内有任何 SDSS 邻近源就排除该 LAMOST 记录。保留所有入选 SDSS。恒星任务遵循该规则时使用目录坐标，不做单表内部去重。若用户另有规则，使用自定义组合或说明现有工具限制。
- `run sage --sample` 和 `run qso --sample` 仅用于真实小样本演示及验收。均使用球面 1 角秒与双向唯一规则，主表无匹配时补列留空，副表搜索含边界外近邻。SAGE 样本按度解释两表坐标，要向用户明确这一假设。
- 正式任务将 `--sample` 换成 `--bounds RA起 RA止 DEC下限 DEC上限`（度）或明确要求的 `--full`。需要保留各步候选或筛除记录时加 `--keep`。千万行任务应先检查内存和临时盘，不能把样本运行报告成全量。
- 正式 SAGE 任务要求说明 `--method sky` 或 `--method id`、`--radius 角秒`、`--policy unique` 或 `--policy nearest`。确认两表坐标为度后才传 `--degrees`。只有跨表编号含义已确认才选择 id，这个模式仍要用位置核验。不要把名称相同视为共同编号的证明。保留 gri 主行，补 u、v 星等、误差和质量标志。
- 正式 QSO 任务指定 `--radius 角秒` 和 `--policy unique` 或 `--policy nearest`。以 DR16Q 为主，保留两侧红移和来源。不得把可能同源的红移当作独立验证。unique 指双方都唯一，nearest 可多对一。
- `run compose --recipe 文件.json` 用于可装入内存的标量 FITS/CSV。读项目的 `docs/composition.md`。用 `configs/demo.json` 测试时，明确这是演示表。
- `rerun 运行编号或workflow.json --radius 2` 保留其他选项。用 `last` 必须带 `--task star` 等任务名。核对预期基准，不能指望 last 跨项目搜索。若有多个合理基准先问用户。使用 `compare 原记录 新记录` 返回差异 CSV 与摘要。

## 数据和结果

返回时取实际运行的 JSON 和 report.md 中的数字。星表的 ID 不通过浮点数中转。星等未检出、缺少红移和有效零值分开处理。共同编号冲突、疑似副本和多个邻近源都可能影响结论。对于自定义组合，`compare` 的变化按来源和行号统计，不代表任意列值的差异。
