import io
import json
import subprocess
import sys
from pathlib import Path

import cases

from geosint import mcp
from geosint.config import Config
from geosint.net import Net


def _server():
    net = Net(offline=True, fixtures=cases.CACHE / "http")

    def recorded(o):
        o.fixtures = [cases.FIXTURES / "street.json"]
        return o

    return mcp.Server(Config(offline=True, geoclip=False), net, recorded)


def _call(srv, name, args):
    rep = srv.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": name, "arguments": args}})
    assert rep["id"] == 7
    return rep["result"]


def test_stdio_handshake_and_tool_list():
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                                           "clientInfo": {"name": "t", "version": "0"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "nope"}]
    p = subprocess.run([sys.executable, "-m", "geosint", "mcp", "--offline"], input="\n".join(json.dumps(m) for m in msgs) + "\n",
                       capture_output=True, text=True, timeout=120)
    out = [json.loads(x) for x in p.stdout.splitlines()]  # every stdout line is a protocol message
    assert [o["id"] for o in out] == [1, 2, 3]
    assert out[0]["result"]["protocolVersion"] == "2025-06-18" and "cite" in out[0]["result"]["instructions"].lower()
    names = {t["name"] for t in out[1]["result"]["tools"]}
    assert names == {"locate", "investigate", "region_search", "check_claim", "capture_time", "file_checks", "report"}
    assert out[2]["error"]["code"] == -32601


def test_locate_returns_the_answer_and_the_files_to_cite(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOSINT_DATA_DIR", str(tmp_path))
    res = _call(_server(), "locate", {"path": str(cases.FILES / "street.jpg")})
    assert res["isError"] is False
    b = res["structuredContent"]
    assert b["verdict"] and b["evidence"] and b["places"]
    assert b["evidence_file"].endswith("evidence.png") and b["result_file"].endswith("result.json")
    assert json.loads(Path(b["result_file"]).read_text(encoding="utf-8"))["verdict"] == b["verdict"]
    assert json.loads(res["content"][0]["text"]) == b


def test_claim_file_checks_report_and_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOSINT_DATA_DIR", str(tmp_path))
    srv = _server()
    photo = str(cases.FILES / "street.jpg")
    place = next(c.claim_place for c in cases.CASES if c.claim_place)
    claim = _call(srv, "check_claim", {"path": photo, "place": place})["structuredContent"]
    assert claim["claim"]["verdict"] and claim["claim"]["reasons"]
    fc = _call(srv, "file_checks", {"path": photo})["structuredContent"]
    assert fc["file_check"] and fc["checks"]
    rep = _call(srv, "report", {"path": photo, "format": "html"})["structuredContent"]
    assert rep["file"].endswith(".html")
    bad = _call(srv, "locate", {"path": str(tmp_path / "missing.jpg")})
    assert bad["isError"] and "no such file" in bad["content"][0]["text"]


def test_serve_keeps_stdout_for_protocol():
    out = io.StringIO()
    mcp.serve(io.StringIO('{"jsonrpc":"2.0","id":1,"method":"ping"}\nnot json\n'), out, _server())
    lines = [json.loads(x) for x in out.getvalue().splitlines()]
    assert lines[0] == {"jsonrpc": "2.0", "id": 1, "result": {}} and lines[1]["error"]["code"] == -32700


def test_skill_script_prints_the_brief(tmp_path):
    import os
    from pathlib import Path

    script = Path(__file__).resolve().parents[1] / "skills" / "geosint" / "scripts" / "geosint_brief.py"
    env = {**os.environ, "GEOSINT_DATA_DIR": str(tmp_path)}
    p = subprocess.run([sys.executable, str(script), str(cases.FILES / "street.jpg"), "--file"], capture_output=True, text=True, timeout=300, env=env)
    assert p.returncode == 0, p.stderr[-500:]
    b = json.loads(p.stdout)
    assert b["file_check"] and b["result_file"].startswith(str(tmp_path))
