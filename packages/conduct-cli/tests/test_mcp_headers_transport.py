"""Real pinned mcp-remote client against a synthetic local MCP server."""

import json
import os
import queue
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conduct_cli.mcp_client_config import header_command

CLIENT = os.environ.get("MCP_REMOTE_TEST_CLIENT")
INITIAL_TOKEN = "cond_agt_transport_fixture_initial"
ROTATED_TOKEN = "cond_agt_transport_fixture_rotated"
PROCESS_TIMEOUT_SECONDS = 30


@pytest.mark.skipif(
    not CLIENT or not shutil.which("node"),
    reason="Set MCP_REMOTE_TEST_CLIENT to pinned mcp-remote dist/client.js for transport acceptance",
)
def test_bridge_refreshes_from_canonical_store_without_inline_tokens(tmp_path):
    home = tmp_path / "home"
    store = home / ".conduct/config.json"
    store.parent.mkdir(parents=True)
    observations = {"refused": 0, "retried": 0, "methods": set()}

    class Server(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self.send_response(405)
            self.end_headers()

        def do_DELETE(self):
            self.send_response(204)
            self.end_headers()

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            method = request.get("method")
            observations["methods"].add(method)
            if method == "tools/list" and observations["refused"] == 0:
                store.write_text(
                    json.dumps({"api_url": base, "agent_token": ROTATED_TOKEN})
                )
                observations["refused"] += 1
                self.send_response(401)
                self.send_header("WWW-Authenticate", "Bearer")
                self.end_headers()
                return
            expected = ROTATED_TOKEN if observations["refused"] else INITIAL_TOKEN
            if self.headers.get("Authorization") != "Bearer " + expected:
                self.send_response(403)
                self.end_headers()
                return
            if method == "tools/list":
                observations["retried"] += 1
            if "id" not in request:
                self.send_response(202)
                self.end_headers()
                return
            result = {"tools": []} if method == "tools/list" else {"resources": []}
            if method == "initialize":
                result = {
                    "protocolVersion": request["params"]["protocolVersion"],
                    "capabilities": {"tools": {}, "resources": {}},
                    "serverInfo": {"name": "fixture", "version": "1"},
                }
            response = json.dumps(
                {"jsonrpc": "2.0", "id": request["id"], "result": result}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    base = f"http://127.0.0.1:{server.server_port}"
    store.write_text(json.dumps({"api_url": base, "agent_token": INITIAL_TOKEN}))
    store.chmod(0o600)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    environment = {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}
    try:
        process = subprocess.Popen(
            [
                "node",
                CLIENT.replace("client.js", "proxy.js"),
                base + "/mcp",
                "--header-command",
                header_command(),
                "--no-oauth",
                "--silent",
            ],
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        lines = queue.Queue()
        captured = []

        def read_stdout():
            for line in process.stdout:
                captured.append(line)
                lines.put(line)

        reader = threading.Thread(target=read_stdout, daemon=True)
        reader.start()

        def request(identifier, method, params=None):
            body = {"jsonrpc": "2.0", "id": identifier, "method": method}
            if params is not None:
                body["params"] = params
            process.stdin.write(json.dumps(body) + "\n")
            process.stdin.flush()
            while True:
                response = json.loads(lines.get(timeout=PROCESS_TIMEOUT_SECONDS))
                if response.get("id") == identifier:
                    assert "error" not in response
                    return response["result"]

        request(
            1,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "fixture", "version": "1"},
            },
        )
        process.stdin.write(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        )
        process.stdin.flush()
        assert request(2, "tools/list") == {"tools": []}
        assert request(3, "resources/list") == {"resources": []}
        process.terminate()
        process.wait(timeout=PROCESS_TIMEOUT_SECONDS)
        reader.join(timeout=PROCESS_TIMEOUT_SECONDS)
        diagnostics = process.stderr.read()
    finally:
        if "process" in locals() and process.poll() is None:
            process.kill()
            process.wait(timeout=PROCESS_TIMEOUT_SECONDS)
        server.shutdown()
        server.server_close()
        worker.join(timeout=PROCESS_TIMEOUT_SECONDS)
    assert observations["refused"] == observations["retried"] == 1
    assert {"initialize", "tools/list", "resources/list"} <= observations["methods"]
    output = "".join(captured) + diagnostics
    assert INITIAL_TOKEN not in output
    assert ROTATED_TOKEN not in output
