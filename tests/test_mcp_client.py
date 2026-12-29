"""The minimal MCP client, against a local HTTP server that speaks streamable HTTP."""

from __future__ import annotations

import json
import socketserver
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from bm_server.mcp_client import McpError, McpSession, endpoint_answers, parse_response, timed_search


def test_parse_plain_json():
    assert parse_response('{"jsonrpc":"2.0","id":1,"result":{"x":1}}', "application/json")["result"] == {"x": 1}


def test_parse_event_stream_skips_notifications():
    body = 'event: message\ndata: {"jsonrpc":"2.0","method":"log"}\n\nevent: message\ndata: {"id":1,"result":{}}\n'
    assert parse_response(body, "text/event-stream") == {"id": 1, "result": {}}


def test_parse_event_stream_without_response():
    with pytest.raises(McpError):
        parse_response("event: ping\n", "text/event-stream")


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        ("<html>hello</html>", "text/html"),
        ("", "application/json"),
        ("[1, 2]", "application/json"),
        ("data: hello\n", "text/event-stream"),
        ("data: 1\n", "text/event-stream"),
    ],
)
def test_a_reply_that_is_not_json_rpc_is_an_error(body, content_type):
    with pytest.raises(McpError, match="JSON-RPC"):
        parse_response(body, content_type)


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        ({"error": {"code": -32600, "message": "bad session"}}, "tools/call: bad session"),
        ({"error": {"code": -32600}}, "-32600"),
        ({"error": "Unauthorized"}, "tools/call: Unauthorized"),
        ({"error": None}, "tools/call: None"),
        ({"result": None}, "None"),
        ({"result": "ok"}, "ok"),
        ({}, "None"),
        ({"result": {"isError": True, "content": None}}, "bm_search: tool error"),
        ({"result": {"isError": True, "content": ["boom"]}}, "bm_search: .*boom"),
    ],
)
def test_an_error_or_result_of_any_shape_is_reported(monkeypatch, reply, message):
    monkeypatch.setattr(McpSession, "_post", lambda *_: (json.dumps(reply), "application/json", {}))
    with pytest.raises(McpError, match=message):
        McpSession("http://127.0.0.1:9/mcp").call_tool("bm_search", {})


class NotHttpHandler(socketserver.StreamRequestHandler):
    """Some other service on the port, which doesn't speak HTTP."""

    def handle(self):
        """Read the request line, then answer in another protocol."""
        self.rfile.readline()
        self.wfile.write(b"220 mail.example.com ready\r\n")


def test_a_service_that_does_not_speak_http():
    with socketserver.TCPServer(("127.0.0.1", 0), NotHttpHandler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_address[1]}/mcp"
        assert not endpoint_answers(url)
        with pytest.raises(McpError, match="220 mail"):
            McpSession(url).initialize()
        server.shutdown()


class FakeMcpHandler(BaseHTTPRequestHandler):
    """Answers initialize and tools/call as Basic Memory does, over SSE."""

    tool_error = False

    def do_GET(self):  # noqa: N802  # pylint: disable=invalid-name
        """Like the real server: a bare GET is a bad request."""
        self.send_response(400)
        self.end_headers()

    def do_POST(self):  # noqa: N802  # pylint: disable=invalid-name
        """Answer one JSON-RPC message."""
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "id" not in message:
            self.send_response(202)
            self.end_headers()
            return
        if message["method"] == "tools/call":
            assert self.headers["mcp-session-id"] == "s1"
            result = {"content": [{"type": "text", "text": "boom"}], "isError": self.tool_error}
        else:
            result = {"protocolVersion": "2025-06-18"}
        body = f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'id': message['id'], 'result': result})}\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("mcp-session-id", "s1")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):  # pylint: disable=arguments-differ
        """Keep test output quiet."""
        del args


@pytest.fixture
def server_url():
    server = HTTPServer(("127.0.0.1", 0), FakeMcpHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/mcp"
    server.shutdown()
    FakeMcpHandler.tool_error = False


def test_endpoint_answers(server_url):
    assert endpoint_answers(server_url)
    assert not endpoint_answers("http://127.0.0.1:9/mcp", timeout=0.5)


def test_timed_search(server_url):
    first_ms, second_ms = timed_search(server_url, "main")
    assert first_ms >= 0
    assert second_ms >= 0


def test_tool_error_raises(server_url):
    FakeMcpHandler.tool_error = True
    session = McpSession(server_url)
    session.initialize()
    with pytest.raises(McpError, match="boom"):
        session.call_tool("bm_search", {})


def test_unreachable_server_raises():
    with pytest.raises(McpError):
        McpSession("http://127.0.0.1:9/mcp", timeout=0.5).initialize()
