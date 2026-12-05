from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from . import __version__

PROTOCOL_VERSION = "2025-06-18"
EXTENSION_NAME = "downstream-radar"


class RelateError(RuntimeError):
    pass


class RelateClient:
    def __init__(self, source: TextIO, sink: TextIO):
        self.source = source
        self.sink = sink
        self.caps: dict[str, Any] = {}
        self._request_id = 0

    def _send(self, message: dict[str, Any]) -> None:
        self.sink.write(json.dumps({"jsonrpc": "2.0", **message}, separators=(",", ":")) + "\n")
        self.sink.flush()

    def _receive(self) -> dict[str, Any]:
        line = self.source.readline()
        if not line:
            raise RelateError("Relate closed the extension session")
        try:
            message = json.loads(line)
        except ValueError as error:
            raise RelateError("Relate sent an invalid JSON message") from error
        if not isinstance(message, dict):
            raise RelateError("Relate sent a message that was not an object")
        return message

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._request_id += 1
        request_id = self._request_id
        self._send({"id": request_id, "method": method, "params": params})
        while True:
            response = self._receive()
            if response.get("id") != request_id:
                continue
            if "error" in response:
                raise RelateError(f"{method}: {response['error']}")
            result = response.get("result")
            if not isinstance(result, dict):
                raise RelateError(f"{method}: Relate did not return a result object")
            return result

    def start(self) -> dict[str, Any]:
        envelope = self._receive()
        response = self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": EXTENSION_NAME, "version": __version__},
            },
        )
        if response.get("protocolVersion") != PROTOCOL_VERSION:
            version = response.get("protocolVersion")
            raise RelateError(
                f"Relate uses MCP {version!r}; this extension requires {PROTOCOL_VERSION}"
            )
        self.caps = response.get("caps", {})
        if not isinstance(self.caps, dict):
            raise RelateError("Relate sent invalid extension capabilities")
        self._send({"method": "notifications/initialized"})
        return envelope

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        response = self.request("tools/call", {"name": tool, "arguments": arguments})
        for content in response.get("content", []):
            if content.get("type") != "text":
                continue
            if response.get("isError"):
                raise RelateError(f"{tool}: {content.get('text', 'Relate tool failed')}")
            try:
                data = json.loads(content["text"])
            except (KeyError, ValueError, TypeError) as error:
                raise RelateError(f"{tool}: Relate returned invalid JSON") from error
            if isinstance(data, dict):
                return data
        raise RelateError(f"{tool}: Relate returned no result object")


def stdio_client() -> RelateClient:
    return RelateClient(sys.stdin, sys.stdout)
