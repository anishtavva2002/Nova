"""Optional Ollama adapter using only Python's standard library.

The adapter talks to an already-running local Ollama service. It never starts
Ollama, downloads models, or retains a model after a response by default.
"""
from __future__ import annotations

import ipaddress
import json
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from nova.providers import (
    IntelligenceRequest,
    IntelligenceResponse,
    ProviderKind,
)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_local(request: Request, timeout: float):
    # Ignore HTTP(S)_PROXY environment variables and never follow redirects away from loopback.
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    return opener.open(request, timeout=timeout)


class OllamaError(RuntimeError):
    """An Ollama request failed or returned an invalid response."""


@dataclass(frozen=True)
class OllamaSettings:
    model: str = "llama3.2"
    base_url: str = "http://127.0.0.1:11434"
    timeout_seconds: float = 60.0
    health_timeout_seconds: float = 1.0
    context_tokens: int = 4096
    max_output_tokens: int = 1024
    keep_alive: str | int = 0

    def __post_init__(self) -> None:
        if not self.model.strip():
            raise ValueError("Ollama model must not be empty.")
        if self.timeout_seconds <= 0 or self.health_timeout_seconds <= 0:
            raise ValueError("Ollama timeouts must be positive.")
        if self.context_tokens < 512:
            raise ValueError("Ollama context_tokens must be at least 512.")
        if not 1 <= self.max_output_tokens < self.context_tokens:
            raise ValueError("max_output_tokens must be positive and smaller than context_tokens.")
        parsed = urlsplit(self.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Ollama base_url must be an HTTP(S) URL.")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Ollama base_url must not contain credentials, query or fragment.")
        host = parsed.hostname.casefold()
        is_loopback = host == "localhost"
        try:
            is_loopback = is_loopback or ipaddress.ip_address(host).is_loopback
        except ValueError:
            pass
        if not is_loopback:
            raise ValueError(
                "Ollama must use a loopback address. Remote model endpoints require a separate, "
                "explicit remote-provider integration."
            )


class OllamaProvider:
    provider_id = "ollama"
    kind = ProviderKind.LOCAL
    capabilities = frozenset({"chat", "reasoning", "summarization", "code"})
    
    def __init__(self, settings: OllamaSettings | None = None) -> None:
        self.settings = settings or OllamaSettings()
        self.max_context_tokens = self.settings.context_tokens

    def _url(self, path: str) -> str:
        return self.settings.base_url.rstrip("/") + path

    def is_available(self) -> bool:
        """Check the local daemon without launching it or loading a model."""
        request = Request(self._url("/api/tags"), headers={"Accept": "application/json"})
        try:
            with _open_local(request, timeout=self.settings.health_timeout_seconds) as response:
                return 200 <= response.status < 300
        except (OSError, URLError, TimeoutError, ValueError):
            return False

    def generate(self, request: IntelligenceRequest) -> IntelligenceResponse:
        available_context = self.settings.context_tokens - min(
            request.max_output_tokens, self.settings.max_output_tokens
        )
        # A conservative character estimate prevents obviously oversized prompts;
        # Ollama remains responsible for tokenizer-accurate context accounting.
        if len(request.prompt) > available_context * 4:
            raise OllamaError(
                "Prompt exceeds the configured context budget. Reduce the prompt or increase context_tokens."
            )

        output_limit = min(request.max_output_tokens, self.settings.max_output_tokens)
        payload = {
            "model": self.settings.model,
            "messages": [{"role": "user", "content": request.prompt}],
            "stream": False,
            "keep_alive": self.settings.keep_alive,
            "options": {
                "num_ctx": self.settings.context_tokens,
                "num_predict": output_limit,
            },
        }
        http_request = Request(
            self._url("/api/chat"),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with _open_local(http_request, timeout=self.settings.timeout_seconds) as response:
                raw = response.read(4_000_001)
                if len(raw) > 4_000_000:
                    raise OllamaError("Ollama response exceeded the 4 MB safety limit.")
                body = json.loads(raw.decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read(1024).decode("utf-8", errors="replace")
            raise OllamaError(f"Ollama returned HTTP {exc.code}: {detail}") from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise OllamaError(f"Could not reach local Ollama: {exc}") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OllamaError("Ollama returned an invalid JSON response.") from exc

        message = body.get("message") if isinstance(body, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise OllamaError("Ollama response did not contain message.content.")

        return IntelligenceResponse(
            text=content,
            provider_id=self.provider_id,
            input_tokens=body.get("prompt_eval_count") if isinstance(body, dict) else None,
            output_tokens=body.get("eval_count") if isinstance(body, dict) else None,
            metadata={"model": self.settings.model},
        )
