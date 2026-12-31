"""Exercise real MCP stdio calls from a foreign working directory. Never switch client trust settings."""
from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
import json
from pathlib import Path
import sys
import tempfile
import threading
from xmlrpc.server import SimpleXMLRPCServer

import anyio
import mcp
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"scripts"))
sys.path.insert(0, str(ROOT/"src"))
from install_mcp import NAME, config_for, decode, definition, locations
from astro_catalog.mcp_tools import TOOLS


@asynccontextmanager
async def connect(launch, cwd, extra=(), env=None):
    params = mcp.StdioServerParameters(command=launch["command"], args=launch["args"]+list(extra), cwd=cwd, env=env)
    async with stdio_client(params) as (reader, writer), mcp.ClientSession(reader, writer) as session:
        with anyio.fail_after(30):
            init = await session.initialize()
            assert init.serverInfo.name == NAME
            tools = await session.list_tools()
            assert {t.name for t in tools.tools} == set(TOOLS)
        print(f"{init.protocolVersion} / {len(tools.tools)} tools", flush=True)
        yield session


async def test_samp(launch, work, sample, call):
    """Use an isolated lockfile and a loopback fixture, never the user's desktop or profile."""
    home = work / "samp-fixture"
    home.mkdir()
    received = []
    def receive(key, client, msg, timeout):
        assert key == "test-key" and client == "tc"
        assert msg["samp.mtype"] == "table.load.fits"
        assert msg["samp.params"]["url"] == Path(sample).as_uri()
        received.append(msg["samp.params"]["name"])
        return {"samp.status":"samp.ok", "samp.result":{}}
    methods = {"register":lambda secret: {"samp.private-key":"test-key"},
               "unregister":lambda key: "", "declareMetadata":lambda key, meta: "",
               "getRegisteredClients":lambda key: ["other", "tc"],
               "getMetadata":lambda key, client: {"samp.name":"TOPCAT" if client=="tc" else "Other"},
               "callAndWait":receive}
    with SimpleXMLRPCServer(("127.0.0.1", 0), logRequests=False) as hub:
        port = hub.server_address[1]
        (home/".samp").write_text(f"samp.hub.xmlrpc.url=http://127.0.0.1:{port}/\nsamp.secret=fixture\n")
        for name, fn in methods.items():
            hub.register_function(fn, "samp.hub."+name)
        thread = threading.Thread(target=hub.serve_forever, daemon=True)
        thread.start()
        try:
            env = {"USERPROFILE":str(home), "HOME":str(home)}
            async with connect(launch, work, ["--output-root", str(work/"outputs")], env) as session:
                for name in ("samp_send", "topcat_open"):
                    reply = await call(session, name, file=sample, client="tc", label=name)
                    assert reply["ack"] == "samp.ok"
            assert received == ["samp_send","topcat_open"]
        finally:
            hub.shutdown()
            thread.join()


async def verify(opt):
    launch = definition(opt.python)
    (ROOT/".work").mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="mcp-verify-", dir=ROOT/".work"))
    print("Test output", work, flush=True)
    checks = {}
    called = set()

    async def call(session, name, /, *, fail=False, image=False, **kw):
        with anyio.fail_after(180):
            result = await session.call_tool(name, kw)
        assert result.isError == fail, (name, result.content[0].text[:480])
        called.add(name)
        if fail:
            return
        obj = result.structuredContent
        assert obj == json.loads(result.content[0].text)
        if image:
            assert result.content[1].mimeType == "image/png" and result.content[1].data.startswith("iVBOR")
        return obj

    for client in opt.client:
        config = decode(client, locations()[client].read_bytes())
        key, expected = config_for(client, launch)
        actual = config[key][NAME]
        assert actual == expected, "Launch configuration differs from the trusted project"
        print("Configured", client, flush=True)
        async with connect(actual, work) as s:
            runs = await call(s, "list_runs", limit=1)
            assert runs["status"] == "ok"
            checks[client] = dict(list_runs="ok", tools=len(TOOLS))

    scratch = work/"outputs"
    extra = ["--output-root", str(scratch)]
    print("Isolated output directory", flush=True)
    async with connect(launch, work, extra) as s:
        guides = (await s.list_resources()).resources
        assert len(guides) == 3
        for guide in guides:
            assert len((await s.read_resource(guide.uri)).contents[0].text) > 150
        assert (await call(s, "inspect_catalog", name="data/lamost_demo.csv"))["status"] == "ok"
        missing = await call(s, "plan_catalog", task="sage")
        assert missing["status"] == "needs_input"
        await call(s, "preview_table", file=str(Path.home()/".claude.json"), fail=True)
        await call(s, "topcat_open", file="fake.fits", jar="fake.jar", fail=True)
        await call(s, "samp_send", file="https://example.org/test.fits", fail=True)
        await call(s, "adql_query", query="DELETE FROM fake", network="offline", fail=True)
        cfg = dict(task="compose", demo=True)
        assert (await call(s, "plan_catalog", **cfg))["status"] == "ready"
        demo = await call(s, "run_catalog", **cfg)
        repeat = await call(s, "rerun", ref="last", task="compose")
        changes = await call(s, "compare", base=demo["run_id"], other=repeat["run_id"])
        assert demo["stats"]["rows"] == 5 and sum(changes[k] for k in ("added","changed","removed")) == 0
        await call(s, "show_plot", ref=demo["run_id"], image=True)
        checks["demo"] = {"rows":5, "plot":"PNG", "rerun_changes":0, "resources":len(guides)}
        print("Demo and negative checks passed", flush=True)
        if opt.online:
            result = await call(s, "adql_query", query="SELECT TOP 2 source_id,ra,dec FROM gaia.dr3lite",
                                service="gavo", maxrec=8)
            assert result["rows"] == 2
            checks["live_gavo"] = result["rows"]
    await test_samp(launch, work, demo["result"], call)
    checks["tools_exercised"] = sorted(called)
    checks["desktop"] = "samp_send and topcat_open passed with an isolated loopback SAMP fixture, no desktop launched."
    (work/"checks.json").write_text(json.dumps(checks, ensure_ascii=False, indent=2), encoding="utf8")
    print("PASS", checks, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--client", action="append", default=[], choices=list(locations()))
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--online", action="store_true", help="对公开 GAVO 发起两行测试查询")
    anyio.run(verify, parser.parse_args())
