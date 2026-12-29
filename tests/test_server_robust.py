# Copyright (c) 2026 Uno Kim / AMEVA Foundation. All rights reserved.
# SPDX-License-Identifier: Apache-2.0 OR Commercial-License
"""Server, engine wrapper and download with a simulated native library."""
import hashlib
import http.client
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock

import pytest

from amv_bitnet import bytesymbols, cli, downloader
from amv_bitnet.config import BitNetConfig
from amv_bitnet.engine import BitNetEngine
from amv_bitnet.server import BitNetServer, OpenAIHandler


class Native:
    """What the engine library does: calls back per token and returns the number of tokens."""

    symbols = True  # the released library knows only the byte symbols of its vocabulary

    def tokenize(self, ctx, text, buf, size):
        known = set(bytesymbols._BYTE) if self.symbols else set(text.decode())
        for index, char in enumerate(text.decode()):
            buf[index] = ord(char) if ord(char) < 128 or char in known else ord("!")
        return len(text.decode())

    def piece(self, ctx, token, buf, size):
        buf.value = chr(token).encode()
        return len(buf.value)

    def __init__(self):
        self.prompts = []
        self.pieces, self.result, self.running, self.overlaps, self.temperatures = [b"a", b"b"], None, 0, 0, []

    def generate(self, ctx, prompt, max_new, callback, user_data):
        self.running += 1
        self.prompts.append(prompt.decode())
        self.overlaps += self.running > 1
        try:
            for index, piece in enumerate(self.pieces):
                time.sleep(0.005)
                if not callback(piece, index, user_data):
                    break
            return len(self.pieces) if self.result is None else self.result
        finally:
            self.running -= 1


@pytest.fixture
def native(tmp_path, monkeypatch):
    monkeypatch.setattr(BitNetEngine, "_load_native_library", lambda self: None)  # also where a real library is installed
    model = tmp_path / "tiny-model.gguf"
    model.write_bytes(b"GGUF" + b"\0" * 64)
    engine, native = BitNetEngine(BitNetConfig(model_path=str(model))), Native()
    engine._lib, engine._ctx = MagicMock(), 1
    engine._lib.bitnet_generate_stream.side_effect = native.generate
    engine._lib.bitnet_tokenize.side_effect = native.tokenize
    engine._lib.bitnet_token_to_str.side_effect = native.piece
    engine._lib.bitnet_set_params.side_effect = lambda ctx, ref: native.temperatures.append(round(ref._obj.temperature, 3))
    native.engine = engine
    return native


