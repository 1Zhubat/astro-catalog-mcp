"""The public, closed set of operations available to local MCP clients."""
STRING = {"type": "string", "minLength": 1, "maxLength": 1024}
NUMBER = {"type": "number"}
POSITIVE = dict(NUMBER, exclusiveMinimum=0)
BOOL = {"type": "boolean"}


def choice(*values):
    return {"type": "string", "enum": list(values)}


def vector(n, description):
    return dict(type="array", minItems=n, maxItems=n, items=NUMBER, description=description)


def tool(description, properties=None, required=(), *, read=False, external=False):
    return dict(description=description,
                inputSchema=dict(type="object", properties=properties or {}, required=list(required),
                                 additionalProperties=False),
                annotations=dict(readOnlyHint=read, destructiveHint=False, openWorldHint=external))


FILE = dict(STRING, description="本机表路径。可用 inspect_catalog 或 list_runs 返回的绝对路径，相对路径基于项目根目录。")
REF = dict(STRING, description="list_runs 的 run_id 或 outputs 下的运行目录。")
CONE = vector(3, "ICRS [RA, Dec, 半径]，三者均为度。")
RADIUS = dict(POSITIVE, maximum=648000, description="球面匹配半径，角秒。")
CHUNK = dict(type="integer", minimum=1, maximum=2000000)
TASKS = ["star", "sage", "qso", "compose"]
PLAN = dict(task=choice(*TASKS),
            sample=dict(BOOL, description="使用已有验收天区和规则。"),
            bounds=vector(4, "[RA 起, RA 止, Dec 下限, Dec 上限]，单位为度。"),
            full=dict(BOOL, description="仅用户明确要求全量才为 true。"),
            method=choice("id", "sky"), policy=choice("unique", "nearest", "sdss"),
            radius=RADIUS, degrees=dict(BOOL, description="已核实两表坐标为度。"),
            chunk=CHUNK, keep=BOOL,
            recipe=dict(type="object", description="compose 的结构化配方，files 为别名到表路径的映射。",
                        properties=dict(files=dict(type="object", additionalProperties=STRING, minProperties=1),
                                        steps=dict(type="array", items={"type": "object"}, minItems=1)),
                        required=["files", "steps"], additionalProperties=False),
            demo=dict(BOOL, description="仅 compose。使用内置教学星表和配方。"))
ONLINE = dict(service=choice("auto", "gavo", "vizier", "esa", "aip"),
              network=dict(choice("auto", "system", "direct", "offline"),
                           description="默认 auto 可在代理失败时直连。offline 只查缓存。"),
              maxrec=dict(type="integer", minimum=1, maximum=1000000))
TOPCAT = dict(label=STRING, client=dict(STRING, description="存在多个本机 TOPCAT 实例时选择 SAMP ID。"))
TOOLS = {
    "doctor": tool("检查星表路径、依赖、Java、STILTS、内存和输出盘空间。", read=True),
    "inspect_catalog": tool("只读检查星表文件、表头、单位和重复文件。省略 name 列出本机巡天。",
                            dict(name=dict(STRING, description="lamost、sdss、gri、uv、dr16q、milliquas 或本地 FITS/CSV 路径。"),
                                 details=BOOL), read=True),
    "list_runs": tool("查找本机最近的成功运行、统计及产物路径。先匹配用户指定的任务、样本和行数。",
                      dict(task=STRING, limit=dict(type="integer", minimum=1, maximum=50, default=10)), read=True),
    "preview_table": tool("读取结果表的小样本，可指定列。长整数编号按字符串返回，默认最多 5 行。",
                          dict(file=FILE, columns=dict(type="array", items=STRING, minItems=1, maxItems=32,
                                                       uniqueItems=True),
                               limit=dict(type="integer", minimum=1, maximum=30)), ["file"], read=True),
    "show_plot": tool("读取指定成功运行生成的赫罗图或质量图。只在用户需要看图时调用。", dict(ref=REF), ["ref"], read=True),
    "plan_catalog": tool("只检查本地任务参数与资源。star 合成恒星，sage 补测光，qso 核对红移，compose 处理自定义小表。"
                         "前三者从 sample、bounds、full 中选择一个。", PLAN, ["task"], read=True),
    "run_catalog": tool("按 plan_catalog 已核实的参数执行本地任务，保存新结果、报告、图表与配置。"
                        "compose 可传 recipe 或 demo=true。", PLAN, ["task"]),
    "rerun": tool("复跑指定工作流，可改匹配半径。ref=last 时必须指定 task。Gaia 使用本机历史副表。",
                  dict(ref=REF, task=choice(*TASKS, "gaia"), radius=RADIUS, keep=BOOL, chunk=CHUNK), ["ref"]),
    "compare": tool("比较两次同类型工作流的输入与匹配变化，输出差异 CSV。", dict(base=REF, other=REF), ["base", "other"]),
    "gaia_query": tool("按天区下载 Gaia DR3，保存 FITS 与来源记录并缓存。", dict(ONLINE, cone=CONE), ["cone"], external=True),
    "gaia_download": tool("分批查询 Gaia DR3。重复调用复用已完成的天区，按 source_id 去重。",
                          dict(ONLINE, cones=dict(type="array", items=CONE, minItems=1, maxItems=100)),
                          ["cones"], external=True),
    "adql_query": tool("在固定 TAP 服务执行单条只读 SELECT，返回 VOTable。默认 gavo 使用 gaia.dr3lite。",
                       dict(ONLINE, service=choice("gavo", "aip", "esa"),
                            query=dict(STRING, maxLength=8192)), ["query"], external=True),
    "gaia_crossmatch": tool("本地表与 Gaia DR3 球面匹配。保留主表所有记录和全部候选对，最近邻可多对一。"
                            "默认自动计算天区，仅向服务请求检索圆内的公开数据。open 仅按用户要求开启。",
                            dict(ONLINE, **TOPCAT, file=FILE, radius=RADIUS, cone=CONE, ra=STRING, dec=STRING,
                                 degrees=BOOL, open=BOOL), ["file", "radius"], external=True),
    "proper_motion": tool("按 Gaia 自行将坐标传播到 epoch 指定的儒略年，另存新表。缺少参考年时传 from_epoch。",
                          dict(file=FILE, epoch=NUMBER, from_epoch=NUMBER), ["file", "epoch"]),
    "hr_diagram": tool("按 Gaia 源去重，保留有效测光和正视差，画 BP−RP 与绝对 G 星等。"
                       "默认阈值包含等号。要求大于或小于时分别设置 strict_snr 或 strict_ruwe=true。"
                       "不改正消光和视差零点。", dict(file=FILE, min_snr=POSITIVE, max_ruwe=POSITIVE,
                                                   strict_snr=BOOL, strict_ruwe=BOOL), ["file"]),
    "topcat_open": tool("按用户要求启动或复用本机 TOPCAT，加载 FITS/VOTable，检查 samp.ok 回执。",
                         dict(TOPCAT, file=FILE), ["file"], external=True),
    "samp_send": tool("将 FITS/VOTable 发送给已运行的本机 TOPCAT，不启动新进程。", dict(TOPCAT, file=FILE),
                      ["file"], external=True),
}
