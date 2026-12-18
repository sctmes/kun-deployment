"""Read-only commissioning status for the two-data-node, one-witness profile."""
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


LABELS = {
    "app": "KUN 服务",
    "local": "当前提供服务的数据副本",
    "peer": "另一台服务器的数据副本",
    "witness": "见证节点",
    "quorum": "仲裁",
}


def classify(resources, own_id, peer_id, witness_id):
    """Only explicit local observations may mark a check healthy."""
    def unique(items, key, value):
        (item,) = [item for item in items if item[key] == value]
        return item

    # CLI schema: drbd-utils 9.34.0, 'drbdsetup status r0 --json'.
    resource = unique(resources, "name", "r0")
    if resource["node-id"] != own_id:
        raise ValueError("unexpected local node ID")
    local = unique(resource["devices"], "volume", 0)
    peers = resource["connections"]
    checks = {
        "local": resource["role"] == "Primary" and local["disk-state"] == "UpToDate",
        "peer": None,
        "witness": None,
        "quorum": (local["quorum"] is True and resource["suspended"] is False
                   and resource["force-io-failures"] is False),
    }
    for key, node_id in (("peer", peer_id), ("witness", witness_id)):
        try:
            connection = unique(peers, "peer-node-id", node_id)
            if connection["connection-state"] != "Connected":
                checks[key] = False
                continue
            volume = unique(connection["peer_devices"], "volume", 0)
            checks[key] = (volume["replication-state"] == "Established"
                           and volume["peer-disk-state"] == ("Diskless" if key == "witness" else "UpToDate"))
        except (KeyError, TypeError, ValueError):
            pass
    return checks


def probe_app():
    connection = HTTPConnection("127.0.0.1", 10584, timeout=1)
    try:
        connection.request("GET", "/health/ready")
        response = connection.getresponse()
        return response.status == 200 and response.read(6) == b"ready"
    except (HTTPException, OSError):
        return False
    finally:
        connection.close()


def sample(snapshot, drbdsetup, own_id, peer_id, witness_id):
    checks = dict.fromkeys(LABELS)
    checks["app"] = probe_app()
    try:
        raw = subprocess.check_output(
            [drbdsetup, "status", "r0", "--json"], timeout=2, stderr=subprocess.DEVNULL
        )
        checks.update(classify(json.loads(raw), own_id, peer_id, witness_id))
    except (subprocess.SubprocessError, OSError, ValueError, TypeError, KeyError):
        # Replace any earlier success, even if this sample couldn't read DRBD.
        pass
    with tempfile.NamedTemporaryFile(mode="w", dir=snapshot.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump({"at": time.monotonic(), "checks": checks}, stream)
            stream.flush()
            temporary.chmod(0o644)
            os.replace(temporary, snapshot)
        finally:
            temporary.unlink(missing_ok=True)


def current(snapshot):
    try:
        result = json.loads(snapshot.read_text(encoding="utf-8"))
        if isinstance(result["checks"], dict) and 0 <= time.monotonic() - result["at"] < 9:
            return result["checks"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {}


def render(checks):
    ready = all(checks.get(key) is True for key in LABELS)
    headline = "可以验收" if ready else "暂未通过"
    status = {True: "正常", False: "未就绪", None: "暂未确认"}
    rows = "".join(
        f"<li><span>{label}</span><b class=s-{state}>{status[state]}</b></li>"
        for key, label in LABELS.items()
        for state in [True if checks.get(key) is True else False if checks.get(key) is False else None]
    )
    page = f"""<!doctype html><html lang=zh-CN><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<meta http-equiv=refresh content=5><title>KUN 装机验收</title>
<style>
:root{{color-scheme:dark;font:1rem/1.6 system-ui,sans-serif;background:#000;color:#f4f4f4}}
body{{margin:0}}main{{max-width:38rem;margin:5vh auto;padding:1.25rem}}
p{{color:#c8c8c8}}small{{color:#ff9000;letter-spacing:.1em}}h1{{margin:0}}
ul{{padding:0;border:1px solid #343434;border-radius:.6rem}}li{{display:flex;justify-content:space-between;
gap:1rem;padding:.8rem 1rem}}li+li{{border-top:1px solid #343434}}b{{white-space:nowrap;color:#ffb458}}
.s-True{{color:#9de4b4}}.s-None{{color:#ccc}}
</style><main><small>KUN · 装机验收</small><h1>{headline}</h1>
<p>{'KUN、两份数据副本和见证节点均已就绪。' if ready else '装机刚结束时，数据副本还可能在同步。等一会儿再看；如果一直没有变化，联系维护者。'}</p>
<ul>{rows}</ul><p>每 5 秒自动刷新。这里不执行任何安装或切换操作。</p>
</main></html>"""
    return ready, page.encode("utf-8")


def serve(snapshot, vip, port):
    class Handler(BaseHTTPRequestHandler):
        server_version = "KUN-Status"
        sys_version = ""
        # Avoid leaking internal IPs, request paths, or payloads to the journal.
        def log_message(self, *_args):
            pass

        def setup(self):
            self.request.settimeout(2)
            super().setup()

        def do_GET(self):
            self.status_response(False)

        def do_HEAD(self):
            self.status_response(True)

        def status_response(self, head):
            # Verify kernel-observed destination and Host, not proxy headers.
            if (self.connection.getsockname()[0] != vip
                    or self.headers.get("Host") not in (vip, f"{vip}:{port}")):
                self.send_error(404)
                return
            if self.path not in ("/status", "/status/"):
                self.send_error(404)
                return
            ready, page = render(current(snapshot))
            self.send_response(200 if ready else 503)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            if not head:
                self.wfile.write(page)

    HTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    operation, path, *args = sys.argv[1:]
    if operation == "sample":
        sample(Path(path), args[0], *map(int, args[1:]))
    elif operation == "serve":
        serve(Path(path), args[0], int(args[1]))
    else:
        raise SystemExit("unsupported operation")
