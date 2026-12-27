#!/usr/bin/env python3
"""A pass-through in front of llama-server that records each request.

The harnesses all say something different about context (MyAgent estimates the
window it used, OpenClaw reports a usage object, OpenJarvis only a profile
table), and comparing estimates from three sources is comparing three things.
The server knows two things, and neither alone answers "how much context":
`timings.prompt_n` / `usage.prompt_tokens` are the tokens it EVALUATED, which
is 26 for a 4,000-token prompt whose prefix is cached; the size of the prompt
comes from tokenizing the request (`/tokenize`) with the model's own
tokenizer. This records both, for every harness the same way, one JSON line
per request.

The response is buffered before it is handed back: the content and the order
of the SSE chunks are kept, the arrival timing is not. For a benchmark that
measures tokens and turn counts that is the right trade, and it is declared in
the README.

    proxy.py --port 8081 --upstream 127.0.0.1:8080 --log results/context.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM = ("127.0.0.1", 8080)
LOG_PATH = "context.jsonl"
CALLS_PATH = ""
#: How much of a call's arguments and of its result is kept.
PREVIEW = 300


def _numbers(chunk: dict) -> tuple:
    """(prompt, completion) the server reported in one JSON chunk, or (None,
    None): llama.cpp's timings first, then the OpenAI usage object."""
    timings = chunk.get("timings") or {}
    if timings.get("prompt_n") is not None:
        return timings.get("prompt_n"), timings.get("predicted_n")
    usage = chunk.get("usage") or {}
    if usage.get("prompt_tokens") is not None:
        return usage.get("prompt_tokens"), usage.get("completion_tokens")
    return None, None


