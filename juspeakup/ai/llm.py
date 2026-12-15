"""Client for a local language model server (Ollama or any OpenAI-compatible one).

JuSpeakUp does not bundle a language model. It talks over HTTP to a server
running on this computer: Ollama by default (free, MIT), or llama.cpp's
``llama-server``, LM Studio, vLLM, ... with ``llm_provider = "openai"``.
Nothing is sent anywhere else: the URL defaults to 127.0.0.1.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

import numpy as np

_THINK = re.compile(r"<think>.*?</think>\s*", re.S)


KEEP_ALIVE = "15m"  # unloaded after 15 idle minutes (loading again takes ~40 s); idle models use no CPU


class LLMError(RuntimeError):
    """The language model server is missing, unreachable or returned an error."""


@dataclass
class LLM:
    """A chat + embedding model behind a local HTTP server."""

    provider: str = "ollama"
    url: str = "http://127.0.0.1:11434"
    model: str = "qwen3:4b-instruct"
    embed_model: str = "nomic-embed-text"
    timeout: float = 300.0
    num_ctx: int = 6144

    @classmethod
    def from_config(cls, cfg) -> LLM:
        return cls(cfg.llm_provider, cfg.llm_url.rstrip("/"), cfg.llm_model, cfg.embed_model)

    # ---------- transport ----------

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(
            self.url + path, json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            raise LLMError(f"{self.provider} server error {e.code}: {detail}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise LLMError(
                f"No language model server at {self.url}. Install Ollama (https://ollama.com), "
                f"then run: ollama pull {self.model}"
            ) from e

    def status(self) -> dict:
        """{'ok': bool, 'models': [...], 'missing': [...], 'error': str|None} without raising."""
        try:
            if self.provider == "ollama":
                req = urllib.request.Request(self.url + "/api/tags")
                with urllib.request.urlopen(req, timeout=3) as r:
                    names = [m["name"] for m in json.loads(r.read())["models"]]
                have = {n.removesuffix(":latest") for n in names}
                missing = [m for m in (self.model, self.embed_model) if m.removesuffix(":latest") not in have]
            else:
                with urllib.request.urlopen(self.url + "/v1/models", timeout=3) as r:
                    names = [m["id"] for m in json.loads(r.read()).get("data", [])]
                missing = []
            return {"ok": not missing, "models": names, "missing": missing, "error": None}
        except Exception as e:  # noqa: BLE001 - status must never raise
            return {"ok": False, "models": [], "missing": [], "error": str(e)}

    # ---------- chat ----------

    def chat(self, messages: list[dict], *, max_tokens: int = 1024, temperature: float = 0.2) -> str:
        """One reply, with any <think> reasoning removed."""
        if "qwen3" in self.model.lower() and "instruct" not in self.model.lower():
            # Qwen3's own switch for direct answers; more reliable than the API flag.
            messages = [dict(m) for m in messages]
            last = messages[-1]
            last["content"] = last["content"].rstrip() + " /no_think"
        if self.provider == "ollama":
            d = self._post(
                "/api/chat",
                {
                    "model": self.model,
                    "messages": messages,
                    "stream": False,
                    "think": False,
                    "keep_alive": KEEP_ALIVE,
                    "options": {"temperature": temperature, "num_predict": max_tokens, "num_ctx": self.num_ctx},
                },
            )
            text = d.get("message", {}).get("content", "")
        else:
            d = self._post(
                "/v1/chat/completions",
                {"model": self.model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature},
            )
            text = d["choices"][0]["message"]["content"] or ""
        text = _THINK.sub("", text)
        if "</think>" in text:  # reasoning whose opening tag was in the prompt template
            text = text.rsplit("</think>", 1)[1]
        return text.strip()

    def chat_stream(self, messages: list[dict], *, max_tokens: int = 1024, temperature: float = 0.2):
        """Yield the reply in pieces as it is written, so speaking can start early."""
        if self.provider != "ollama":
            yield self.chat(messages, max_tokens=max_tokens, temperature=temperature)
            return
        import json as _json
        import urllib.request

        body = {"model": self.model, "messages": messages, "stream": True, "think": False, "keep_alive": KEEP_ALIVE,
                "options": {"temperature": temperature, "num_predict": max_tokens, "num_ctx": self.num_ctx}}
        req = urllib.request.Request(self.url + "/api/chat", data=_json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                for line in r:
                    d = _json.loads(line)
                    if d.get("error"):
                        raise LLMError(d["error"])
                    piece = d.get("message", {}).get("content", "")
                    if piece:
                        yield piece
                    if d.get("done"):
                        return
        except OSError as e:
            raise LLMError(f"Can't reach Ollama: {e}") from e

    def ask(self, system: str, user: str, **kw) -> str:
        return self.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], **kw)

    # ---------- warm-up: loading both models takes ~40 s on a laptop, answering ~3 s ----------

    def loaded(self) -> bool:
        """Are the answer and search models already in memory? (Ollama only; others: assume yes.)"""
        if self.provider != "ollama":
            return True
        try:
            with urllib.request.urlopen(self.url + "/api/ps", timeout=3) as r:
                names = {m["name"].removesuffix(":latest") for m in json.loads(r.read())["models"]}
            return {self.model.removesuffix(":latest"), self.embed_model.removesuffix(":latest")} <= names
        except Exception:  # noqa: BLE001
            return False

    def warm(self) -> None:
        """Load both models now, with the same settings real questions use (so nothing reloads)."""
        if self.provider != "ollama":
            return
        self.embed(["hello"], query=True)
        self._post("/api/chat", {"model": self.model, "messages": [{"role": "user", "content": "hi"}],
                                 "stream": False, "think": False, "keep_alive": KEEP_ALIVE,
                                 "options": {"num_predict": 1, "num_ctx": self.num_ctx}})

    # ---------- embeddings ----------

    def embed(self, texts: list[str], *, query: bool = False) -> np.ndarray:
        """L2-normalized embeddings, one row per text.

        nomic-embed-text expects task prefixes; other models ignore them harmlessly.
        """
        if not texts:
            return np.zeros((0, 0), np.float32)
        prefix = "search_query: " if query else "search_document: "
        if "nomic" in self.embed_model:
            texts = [prefix + t for t in texts]
        if self.provider == "ollama":
            d = self._post("/api/embed", {"model": self.embed_model, "input": texts, "keep_alive": KEEP_ALIVE})
            vecs = d["embeddings"]
        else:
            d = self._post("/v1/embeddings", {"model": self.embed_model, "input": texts})
            vecs = [x["embedding"] for x in sorted(d["data"], key=lambda x: x["index"])]
        m = np.asarray(vecs, np.float32)
        return m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)
