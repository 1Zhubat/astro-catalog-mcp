# 组合处理小型和中型星表

在对话中描述目标即可。需要精确指定字段或复核操作时，可给助手一份 JSON 配方。文件路径相对于配方文件所在目录解析，也可使用绝对路径。以下示例使用项目自带的教学数据，原始星表保持不变。

## 示例一　先按坐标去除跨表重复，再纵向合并

将下面的 JSON 放在项目根目录的 `demo-compose.json`。对每条 LAMOST 记录，在 SDSS 中查找 1 角秒内的所有近邻。保留没有近邻的 LAMOST 记录，再追加到 SDSS 之后。

```json
{
  "files": {
    "lamost": "data/lamost_demo.csv",
    "sdss": "data/sdss_demo.csv"
  },
  "steps": [
    {
      "op": "join", "in": "lamost", "right": "sdss", "out": "extra",
      "on": "sky", "left_coords": ["ra", "dec", "deg"],
      "right_coords": ["ra", "dec", "deg"], "radius": 1, "how": "anti"
    },
    {"op": "stack", "in": "sdss", "right": "extra", "out": "merged"}
  ]
}
```

在已激活项目 Python 环境的终端中运行下列命令。安装了 Skill 后，也可以让助手执行同一配方。

```powershell
python astro.py plan compose --recipe demo-compose.json
python astro.py run compose --recipe demo-compose.json --keep
```

`plan` 检查路径、资源和步骤的结构。实际执行时核验字段、类型、单位和数据。教学结果应依次为 S1、S2、S3、L3、L4。L1 和 L2 都匹配到 S1，所以都从 LAMOST 中排除。不同记录匹配到同一副表行是允许的。此规则保留单表内的重复观测。

## 示例二　按编号补列并保留未匹配行

下面的配方也可在项目根目录直接使用。它从同一张教学表派生出赤纬为负的子表，以相同的 `id` 字段为主表补充该子表的赤纬。结果有 4 行，只有 L3 的 `south_dec` 有值，等于 −1°。换成两张真实表时，需先确认标识符来自同一编号体系。

```json
{
  "files": {"stars": "data/lamost_demo.csv"},
  "steps": [
    {"op": "filter", "in": "stars", "out": "south", "column": "dec", "cmp": "lt", "value": 0},
    {"op": "select", "in": "south", "out": "subset", "columns": ["id", "dec"]},
    {"op": "select", "in": "stars", "out": "base", "columns": ["id", "ra"]},
    {
      "op": "join", "in": "base", "right": "subset", "out": "enriched",
      "on": "id", "left_key": "id", "right_key": "id",
      "how": "left", "policy": "unique", "prefix": "south_"
    }
  ]
}
```

## 操作和字段

每一步从 `in` 读取已有表，使用新的 `out` 别名保存该步结果。别名以英文字母开头，仅含英文字母、数字和下划线，最长 48 个字符。最后一步生成 `result.fits`，加 `--keep` 可将其他步骤的表保存在 `intermediate/`。

| 操作 | 额外参数 | 作用 |
| --- | --- | --- |
| `filter` | `column`、`cmp`、`value` | 按一列比较，支持 `eq`、`ne`、`lt`、`le`、`gt`、`ge`。查缺测用 `missing`，查有效值用 `valid`，这两种均不填 `value`。 |
| `select` | `columns` | 保留列表中指定的列和主表来源。若需追溯副表，请同时保留带前缀的来源列。 |
| `rename` | `mapping` | 按映射改名，例如 `{"RAJ2000":"ra","DEJ2000":"dec"}`。改名不转换单位或历元。 |
| `join` | `right`、`on`、`how` 和匹配参数 | 交叉匹配、补列，或选出没有副表近邻的行。 |
| `stack` | `right` | 纵向合并。两表列名、物理单位、数据类型类别必须一致，必要时先选择并重命名列。 |

### 匹配规则

- `on: sky` 使用球面角距。两侧坐标分别写为 `[赤经列名, 赤纬列名, "deg" 或 "rad"]`，`radius` 一律为角秒。赤经范围为 [0°, 360°)，赤纬范围为 [−90°, 90°]。输入坐标应已在兼容的参考系和历元下，工具不做自行修正。缺失或非法坐标需先处理。
- `on: id` 需指定 `left_key` 和 `right_key`。按整数的十进制表示或去除首尾空格的文本精确比较。空值不参与，浮点列不能作为标识，`0001` 与 `1` 视为不同值。
- `how: anti` 仅保留候选数为零的主表行，无需提供 `policy` 或 `prefix`。`inner` 仅保存选中的配对。`left` 还保留没有选定配对的主表行，相应副表字段留空。
- `left` 和 `inner` 必须指定 `policy`。`all` 按每对一行展开。`unique` 仅当一条主表记录恰好有一个候选时补列，不保证反向也唯一。`nearest` 只用于坐标，保留最近者，最近距离并列时不任取一条。
- 主表来源列为 `aw_source` 与从 1 开始的原表行号 `aw_row`。复用已有结果时，输入中的同名列加 `prior_` 前缀。副表列默认加 `r_` 前缀，`r_nmatch` 记录该主表行的全部候选数，`r_sep_arcsec` 记录选中坐标配对的角距。可用 `prefix` 更改前缀。若列名仍冲突，重命名后再连接。

## 输入和规模限制

CSV 使用 UTF-8，首行为列名。星表内容中的文本需可表示为 FITS ASCII。CSV 列名以 `id` 或 `name` 结尾、含前导零的整数字串或含 16 位及以上整数字串时按文本保存。其余列尽可能解析为数值。缺测按空字段、FITS 掩码或非有限浮点值识别，特定巡天使用的数值占位符需另行筛选。

FITS 文件只允许一个表扩展，使用标量列。为保留补列缺测值，左连接的副表逻辑列用 0 和 1 表示。含缺测的多字节无符号整数列转换为有符号整数，超出有符号 64 位范围时使用十进制文本，防止不同 FITS 工具对空值标记的解释不一致。

本工具在内存中处理每个输入和步骤结果，单表不超过 30 万行、96 MiB，CSV 不超过 300 万个单元格，单次匹配不超过 100 万个候选对。超限会停止，不会自动抽样。大型原始巡天数据请使用 `star`、`sage`、`qso` 专用任务或先提取较小天区。