def _text(content) -> str:
    """A tool result as text: a string, or the text parts of a list."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text") or "" for part in content
                       if isinstance(part, dict) and part.get("type") == "text")
    return ""


def _reply_calls(data: bytes) -> list[dict]:
    """The tool calls in an answer: assembled from the SSE deltas, or read
    from a plain JSON body."""
    chunks = []
    for line in data.splitlines():
        payload = line[len(b"data: "):].strip() if line.startswith(b"data: ") else b""
        if payload and payload != b"[DONE]":
            try:
                chunks.append(json.loads(payload))
            except ValueError:
                pass
    if not chunks:
        try:
            choice = (json.loads(data).get("choices") or [{}])[0]
        except (ValueError, AttributeError, IndexError):
            return []
        return (choice.get("message") or {}).get("tool_calls") or []
    calls: dict[int, dict] = {}
    for chunk in chunks:
        for choice in chunk.get("choices") or []:
            for delta in (choice.get("delta") or {}).get("tool_calls") or []:
                call = calls.setdefault(delta.get("index", 0),
                                        {"id": None, "function": {"name": "", "arguments": ""}})
                call["id"] = delta.get("id") or call["id"]
                function = delta.get("function") or {}
                call["function"]["name"] += function.get("name") or ""
                call["function"]["arguments"] += function.get("arguments") or ""
    return [calls[index] for index in sorted(calls)]


def _calls(request: dict, data: bytes | None) -> list[dict]:
    """Every tool call a request shows, with the start of its result: those
    in its messages, then those in the answer, which have none yet. Read the
    same way for every harness, since all three speak the OpenAI chat format;
    a harness that trims its history shows only what it kept."""
    messages = [m for m in request.get("messages") or [] if isinstance(m, dict)]
    results = {m.get("tool_call_id"): _text(m.get("content"))
               for m in messages if m.get("role") == "tool"}
    asked = [call for m in messages for call in m.get("tool_calls") or []]
    out = []
    for call in asked + (_reply_calls(data) if data else []):
        function = call.get("function") or {}
        arguments = function.get("arguments")
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments)
        result = results.get(call.get("id"))
        out.append({"tool": function.get("name"), "arguments": arguments[:PREVIEW],
                    "result_preview": None if result is None else result[:PREVIEW]})
    return out


def _prompt_text(request: dict) -> str:
    """What the model is asked, as text: every message, the tool schemas, the
    response format. Without the chat template, which adds a few dozen tokens
    of its own (declared in the README)."""
    parts: list[str] = []
    for message in request.get("messages") or []:
        content = message.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    parts.append(part.get("text") or "")
        for call in message.get("tool_calls") or []:
            parts.append(json.dumps((call.get("function") or {}).get("arguments") or ""))
    if request.get("tools"):
        parts.append(json.dumps(request["tools"]))
    if request.get("response_format"):
        parts.append(json.dumps(request["response_format"]))
    return "\n".join(parts)


_TOKEN_CACHE: dict[str, int] = {}


def _request_tokens(request: dict) -> int | None:
    """The size of the whole prompt, in the model's own tokens. The server's
    prompt_n counts what it EVALUATES: with the prefix cache warm, a 4,000-token
    prompt can report 26 (seen 2026-12-25), so it is not the context used."""
    text = _prompt_text(request)
    if not text:
        return None
    key = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()
    if key in _TOKEN_CACHE:
        return _TOKEN_CACHE[key]
    body = json.dumps({"content": text, "model": request.get("model")}).encode()
    try:
        conn = http.client.HTTPConnection(*UPSTREAM, timeout=30)
        conn.request("POST", "/tokenize", body=body,
                     headers={"Content-Type": "application/json"})
        answer = json.loads(conn.getresponse().read())
        count = len(answer.get("tokens") or [])
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        conn.close()
    _TOKEN_CACHE[key] = count
    return count


def _measure(data: bytes) -> tuple:
    """The prompt and completion sizes of a whole response (plain JSON or the
    concatenation of its SSE chunks)."""
    for line in reversed(data.splitlines()):
        if not line.startswith(b"data: "):
            continue
        payload = line[len(b"data: "):].strip()
        if payload in (b"[DONE]", b""):
            continue
        try:
            chunk = json.loads(payload)
        except ValueError:
            continue
        prompt, completion = _numbers(chunk)
        if prompt is not None:
            return prompt, completion
    try:
        return _numbers(json.loads(data))
    except ValueError:
        return None, None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _forward(self, method: str) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        headers = {key: value for key, value in self.headers.items()
                   if key.lower() not in ("host", "content-length", "connection")}
        conn = http.client.HTTPConnection(*UPSTREAM, timeout=900)
        try:
            conn.request(method, self.path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
        except (OSError, http.client.HTTPException) as error:
            self._record(method, self.path, body, None, str(error))
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        finally:
            conn.close()
        # Recorded BEFORE the answer goes back: written after it, the line of a
        # turn's last request sometimes landed once run.py had already taken
        # the turn's slice of the log, and was counted in the next turn
        # (2026-12-26, seen as a "first prompt" that varied between repetitions).
        self._record(method, self.path, body, data, "")
        self.send_response(resp.status)
        for key, value in resp.getheaders():
            if key.lower() in ("transfer-encoding", "content-length", "connection"):
                continue
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _record(self, method: str, path: str, body: bytes, data: bytes | None,
                error: str) -> None:
        if "/chat/completions" not in path and "/completions" not in path:
            return
        # It runs before the answer is sent: a failure here must cost a log
        # line, never the harness its answer.
        try:
            self._write_record(method, path, body, data, error)
        except Exception as failure:  # noqa: BLE001
            print(f"proxy: request not recorded: {failure}", file=sys.stderr, flush=True)

    def _write_record(self, method: str, path: str, body: bytes, data: bytes | None,
                      error: str) -> None:
        prompt, completion = _measure(data) if data else (None, None)
        try:
            request = json.loads(body)
        except ValueError:
            request = {}
        if not isinstance(request, dict):
            request = {}
        record = {
            "t": round(time.time(), 3), "method": method, "path": path,
            "model": request.get("model"), "stream": bool(request.get("stream")),
            "body_bytes": len(body), "prompt_tokens": prompt,
            "completion_tokens": completion, "estimate": len(body) // 4,
            "request_tokens": _request_tokens(request), "error": error,
            # What the harness asked for, when it asked at all: a request that
            # omits these takes llama-server's, and the benchmark pins those
            # at the server (see run.py SERVER_SAMPLING) so the omission no
            # longer means a different sampler per harness.
            "temperature": request.get("temperature"),
            "repeat_penalty": request.get("repeat_penalty"),
            "repeat_last_n": request.get("repeat_last_n"),
        }
        with open(LOG_PATH, "a") as log:
            log.write(json.dumps(record) + "\n")
        # One line per request in a file of its own, the calls so far: the
        # runner keeps those of a turn's last request. Apart from the context
        # log, which is published per request and would grow with the square
        # of a turn's length.
        if CALLS_PATH:
            with open(CALLS_PATH, "a") as log:
                log.write(json.dumps({"calls": _calls(request, data)}) + "\n")

    do_POST = lambda self: self._forward("POST")            # noqa: E731
    do_GET = lambda self: self._forward("GET")              # noqa: E731


def main() -> int:
    global UPSTREAM, LOG_PATH, CALLS_PATH
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--upstream", default="127.0.0.1:8080")
    parser.add_argument("--log", default="context.jsonl")
    parser.add_argument("--calls", default="",
                        help="also write each request's tool calls here")
    args = parser.parse_args()
    host, port = args.upstream.rsplit(":", 1)
    UPSTREAM, LOG_PATH, CALLS_PATH = (host, int(port)), args.log, args.calls
    open(LOG_PATH, "a").close()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"proxy 127.0.0.1:{args.port} -> {args.upstream}, log {args.log}",
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
