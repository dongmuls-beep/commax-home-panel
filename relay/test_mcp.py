"""Self-check for mcp_server (no HA, no token): python test_mcp.py"""
import json
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta

import mcp_server as s

calls = []
s.relay.ha = lambda method, path, body=None: calls.append((method, path, body)) or {"state": "off", "attributes": {}}
srv = s.ThreadingHTTPServer(("127.0.0.1", 0), s.H)
threading.Thread(target=srv.serve_forever, daemon=True).start()


def post(body, path="/mcp"):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_port}{path}", raw, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None


def tool(name, /, **a):
    return post({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": a}})[1]


s.ALLOW = set()
assert post({"jsonrpc": "2.0", "id": 1, "method": "ping"})[0] == 403  # empty list = nobody
s.ALLOW = {"127.0.0.1"}
assert post(b"{")[0] == 400 and post(b"x" * 70000)[0] == 413 and post({}, "/chat")[0] == 404
assert post([])[1]["error"]["code"] == -32600
r = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})[1]["result"]
assert r["protocolVersion"] == "2025-03-26"
assert post({"jsonrpc": "2.0", "method": "notifications/initialized"}) == (202, None)
names = {t["name"] for t in post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})[1]["result"]["tools"]}
assert {"away_draft", "away_confirm", "away_cancel", "vacuum_action"} <= names
assert not any(w in n for n in names for w in ("gas", "lock", "door"))
assert tool("unlock_door")["error"]["code"] == -32602 and not calls
assert tool("set_light", name="없는 등", on=True)["result"]["isError"] and not calls
now = datetime.now(s.relay.KST)
d = [(now + timedelta(hours=h)).strftime(s.relay.FMT) for h in (1, 9)]
assert "부재 초안" in tool("away_draft", start=d[0], end=d[1])["result"]["content"][0]["text"] and not calls
assert "부재 설정 완료" in tool("away_confirm")["result"]["content"][0]["text"] and calls
listed = {t["name"]: t for t in post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})[1]["result"]["tools"]}
assert listed["energy_cost"]["annotations"]["readOnlyHint"] is True
assert listed["set_light"]["annotations"]["readOnlyHint"] is False
calls.clear()
assert tool("energy_cost")["result"]["content"][0]["text"] and calls and all(m == "GET" for m, _, _ in calls)
print("MCP_OK")
