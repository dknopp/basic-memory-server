"""A minimal streamable-HTTP MCP client: enough to initialize a session and call one tool."""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from importlib.metadata import version
from typing import Any

PROTOCOL_VERSION = "2025-06-18"
SESSION_HEADER = "mcp-session-id"


class McpError(Exception):
    """The server could not be reached or returned an error."""


def endpoint_answers(url: str, timeout: float = 3.0) -> bool:
    """True if anything is serving HTTP at `url`; an error status still counts as an answer."""
    try:
        with urllib.request.urlopen(url, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True
    except (OSError, http.client.HTTPException):  # unreachable, or not speaking HTTP
        return False


def _parse_message(text: str) -> dict[str, Any]:
    try:
        message = json.loads(text)
    except ValueError:
        message = None
    if not isinstance(message, dict):
        raise McpError(f"the reply is not JSON-RPC: {text[:200]!r}")
    return message


def parse_response(body: str, content_type: str) -> dict[str, Any]:
    """Return the JSON-RPC message from a plain JSON or a server-sent-events response; McpError if there is none."""
    if "text/event-stream" not in content_type:
        return _parse_message(body)
    for line in body.splitlines():
        if line.startswith("data:"):
            message = _parse_message(line[len("data:") :].strip())
            if "result" in message or "error" in message:
                return message
    raise McpError("no JSON-RPC response in the event stream")


@dataclass
class McpSession:
    """One MCP session against a streamable-HTTP endpoint."""

    url: str
    timeout: float = 30.0
    session_id: str | None = None
    _next_id: int = 1

    def _post(self, payload: dict[str, Any]) -> tuple[str, str, dict[str, str]]:
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session_id:
            headers[SESSION_HEADER] = self.session_id
        request = urllib.request.Request(self.url, json.dumps(payload).encode("utf-8"), headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
                return body, response.headers.get("Content-Type", ""), dict(response.headers)
        except (OSError, http.client.HTTPException) as error:
            raise McpError(f"{self.url}: {error}") from error

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """Send a JSON-RPC request and return its result."""
        request_id = self._next_id
        self._next_id += 1
        body, content_type, headers = self._post(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        )
        for header, value in headers.items():
            if header.lower() == SESSION_HEADER:
                self.session_id = value
        message = parse_response(body, content_type)
        if "error" in message:
            error = message["error"]
            raise McpError(f"{method}: {error.get('message', error) if isinstance(error, dict) else error}")
        result = message.get("result")
        if not isinstance(result, dict):
            raise McpError(f"{method}: the result is not an object: {result!r}")
        return result

    def initialize(self) -> dict[str, Any]:
        """Open the session."""
        result = self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "bm-server", "version": version("basic-memory-server")},
            },
        )
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Call a tool; raise McpError if the tool reports an error."""
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            parts = result.get("content") or []
            text = " ".join(str(part.get("text", "")) if isinstance(part, dict) else str(part) for part in parts)
            raise McpError(f"{name}: {text.strip() or 'tool error'}")
        return result


def timed_search(url: str, project: str, query: str = "basic memory") -> tuple[float, float]:
    """Run a search through the server; return (first search ms, second search ms).

    The first search includes warming up the embedding model, so the second is the typical speed.
    """
    session = McpSession(url)
    session.initialize()
    timings = []
    for _ in range(2):
        start = time.perf_counter()
        session.call_tool("bm_search", {"query": query, "project": project, "page_size": 1})
        timings.append((time.perf_counter() - start) * 1000)
    return timings[0], timings[1]
