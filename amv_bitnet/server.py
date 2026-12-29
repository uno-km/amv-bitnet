# Copyright (c) 2026 Uno Kim / AMEVA Foundation. All rights reserved.
# SPDX-License-Identifier: Apache-2.0 OR Commercial-License
"""Zero-dependency, OpenAI-compatible local HTTP server for amv-bitnet."""

import json
import logging
import math
import os
import queue
import select
import socket
import sys
import time
import urllib.parse
import uuid
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from typing import Any, Dict, Iterator, List, Optional

from amv_bitnet._serverkit import ServerKit, ServerOptions
from amv_bitnet.engine import BitNetEngine
from amv_bitnet.config import BitNetConfig

logger = logging.getLogger("amv_bitnet.server")

# The native engine has one context: one generation at a time, from its start to its end.
ENGINE_LOCK = threading.Lock()
# Set when the server ends: running generations stop at the next token, waiting ones do not start.
STOPPING = threading.Event()

# name: (type, lowest, highest)
SAMPLING = {
    "temperature": (float, 0.0, 5.0),
    "top_p": (float, 0.0, 1.0),
    "min_p": (float, 0.0, 1.0),
    "repeat_penalty": (float, 0.0, 10.0),
    "top_k": (int, 0, 1_000_000),
    "seed": (int, 0, 2**32 - 1),
}
MAX_TOKENS = 8192


# For the records: what a request does, and what programs ask for all the time.
_ACTIONS = {
    ("GET", "/v1/models"): "list the models",
    ("POST", "/v1/chat/completions"): "chat",
    ("POST", "/chat/completions"): "chat",
    ("POST", "/v1/completions"): "complete a text",
    ("POST", "/completions"): "complete a text",
}
_STATUS_POLLS = ("/health",)


class BadRequest(ValueError):
    """A request that cannot be answered; the text goes to the client."""


def _number(data: Dict[str, Any], name: str, kind: type, low: float, high: float):
    value = data[name]
    usable = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if not usable or (kind is int and value != int(value)) or not low <= value <= high:
        raise BadRequest(f"'{name}' must be {'a whole number' if kind is int else 'a number'} from {low:g} to {high:g}.")
    return kind(value)


def _generation_settings(data: Dict[str, Any]) -> Dict[str, Any]:
    settings = {name: _number(data, name, *limits) for name, limits in SAMPLING.items() if data.get(name) is not None}
    settings["max_tokens"] = 256 if data.get("max_tokens") is None else _number(data, "max_tokens", int, 1, MAX_TOKENS)
    settings["stop"] = _stop_texts(data)
    return settings


def _forget_soon(engine: BitNetEngine) -> None:
    """Prepare the engine for the next request after an answer, so that the next client need not wait for it."""
    def forget() -> None:
        with ENGINE_LOCK:
            if not STOPPING.is_set() and OpenAIHandler.engine is engine:
                try:
                    engine.forget()
                except Exception as exc:  # the next request tries again and gets the error
                    logger.error("[server] The engine could not be prepared for the next request: %s", exc)

    if hasattr(engine, "forget"):
        threading.Thread(target=forget, daemon=True).start()


def _stop_texts(data: Dict[str, Any]) -> List[str]:
    """The texts at which an answer ends: one string or up to four, as at OpenAI."""
    stop = data.get("stop")
    texts = [] if stop is None else [stop] if isinstance(stop, str) else stop
    if not isinstance(texts, list) or len(texts) > 4 or not all(isinstance(t, str) and 0 < len(t) <= 200 for t in texts):
        raise BadRequest("'stop' must be a text or a list of up to 4 texts, each with 1 to 200 characters.")
    return texts


class Answer:
    """The pieces of one generation, up to the first stop text, and why the answer ended."""

    def __init__(self, engine: BitNetEngine, prompt: str, settings: Dict[str, Any]) -> None:
        settings = dict(settings)
        self._stops = settings.pop("stop", [])
        self._limit = settings["max_tokens"]
        self._engine = engine
        self._pieces = engine.generate_stream(prompt, **settings)
        self.reason = "stop"
        self.tokens: Optional[int] = None  # of the answer, if the engine counts them

    def __iter__(self) -> Iterator[str]:
        held = ""  # text that may be the beginning of a stop text
        for piece in self._pieces:
            held += piece
            ends = [at for at in (held.find(s) for s in self._stops) if at >= 0]
            if ends:
                if min(ends):
                    yield held[:min(ends)]
                return
            keep = max((n for s in self._stops for n in range(1, min(len(s), len(held) + 1)) if held.endswith(s[:n])), default=0)
            if len(held) > keep:
                yield held[:len(held) - keep]
                held = held[len(held) - keep:]
        if held:
            yield held
        count = getattr(self._engine, "last_token_count", None)
        if isinstance(count, int):
            self.tokens = count
            self.reason = "length" if count >= self._limit else "stop"

    def close(self) -> None:
        if hasattr(self._pieces, "close"):
            self._pieces.close()  # ends the native call