@pytest.fixture
def server(native, monkeypatch):
    monkeypatch.setattr(OpenAIHandler, "engine", native.engine)
    monkeypatch.setattr(OpenAIHandler, "log_message", lambda *a: None)
    httpd = BitNetServer(("127.0.0.1", 0), OpenAIHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def ask(port, body, path="/v1/completions", **headers):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    connection.request("POST", path, body if isinstance(body, (str, bytes)) else json.dumps(body), headers)
    response = connection.getresponse()
    text = response.read().decode()
    connection.close()
    return response, text


@pytest.mark.parametrize("extra", [
    {"temperature": "hot"}, {"temperature": True}, {"temperature": -1}, {"top_k": 1.5}, {"top_p": 2}, {"seed": -1},
    {"max_tokens": 0}, {"max_tokens": -5}, {"max_tokens": 10**9}, {"max_tokens": "many"}, {"min_p": [1]},
])
def test_a_bad_value_is_refused_and_does_not_stay(server, native, extra):
    assert ask(server, {"prompt": "a", **extra})[0].status == 400
    assert ask(server, '{"prompt": "a", "temperature": NaN}')[0].status == 400
    assert ask(server, {"prompt": "a", "temperature": 0.1})[0].status == 200
    response, text = ask(server, {"prompt": "a"})
    assert response.status == 200 and json.loads(text)["choices"][0]["text"] == "ab"
    assert native.temperatures == [0.1, 0.7]


@pytest.mark.parametrize("body", ["[]", "3", "{", "[" * 100000, b"\xff", {"messages": ["x"]}, {"messages": [{"content": 5}]}, {"messages": [{"role": 1, "content": "x"}]}])
def test_unusable_bodies_get_status_400(server, body):
    assert ask(server, body, "/v1/chat/completions")[0].status == 400


@pytest.mark.parametrize("path,body", [
    ("/v1/completions", {"prompt": "a"}), ("/v1/chat/completions", {"messages": [{"role": "user", "content": "a"}]}),
])
def test_an_engine_failure_is_never_a_complete_answer(server, native, path, body):
    native.result = -3
    response, text = ask(server, {**body, "stream": True}, path)
    assert "code -3" in text and "[DONE]" not in text
    assert ask(server, body, path)[0].status == 500
    native.pieces = []
    assert ask(server, {**body, "stream": True}, path)[0].status == 500


def test_generations_never_overlap(server, native):
    answers = []
    threads = [threading.Thread(target=lambda n=n: answers.append(ask(server, {"prompt": "a", "stream": n % 2 == 0})[1])) for n in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert len(answers) == 12 and native.overlaps == 0


def test_only_pages_of_this_device_may_read_answers(server):
    assert ask(server, {"prompt": "a"}, Origin="https://evil.example")[0].getheader("Access-Control-Allow-Origin") is None
    assert ask(server, {"prompt": "a"}, Origin="http://localhost:3000")[0].getheader("Access-Control-Allow-Origin") == "http://localhost:3000"


@pytest.mark.parametrize("symbols", [True, False])
@pytest.mark.parametrize("text", ["안녕 세계", "café “x” – y\n", "plain", "😀"])
def test_text_of_all_languages_reaches_the_model_and_comes_back(native, symbols, text):
    native.symbols = symbols  # False: a library that handles text itself
    form = bytesymbols.to_symbols(text) if symbols else text
    raw = form.encode()
    native.pieces = [raw[i:i + 1] for i in range(len(raw))]  # every character split over several pieces
    assert native.engine.generate(text) == text
    assert native.prompts == [form]
    assert native.engine.detokenize(native.engine.tokenize(text)) == text


def test_long_prompts_and_unknown_settings(native):
    native.pieces = [b"a"]
    native.engine.config.n_ctx = 3
    with pytest.raises(ValueError, match="context holds 3"):
        native.engine.generate("one two three four")
    with pytest.raises(ValueError, match="at least 1"):
        native.engine.generate("a", max_tokens=0)
    with pytest.raises(TypeError, match="temprature"):
        native.engine.generate("a", temprature=1)


def test_the_install_command_starts(monkeypatch):
    from amv_bitnet import installer
    calls = []
    monkeypatch.setattr(installer, "install_prebuilt_library", lambda *a, **k: calls.append(1) or True)
    monkeypatch.setattr("sys.argv", ["amv-bitnet", "install"])
    try:
        cli.main()
    except SystemExit as stop:
        assert stop.code in (0, None)
    assert calls


@pytest.fixture
def remote(monkeypatch, tmp_path):
    """A model server that can cut the connection or send other content."""
    content = b"GGUF" + bytes(range(256)) * 40

    class Handler(BaseHTTPRequestHandler):
        cut, other = 0, False

        def do_GET(self):
            start = int(re.findall(r"\d+", self.headers.get("Range", "0"))[0])
            data = (b"XXXX" + content[4:] if Handler.other else content)[start:]
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data[:Handler.cut or None])

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setitem(downloader.AVAILABLE_MODELS, "test", {
        "file": "test.gguf", "url": f"http://127.0.0.1:{httpd.server_address[1]}/x", "description": "test",
        "size_bytes": len(content), "sha256": hashlib.sha256(content).hexdigest(),
    })
    Handler.content = content
    yield Handler
    httpd.shutdown()
    httpd.server_close()


def test_a_cut_off_download_is_continued_and_never_counts(remote, tmp_path):
    remote.cut = 3000
    with pytest.raises(RuntimeError, match="E005"):
        downloader.download_model("test", tmp_path)
    assert not (tmp_path / "test.gguf").exists()
    remote.cut = 0
    assert downloader.download_model("test", tmp_path).read_bytes() == remote.content
    (tmp_path / "test.gguf").write_bytes(remote.content[:5000])  # a file cut off by an older version
    assert downloader.download_model("test", tmp_path).read_bytes() == remote.content


def test_wrong_content_is_removed_and_two_downloads_do_not_mix(remote, tmp_path):
    remote.other = True
    with pytest.raises(RuntimeError, match="checksum"):
        downloader.download_model("test", tmp_path)
    assert list(tmp_path.glob("*.gguf*")) == [p for p in tmp_path.glob("*.lock")]
    with downloader._download_lock(tmp_path / "test.gguf.part"):
        with pytest.raises(RuntimeError, match="Another download"):
            downloader.download_model("test", tmp_path)


def test_a_vanished_client_and_the_end_of_the_server_stop_the_engine(server, native, monkeypatch):
    import socket

    from amv_bitnet import server as module
    native.pieces = [b"x"] * 2000  # about ten seconds
    body = b'{"prompt": "a"}'
    client = socket.create_connection(("127.0.0.1", server))
    client.sendall(b"POST /v1/completions HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
    time.sleep(0.5)
    assert native.running == 1
    client.close()
    waiting = time.monotonic()
    while native.running and time.monotonic() - waiting < 8:
        time.sleep(0.05)
    assert time.monotonic() - waiting < 3
    threading.Thread(target=ask, args=(server, {"prompt": "a", "stream": True}), daemon=True).start()
    time.sleep(0.5)
    assert native.running == 1
    monkeypatch.setattr(module, "STOPPING", threading.Event())
    module.STOPPING.set()
    waiting = time.monotonic()
    while native.running and time.monotonic() - waiting < 8:
        time.sleep(0.05)
    assert time.monotonic() - waiting < 3


def test_ctrl_c_is_a_message(monkeypatch, capsys):
    def interrupted():
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_main_impl", interrupted)
    with pytest.raises(SystemExit) as stop:
        cli.main()
    assert stop.value.code == 130 and "Interrupted" in capsys.readouterr().err


def test_access_options_reach_the_server(native, monkeypatch, tmp_path, capsys):
    from amv_bitnet import server as module
    from amv_bitnet._serverkit import ServerKit, ServerOptions

    monkeypatch.setattr(OpenAIHandler, "engine", native.engine)
    kit = ServerKit("amv-bitnet", ServerOptions(api_key="secret", log_dir=str(tmp_path)), module._ACTIONS, module._STATUS_POLLS, ("/health",))
    httpd = BitNetServer(("127.0.0.1", 0), kit.attach(OpenAIHandler))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        port = httpd.server_address[1]
        assert ask(port, {"prompt": "a"})[0].status == 401
        response, text = ask(port, {"prompt": "a", "max_tokens": 3}, Authorization="Bearer secret")
        assert response.status == 200 and "choices" in json.loads(text)
        threading.Event().wait(0.2)
        assert "complete a text" in capsys.readouterr().out
        assert "complete a text" in next(tmp_path.glob("access-*.jsonl")).read_text(encoding="utf-8")
    finally:
        httpd.shutdown()
        httpd.server_close()
        kit.close()
