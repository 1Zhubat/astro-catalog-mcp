"""Local SAMP Standard Profile sender. Only deliver files to TOPCAT."""
import os
from pathlib import Path
import shutil
import subprocess
import time
from urllib.parse import urlsplit
from xmlrpc.client import ServerProxy, Transport
from uuid import uuid4

from .catalogs import ROOT


class LocalTransport(Transport):
    def make_connection(self, host):
        connection = super().make_connection(host)
        connection.timeout = 40
        return connection


def send(path, label, client_id=None):
    lock = Path.home() / ".samp"
    if not lock.exists():
        return None
    props = dict(line.strip().split("=", 1) for line in lock.read_text(encoding="utf8").splitlines()
                 if "=" in line and not line.lstrip().startswith("#"))
    url = props.get("samp.hub.xmlrpc.url", "")
    addr = urlsplit(url)
    if addr.scheme != "http" or addr.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("仅支持本机标准 SAMP Hub。")
    with ServerProxy(url, transport=LocalTransport()) as proxy:
        hub = proxy.samp.hub
        try:
            token = hub.register(props["samp.secret"])["samp.private-key"]
        except ConnectionRefusedError:
            return None
        try:
            hub.declareMetadata(token, {"samp.name": "AstroWorkflow"})
            clients = [cid for cid in hub.getRegisteredClients(token)
                       if hub.getMetadata(token, cid).get("samp.name", "").upper() == "TOPCAT"
                       and (not client_id or client_id == cid)]
            if not clients:
                return None
            if len(clients) != 1:
                raise ValueError("发现多个 TOPCAT，请指定 --client " + " / ".join(clients))
            mtype = "table.load." + ("fits" if path.name.lower().endswith((".fits", ".fit", ".fits.gz"))
                                     else "votable")
            message = {"samp.mtype": mtype, "samp.params": {
                "url": path.as_uri(), "name": label, "table-id": uuid4().hex}}
            reply = hub.callAndWait(token, clients[0], message, "30")
            if reply.get("samp.status") != "samp.ok":
                raise RuntimeError("TOPCAT 未确认加载 " + str(reply.get("samp.error", ""))[:300])
            return {"status": "ok", "client": clients[0], "application": "TOPCAT",
                    "ack": "samp.ok", "file": str(path), "name": label}
        finally:
            hub.unregister(token)


def open_table(file, *, launch, label=None, jar=None, client=None):
    path = Path(file).resolve(strict=True)
    if not path.is_file() or not path.name.lower().endswith(
            (".fits", ".fit", ".fits.gz", ".vot", ".votable", ".xml")):
        raise ValueError("TOPCAT 发送功能支持 FITS 和 VOTable 文件。")
    label = label or f"{path.parent.name} / {path.name}"
    result = send(path, label, client)
    if result:
        return result
    if not launch or client:
        raise RuntimeError("没有找到指定的本机 TOPCAT SAMP 客户端。")
    jar = Path(jar or os.environ.get("TOPCAT_JAR") or ROOT / "tools/topcat-full.jar").resolve()
    java = shutil.which("javaw") or shutil.which("java")
    if not java or not jar.is_file():
        raise FileNotFoundError("需要 Java 和 TOPCAT，请指定 --jar 或 TOPCAT_JAR。")
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    process = subprocess.Popen([java, "-jar", str(jar), "-samp", "-nocheckvers"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=flags, start_new_session=os.name != "nt")
    for _ in range(60):
        time.sleep(.5)
        if process.poll() is not None:
            raise RuntimeError(f"TOPCAT 启动后退出，返回码 {process.returncode}。")
        result = send(path, label)
        if result:
            return dict(result, pid=process.pid)
    raise TimeoutError("TOPCAT 未在 30 秒内注册到 SAMP。请检查本机 Hub，勿重复发送。")
