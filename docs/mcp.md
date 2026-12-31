# Local MCP setup · 本机 MCP 接入

Start in the project checkout with the environment from the [quick start](../README.md) active. The server runs on demand over standard input and output. No public server URL or inbound network port is required. The client must be able to run local processes.

## Generate local launch settings

```powershell
python scripts/install_mcp.py
python scripts/verify_mcp.py
```

Pick the definition that matches the client. Review file paths before use. The generated files are specific to your computer.

| Client | Definition | Where the server entry lives |
| --- | --- | --- |
| VS Code | dist/mcp/vscode.json | servers → astro-catalog |
| Claude-compatible local clients | dist/mcp/astro-catalog.json | mcpServers → astro-catalog |
| Codex | dist/mcp/codex.toml | mcp_servers.astro-catalog |
| Other local stdio clients | Copy the command and separate arguments from the generated JSON | Use stdio transport |

To register one of the supported clients in its user configuration, run one command below. Each is optional. Settings are backed up before changes. The installer refuses to overwrite a conflicting entry. For JSON with comments or custom client locations, merge the single entry in the client UI. Keep all existing entries.

```powershell
python scripts/install_mcp.py --client vscode
python scripts/install_mcp.py --client claude
python scripts/install_mcp.py --client codex
```

Add `--check` to verify settings without editing them. To test the launch definition after registration, use `python scripts/verify_mcp.py --client vscode` or the appropriate client name. Review any trust prompts in the client and start a new chat if needed. To uninstall, remove just the astro-catalog entry from the relevant client settings.

For separate MCP and science environments, run both scripts using the interpreter with the MCP SDK and pass `--python` followed by the absolute path to the interpreter with the astronomy dependencies. Both environments need access to the same checkout.

## Tools

| Tool | Use |
| --- | --- |
| doctor | Check configured survey files, dependencies, storage and read roots |
| inspect_catalog | Inspect headers, coordinate candidates and duplicates |
| list_runs | Find successful local runs by task |
| preview_table | Preview selected fields in small tables |
| show_plot | Return a PNG from an existing run |
| plan_catalog | Validate inputs before processing |
| run_catalog | Execute star, sage, qso or compose |
| rerun | Reproduce a workflow, optionally changing the match radius |
| compare | Summarize changes between comparable runs |
| gaia_query | Download a Gaia DR3 cone |
| gaia_download | Fetch multiple cones, resume and deduplicate |
| adql_query | Issue one read-only TAP SELECT |
| gaia_crossmatch | Retain nearest neighbors and a separate table of all candidate pairs |
| proper_motion | Propagate two-dimensional coordinates to a Julian year |
| hr_diagram | Generate a color–magnitude diagram and its plotting sample |
| topcat_open | Start or reuse a local TOPCAT session |
| samp_send | Send to a running local TOPCAT instance |

Use `{"task":"compose","demo":true}` with plan_catalog followed by run_catalog for the offline demo. Call show_plot with `ref` set to the returned run_id. Additional MCP resources are `astro://guide/tasks`, `astro://guide/gaia` and `astro://guide/compose`.

## 数据、权限与结果

- 项目中的 data、outputs 和配置指定的星表目录可读。需要额外目录时，在可信客户端的启动参数中添加 `--read-root` 和该目录的绝对路径。请勿授权整个用户目录。工具中的相对表路径按项目根目录解析。CLI 的配方文件路径则相对于配方所在目录。
- MCP 默认将结果保存在项目 outputs。每次调用会新建结果目录。客户端可能把工具输出发给模型，请勿用含敏感数据的表格测试未经审核的配置。
- 仅在需要时调用在线查询或桌面功能。上面的验证脚本默认用临时回环地址模拟 SAMP，不发送到实际 TOPCAT。添加 `--online` 会向 GAVO 发起一次小查询。桌面加载成功以 `samp.ok` 为准。
- `radius` 单位为角秒，`cone` 的三个数均为度。HR 的质量阈值默认包含等号。需要严格不等号时传入 `strict_snr=true` 或 `strict_ruwe=true`。

[VS Code 文档](https://code.visualstudio.com/docs/agent-customization/mcp-servers) · [Claude Code 文档](https://code.claude.com/docs/en/mcp) · [DeepSeek Harness 文档](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/mcp/mcp-manager/README.md)
