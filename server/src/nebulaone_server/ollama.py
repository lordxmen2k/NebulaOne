"""Minimal stdlib HTTP client for a local Ollama server.

Only the endpoints the server needs are implemented: /api/chat (streaming),
/api/tags and /api/version. There are no retries: a refused connection, an
HTTP error or an in-stream error raises OllamaError immediately with an
actionable message (fail fast, never spin on a dead endpoint).
"""

from __future__ import annotations

import http.client
import json
import socket
import urllib.parse
from typing import Any, Iterator

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_L1_MODEL = "qwen3:4b-instruct-2507-q4_K_M"


class OllamaError(RuntimeError):
    """Ollama is unreachable, returned an error, or lacks the configured model."""


def _strip_latest(name: str) -> str:
    return name[: -len(":latest")] if name.endswith(":latest") else name


def model_matches(wanted: str, available: str) -> bool:
    """Match model names the way Ollama displays them (implicit :latest tag)."""
    return wanted == available or _strip_latest(wanted) == _strip_latest(available)


class OllamaClient:
    def __init__(
        self,
        base_url: str = DEFAULT_OLLAMA_URL,
        model: str = DEFAULT_L1_MODEL,
        *,
        timeout: float = 120.0,
        keep_alive: str | None = None,
    ) -> None:
        parsed = urllib.parse.urlsplit(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise OllamaError(
                f"invalid Ollama base URL {base_url!r}; expected http://host:port"
            )
        if timeout <= 0:
            raise ValueError("timeout must be > 0")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = float(timeout)
        self.keep_alive = keep_alive
        self._scheme = parsed.scheme
        self._host = parsed.hostname
        self._port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self._prefix = parsed.path.rstrip("/")

    # -- HTTP plumbing -------------------------------------------------------
    def _connection(self):
        cls = http.client.HTTPSConnection if self._scheme == "https" else http.client.HTTPConnection
        return cls(self._host, self._port, timeout=self.timeout)

    def _open(self, method: str, path: str, body: dict | None = None):
        conn = self._connection()
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            conn.request(method, self._prefix + path, body=data, headers=headers)
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException, socket.timeout) as exc:
            conn.close()
            raise OllamaError(f"could not reach Ollama at {self.base_url}: {exc}") from exc
        return conn, resp

    def _http_error(self, resp: http.client.HTTPResponse) -> OllamaError:
        try:
            raw = resp.read()
        except (OSError, http.client.HTTPException, socket.timeout):
            raw = b""
        detail = raw.decode("utf-8", errors="replace").strip()
        try:
            obj = json.loads(detail)
            if isinstance(obj, dict) and isinstance(obj.get("error"), str):
                detail = obj["error"]
        except json.JSONDecodeError:
            pass
        message = (
            f"Ollama at {self.base_url} returned HTTP {resp.status} "
            f"for model {self.model!r}: {detail or resp.reason}"
        )
        if resp.status == 404 or "not found" in detail.lower():
            message += f". Pull the model first: ollama pull {self.model}"
        return OllamaError(message)

    def _get_json(self, path: str) -> dict:
        conn, resp = self._open("GET", path)
        try:
            if resp.status != 200:
                raise self._http_error(resp)
            try:
                raw = resp.read()
            except (OSError, http.client.HTTPException, socket.timeout) as exc:
                raise OllamaError(f"Ollama at {self.base_url} failed reading {path}: {exc}") from exc
        finally:
            conn.close()
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OllamaError(f"Ollama at {self.base_url} returned invalid JSON for {path}: {exc}") from exc
        if not isinstance(obj, dict):
            raise OllamaError(f"Ollama at {self.base_url} returned unexpected JSON for {path}")
        return obj

    # -- API -----------------------------------------------------------------
    def version(self) -> str:
        return str(self._get_json("/api/version").get("version", ""))

    def tags(self) -> list[str]:
        models = self._get_json("/api/tags").get("models", [])
        names: list[str] = []
        for entry in models:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                names.append(entry["name"])
        return names

    def check(self) -> dict:
        """Verify the server is reachable and the configured model is installed."""
        version = self.version()
        names = self.tags()
        if not any(model_matches(self.model, name) for name in names):
            raise OllamaError(
                f"Ollama at {self.base_url} is running (v{version}) but model {self.model!r} "
                f"is not available. Pull it first: ollama pull {self.model}"
            )
        return {
            "version": version,
            "model": self.model,
            "base_url": self.base_url,
            "models": len(names),
        }

    def warmup(self) -> None:
        """Load the model into GPU memory so the first goal does not pay the load time."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "user", "content": "ready"}],
            "stream": False,
            "options": {"num_predict": 1},
        }
        if self.keep_alive is not None:
            payload["keep_alive"] = self.keep_alive
        conn, resp = self._open("POST", "/api/chat", payload)
        try:
            if resp.status != 200:
                raise self._http_error(resp)
            try:
                resp.read()
            except (OSError, http.client.HTTPException, socket.timeout) as exc:
                raise OllamaError(f"Ollama warm-up at {self.base_url} failed: {exc}") from exc
        finally:
            conn.close()

    def chat_stream(
        self, messages: list[dict], *, options: dict | None = None, stop: list[str] | None = None
    ) -> Iterator[str]:
        """POST /api/chat with stream=true and yield content chunks as they arrive."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "options": dict(options or {}),
        }
        if stop is not None:
            payload["options"]["stop"] = list(stop)
        if self.keep_alive is not None:
            payload["keep_alive"] = self.keep_alive
        conn, resp = self._open("POST", "/api/chat", payload)
        try:
            if resp.status != 200:
                raise self._http_error(resp)
            while True:
                try:
                    raw = resp.readline()
                except (OSError, http.client.HTTPException, socket.timeout) as exc:
                    raise OllamaError(
                        f"Ollama stream from {self.base_url} failed: {exc}"
                    ) from exc
                if not raw:
                    break
                line = raw.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise OllamaError(f"invalid JSON from Ollama stream: {exc}") from exc
                if isinstance(obj, dict) and "error" in obj:
                    raise OllamaError(f"Ollama error at {self.base_url}: {obj['error']}")
                message = obj.get("message") if isinstance(obj, dict) else None
                content = message.get("content") if isinstance(message, dict) else None
                if content:
                    yield content
                if isinstance(obj, dict) and obj.get("done"):
                    break
        finally:
            conn.close()
