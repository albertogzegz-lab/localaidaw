"""Loopback-hardened OpenAI-compatible client targeting localAi (Tier 1 GPU)."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

_ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.DOTALL | re.IGNORECASE)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    cleaned = _THINK_BLOCK_RE.sub("", raw_text).strip()
    cleaned = _CODE_FENCE_RE.sub("", cleaned).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError(f"Model response did not contain a JSON object: {raw_text[:200]!r}")
        parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Model JSON output must be a JSON object")
    return parsed


class LocalAiClient:
    """Sovereign loopback client for localAi `/v1/chat/completions`."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8765",
        model: str = "qwen3:4b-instruct",
        timeout: float = 30.0,
    ) -> None:
        parsed = urllib.parse.urlparse(base_url.strip())
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(f"Unsupported URL scheme: {parsed.scheme!r}")
        hostname = (parsed.hostname or "").lower()
        if hostname not in _ALLOWED_LOOPBACK_HOSTS:
            raise ValueError(
                f"Anti-SSRF guardrail: LocalAiClient only permits loopback hosts {sorted(_ALLOWED_LOOPBACK_HOSTS)}, got {hostname!r}"
            )
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = float(timeout)
        # Bypass any system HTTP_PROXY/HTTPS_PROXY when hitting loopback localAi
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.15,
        max_tokens: int = 1024,
    ) -> dict[str, Any]:
        """Request a structured JSON object from localAi without external cloud egress."""
        url = f"{self.base_url}/v1/chat/completions"
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
            "response_format": {"type": "json_object"},
            "inject_sovereign_memory": False,
            "stream": False,
        }
        req = urllib.request.Request(
            url=url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Failed to reach localAi at {url}: {exc}") from exc

        choices = body.get("choices") or []
        if not choices:
            raise RuntimeError(f"Empty choices returned by localAi: {body}")
        content = choices[0].get("message", {}).get("content", "")
        return _extract_json_object(str(content))
