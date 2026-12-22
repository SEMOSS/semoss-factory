#!/usr/bin/env python3
"""A stand-in for an OpenAI-compatible model server, for end-to-end runs.

It answers /v1/models and /v1/chat/completions with fixed, repeatable replies, so a
journey that calls a model never depends on a real provider, a key or network luck.
Every reply starts with "FAKE-LLM:" and echoes the last user message, which lets a
journey check that its prompt really went through SEMOSS to the model and back.
Standard library only.
"""
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = os.environ.get("FAKE_LLM_MODEL", "fake-model")


def reply_for(messages):
    last = ""
    for m in messages or []:
        if m.get("role") == "user":
            content = m.get("content")
            if isinstance(content, list):
                content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
            last = content or ""
    return "FAKE-LLM: " + last.strip()[:200]


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        print("fake-llm:", fmt % args, flush=True)

    def do_GET(self):
        if self.path.rstrip("/") in ("/v1/models", "/models"):
            self._send(200, {"object": "list", "data": [{"id": MODEL, "object": "model", "owned_by": "e2e"}]})
        elif self.path.rstrip("/") in ("", "/health"):
            self._send(200, {"status": "UP"})
        else:
            self._send(404, {"error": {"message": "not found"}})

    def _stream(self, req, text):
        """The same reply as server-sent events, the way SEMOSS asks for it."""
        base = {"id": "chatcmpl-e2e", "object": "chat.completion.chunk",
                "created": int(time.time()), "model": req.get("model", MODEL)}
        chunks = [
            {**base, "choices": [{"index": 0, "finish_reason": None,
                                  "delta": {"role": "assistant", "content": text}}]},
            {**base, "choices": [{"index": 0, "finish_reason": "stop", "delta": {}}]},
        ]
        if (req.get("stream_options") or {}).get("include_usage"):
            chunks.append({**base, "choices": [],
                           "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        for chunk in chunks:
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.close_connection = True

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        try:
            req = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._send(400, {"error": {"message": "bad json"}})
            return
        if self.path.rstrip("/") not in ("/v1/chat/completions", "/chat/completions"):
            self._send(404, {"error": {"message": "not found"}})
            return
        text = reply_for(req.get("messages"))
        if req.get("stream"):
            self._stream(req, text)
            return
        self._send(200, {
            "id": "chatcmpl-e2e",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": req.get("model", MODEL),
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print(f"fake-llm listening on {port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
