import asyncio
import json
import stat
import sys
import threading
import types

import pytest
from aiohttp import web

import scva.config as scva_config


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """Never touch the real ~/.scva/config.json, and ignore API keys in the environment."""
    monkeypatch.setattr(scva_config, "CONFIG_DIR", tmp_path / "scva-home")
    monkeypatch.setattr(scva_config, "CONFIG_FILE", tmp_path / "scva-home" / "config.json")
    for var in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY",
                "MOONSHOT_API_KEY", "OPENROUTER_API_KEY", "NANOGPT_API_KEY", "ZHIPU_API_KEY",
                "SCVA_CLAUDE_CODE_ARGS"):
        monkeypatch.delenv(var, raising=False)


SUPPORTED = {"label": "FULLY_SUPPORTED", "evidence_quote": "q", "explanation": "because"}


class FakeServer:
    """A tiny local HTTP server that stands in for model APIs."""

    def __init__(self):
        self.requests = []
        self.hits = 0
        self.status = 200
        self.reply = None  # callable(path, body) -> dict
        self.delay = 0.0
        self.url = ""
        self._loop = None
        self._runner = None

    async def _handle(self, request: web.Request):
        self.hits += 1
        body = await request.json() if request.can_read_body else {}
        self.requests.append({"path": request.path, "headers": dict(request.headers), "body": body})
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.status != 200:
            return web.Response(status=self.status, text="boom: bad key sk-secret")
        return web.json_response(self.reply(request.path, body))

    def start(self):
        ready = threading.Event()

        def run():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            app = web.Application()
            app.router.add_route("*", "/{tail:.*}", self._handle)
            self._runner = web.AppRunner(app)
            self._loop.run_until_complete(self._runner.setup())
            site = web.TCPSite(self._runner, "127.0.0.1", 0)
            self._loop.run_until_complete(site.start())
            port = site._server.sockets[0].getsockname()[1]
            self.url = f"http://127.0.0.1:{port}"
            ready.set()
            self._loop.run_forever()

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        ready.wait(5)

    def stop(self):
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)


@pytest.fixture
def server():
    s = FakeServer()
    s.start()
    yield s
    s.stop()


@pytest.fixture
def fake_claude(tmp_path):
    """A stand-in `claude` executable. Records argv/stdin/cwd, prints `claude -p --output-format json` output."""
    log = tmp_path / "claude-calls"  # one file per call: concurrent appends lose lines on Windows
    log.mkdir()
    script = tmp_path / "claude"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys, time\n"
        "stdin = sys.stdin.read()\n"
        f"open(os.path.join({str(log)!r}, f'{{time.time_ns():020d}}-{{os.getpid()}}.json'), 'w').write("
        "json.dumps({'argv': sys.argv[1:], 'stdin': stdin, 'cwd': os.getcwd()}))\n"
        "mode = os.environ.get('FAKE_CLAUDE_MODE', 'ok')\n"
        "if mode == 'fail':\n"
        "    sys.stderr.write('not logged in'); sys.exit(1)\n"
        "if mode == 'is_error':\n"
        "    print(json.dumps({'type': 'result', 'is_error': True, 'result': 'Credit balance too low'})); sys.exit(0)\n"
        "answer = {'result': {'label': 'PARTIALLY_SUPPORTED', 'evidence_quote': 'x', 'explanation': 'ok'}, 'confidence': 0.8}\n"
        "text = 'Here you go:\\n```json\\n' + json.dumps(answer) + '\\n```'\n"
        "print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'result': text}))\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    if sys.platform == "win32":
        # Windows ignores shebangs and extensionless files, so without this shim the tests would
        # fall through to a real `claude` further down PATH.
        shim = tmp_path / "claude.cmd"
        shim.write_text(f'@"{sys.executable}" "{script}" %*\n')
        script = shim

    def calls():
        return [json.loads(f.read_text()) for f in sorted(log.iterdir())]

    return types.SimpleNamespace(parent=script.parent, path=script, calls=calls)