def _text(value: Any, name: str) -> str:
    """Text of a message: a string, or the text parts of an OpenAI content list."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list) and all(isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str) for p in value):
        return "".join(p["text"] for p in value)
    raise BadRequest(f"'{name}' must be text.")


class OpenAIHandler(BaseHTTPRequestHandler):
    engine: Optional[BitNetEngine] = None
    MODEL_ID = "bitnet"  # run_server() sets the name of the loaded file
    MAX_REQUEST_SIZE = 10 * 1024 * 1024  # 10 MB Payload Guard
    timeout = 60  # seconds without a byte from the client; otherwise it holds its thread for ever

    def _allow_local_page(self) -> None:
        """Pages of this device may read the answers; other web sites may not use the engine of a visitor."""
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlsplit(origin).hostname in ("localhost", "127.0.0.1", "::1"):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def _set_headers(self, status=200, content_type="application/json", length: Optional[int] = None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self._allow_local_page()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    def _send_json(self, status: int, obj: Any) -> None:
        body = json.dumps(obj).encode("utf-8")
        self._set_headers(status, length=len(body))
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._set_headers(204)

    def do_GET(self):
        if self.path == "/health":
            self._send_json(200, {"status": "healthy", "service": "amv-bitnet"})
        elif self.path in ("/v1/models", "/models"):
            model = {"id": self.MODEL_ID, "object": "model", "created": int(time.time()), "owned_by": "uno-km"}
            self._send_json(200, {"object": "list", "data": [model]})
        else:
            self._send_json(404, {"error": "Not Found"})

    def do_POST(self):
        try:
            content_length = int(self.headers.get("Content-Length", 0))
        except (ValueError, TypeError):
            self._send_json_error(400, "[amv-bitnet ERROR] Invalid Content-Length header.", "invalid_request_error")
            return

        if content_length > self.MAX_REQUEST_SIZE:
            self._send_json_error(413, f"[amv-bitnet ERROR] Payload Too Large. Maximum allowed size is {self.MAX_REQUEST_SIZE} bytes.", "payload_too_large")
            return

        if content_length < 0:
            self._send_json_error(400, "[amv-bitnet ERROR] Content-Length cannot be negative.", "invalid_request_error")
            return

        try:
            body = self.rfile.read(content_length)
        except TimeoutError:
            self.close_connection = True
            return

        try:
            req_data = json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError):
            req_data = None
        if not isinstance(req_data, dict):
            self._send_json_error(400, "[amv-bitnet ERROR] Invalid JSON body: an object is required.", "invalid_request_error")
            return

        if self.path in ("/v1/chat/completions", "/chat/completions"):
            self._handle_chat_completions(req_data)
        elif self.path in ("/v1/completions", "/completions"):
            self._handle_completions(req_data)
        else:
            self._send_json(404, {"error": "Endpoint Not Found"})

    def _send_json_error(self, status_code: int, message: str, error_type: str = "invalid_request_error"):
        self.close_connection = True  # the rest of the request may be unread
        self._send_json(status_code, {"error": {"message": message, "type": error_type, "code": status_code}})

    def _handle_chat_completions(self, data):
        self._answer(data, self._chat_prompt, chat=True)

    def _handle_completions(self, data):
        self._answer(data, self._completion_prompt, chat=False)

    @staticmethod
    def _chat_prompt(data: Dict[str, Any]) -> str:
        messages = data.get("messages")
        if not messages or not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages):
            raise BadRequest("'messages' field is required and must be a non-empty array of message objects.")
        lines, has_content = [], False
        for message in messages:
            role = message.get("role", "user")
            if not isinstance(role, str):
                raise BadRequest("'role' must be text.")
            content = _text(message.get("content"), "content")
            has_content = has_content or bool(content.strip())
            lines.append(f"{role.capitalize()}: {content}")
        if not has_content:
            raise BadRequest("Messages cannot be all empty. Please provide valid message text.")
        return "\n".join([*lines, "Assistant: "])

    @staticmethod
    def _completion_prompt(data: Dict[str, Any]) -> str:
        prompt = _text(data.get("prompt"), "prompt")
        if not prompt.strip():
            raise BadRequest("'prompt' field cannot be empty. Please provide valid text input.")
        return prompt

    def _answer(self, data: Dict[str, Any], build_prompt, chat: bool) -> None:
        if not OpenAIHandler.engine:
            self._send_json_error(
                503,
                "[amv-bitnet ERROR] BitNet engine is not initialized.\n"
                "Please start the server with a valid model: amv-bitnet serve -m <model_path>\n"
                "Or download a model: amv-bitnet download bitnet-2b",
                "service_unavailable"
            )
            return
        try:
            prompt = build_prompt(data)
            settings = _generation_settings(data)
        except BadRequest as exc:
            self._send_json_error(400, f"[amv-bitnet ERROR] {exc}", "invalid_request_error")
            return

        head = {
            "id": f"{'chatcmpl' if chat else 'cmpl'}-{uuid.uuid4().hex[:12]}",
            "created": int(time.time()),
            "model": self.MODEL_ID,
        }
        try:
            if data.get("stream"):
                self._stream(prompt, settings, head, chat)
            else:
                self._whole(prompt, settings, head, chat)
        except (ConnectionError, TimeoutError) as exc:
            self.close_connection = True
            logger.debug("[server] Client went away: %s", exc)

    def _client_is_gone(self) -> bool:
        """Whether the client has closed its connection, so that nobody waits for the answer."""
        try:
            readable, _, _ = select.select([self.connection], [], [], 0)
            return bool(readable) and self.connection.recv(1, socket.MSG_PEEK) == b""
        except (OSError, ValueError):
            return True

    def _whole(self, prompt: str, settings: Dict[str, Any], head: Dict[str, Any], chat: bool) -> None:
        engine = OpenAIHandler.engine
        try:
            with ENGINE_LOCK:
                parts, answer = [], Answer(engine, prompt, settings)
                try:
                    for piece in answer:
                        if STOPPING.is_set() or self._client_is_gone():
                            raise ConnectionAbortedError("the client is gone or the server is shutting down")
                        parts.append(piece)
                finally:
                    answer.close()
                text = "".join(parts)
                usage = [engine.count_tokens(prompt), engine.count_tokens(text) if answer.tokens is None else answer.tokens]
            _forget_soon(engine)
        except ConnectionError:
            raise
        except ValueError as exc:  # for example a prompt that is longer than the context
            self._send_json_error(400, f"[amv-bitnet ERROR] {exc}", "invalid_request_error")
            return
        except Exception as exc:
            logger.error("[server] Inference failed: %s", exc)
            self._send_json_error(500, f"[amv-bitnet ERROR] Inference execution failed: {exc}", "internal_error")
            return
        tokens = {"prompt_tokens": usage[0], "completion_tokens": usage[1], "total_tokens": sum(usage)}
        if chat:
            choice = {"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": answer.reason}
            self._send_json(200, {**head, "object": "chat.completion", "choices": [choice], "usage": tokens})
        else:
            choice = {"text": text, "index": 0, "finish_reason": answer.reason}
            self._send_json(200, {**head, "object": "text_completion", "choices": [choice], "usage": tokens})

    def _stream(self, prompt: str, settings: Dict[str, Any], head: Dict[str, Any], chat: bool) -> None:
        """Server-sent events. The first piece is awaited, so an early failure is an ordinary error."""
        def event(text: Optional[str], reason: Optional[str] = None) -> bytes:
            if chat:
                choice = {"index": 0, "delta": {} if text is None else {"content": text}, "finish_reason": reason}
            else:
                choice = {"text": text or "", "index": 0, "finish_reason": reason}
            obj = {**head, "object": "chat.completion.chunk" if chat else "text_completion", "choices": [choice]}
            return f"data: {json.dumps(obj)}\n\n".encode("utf-8")

        started = False
        pieces = self._pieces(prompt, settings)
        try:
            for piece in pieces:
                if not started:
                    started = True
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self._allow_local_page()
                    self.end_headers()
                    self.close_connection = True
                self.wfile.write(event(piece) if isinstance(piece, str) else event(None, piece.reason) + b"data: [DONE]\n\n")
                self.wfile.flush()
        except (ConnectionError, TimeoutError):
            raise
        except Exception as exc:
            wrong_request = isinstance(exc, ValueError)
            status, kind = (400, "invalid_request_error") if wrong_request else (500, "internal_error")
            if not wrong_request:
                logger.error("[server] Inference failed: %s", exc)
            if not started:
                self._send_json_error(status, f"[amv-bitnet ERROR] Inference execution failed: {exc}", kind)
            else:
                error = {"error": {"message": str(exc), "type": kind, "code": status}}
                self.wfile.write(f"data: {json.dumps(error)}\n\n".encode("utf-8"))
                self.wfile.flush()
        finally:
            pieces.close()

    @staticmethod
    def _pieces(prompt: str, settings: Dict[str, Any]) -> Iterator[Any]:
        """The text pieces of one generation, then the Answer itself as the mark of a complete one.

        A thread of its own reads the engine and holds the lock until the engine is done, so a slow or
        vanished client delays nobody longer than its generation takes.
        """
        output: "queue.Queue[Any]" = queue.Queue()  # bounded by max_tokens
        cancelled = threading.Event()

        def produce() -> None:
            end: Any = None
            try:
                with ENGINE_LOCK:
                    if cancelled.is_set() or STOPPING.is_set():
                        raise ConnectionAbortedError("the server is shutting down")
                    generation = Answer(OpenAIHandler.engine, prompt, settings)
                    try:
                        for piece in generation:
                            if cancelled.is_set() or STOPPING.is_set():
                                raise ConnectionAbortedError("the server is shutting down")
                            if piece:
                                output.put(piece)
                        end = generation
                    finally:
                        generation.close()  # ends the native call before the lock is free
            except Exception as exc:
                end = exc
            finally:
                output.put(end)
            if isinstance(end, Answer):
                _forget_soon(end._engine)

        threading.Thread(target=produce, daemon=True).start()
        try:
            while True:
                item = output.get()
                if isinstance(item, Exception):
                    raise item
                yield item
                if isinstance(item, Answer):
                    return
        finally:
            cancelled.set()


class BitNetServer(ThreadingHTTPServer):
    request_queue_size = 128  # the default of 5 drops connections when many clients come at once
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError)):
            logger.debug("[server] Connection of %s ended: %s", client_address, exc)
        else:
            logger.error("[server] Request of %s failed", client_address, exc_info=exc)


def run_server(
    host: str = "127.0.0.1",
    port: int = 8080,
    model_path: str = "",
    device: str = "auto",
    n_threads: int = 4,
    n_ctx: int = 2048,
    n_batch: int = 512,
    n_ubatch: int = 512,
    n_gpu_layers: int = 0,
    flash_attn: bool = False,
    verbose: bool = False,
    options: Optional[ServerOptions] = None,
    **kwargs,
):
    """Start standalone OpenAI-compatible local API server with multi-threaded request support.

    ``options``: who may connect, records and connectors. Without them the server keeps no records.
    """
    config = BitNetConfig(
        model_path=model_path,
        device=device,
        n_threads=n_threads,
        n_ctx=n_ctx,
        n_batch=n_batch,
        n_ubatch=n_ubatch,
        n_gpu_layers=n_gpu_layers,
        flash_attn=flash_attn,
        verbose=verbose,
    )
    kit = ServerKit("amv-bitnet", options, _ACTIONS, _STATUS_POLLS, open_paths=("/health",)) if options is not None else None
    httpd = BitNetServer((host, port), kit.attach(OpenAIHandler) if kit else OpenAIHandler)  # first: a port in use should not cost a model load
    try:
        engine = BitNetEngine(config)
    except BaseException:
        httpd.server_close()
        raise
    OpenAIHandler.engine = engine
    OpenAIHandler.MODEL_ID = os.path.splitext(os.path.basename(config.model_path))[0] or "bitnet"

    print("=========================================================")
    print(f"  amv-bitnet OpenAI API Server running on {host}:{port}")
    print(f"  Backend: {config.device} (layers: {config.n_gpu_layers}) | Threads: {config.n_threads} | Context: {config.n_ctx}")
    print("  Requests are answered one after the other: the engine has one context.")
    print("  Endpoints:")
    print(f"    - Health: http://{host}:{port}/health")
    print(f"    - Models: http://{host}:{port}/v1/models")
    print(f"    - Chat:   http://{host}:{port}/v1/chat/completions")
    if kit:
        for line in kit.banner(host, httpd.server_address[1], page="/v1/models"):
            print(f"  {line}")
    elif host not in ("127.0.0.1", "::1", "localhost"):
        print("  There is no login: everyone on this network can use this server.")
    print("=========================================================")

    STOPPING.clear()
    try:
        if kit:
            kit.start(host, httpd.server_address[1])
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[amv-bitnet] Shutting down server...")
    finally:
        STOPPING.set()
        httpd.server_close()
        if kit:
            kit.close()
        with ENGINE_LOCK:  # a running generation still uses the context
            OpenAIHandler.engine = None
            engine.close()

