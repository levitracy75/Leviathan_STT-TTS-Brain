"""No microphone, speaker, key or model needed."""
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import leviathan_brain
from cohost import CoHost, GameWatcher
from config import load_settings
from leviathan_brain import PERSONAS, LeviathanBrain, Reply, get_persona
from overlay.server import start_overlay_server
from tts.elevenlabs import ElevenLabsConfig

OUT = {"event": "Harbor Rats eliminated", "event_id": "e1"}
OUT_2 = {"event": "Neon Otters eliminated", "event_id": "e2"}
WIN = {"event": "match over", "event_id": "e3", "winner": {"name": "Salt Wizards", "reason": "last team standing"}}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # so a developer's own .env is not read
    for name in ("LLM_PROVIDER", "OLLAMA_URL", "OPENAI_API_KEY", "COHOST_PERSONA", "OVERLAY_ALLOWED_ORIGINS"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def state(tmp_path):
    return tmp_path / "overlay" / "state.json"


def make(state, **kwargs):
    kwargs.setdefault("speaker", lambda text: None)
    return CoHost(LeviathanBrain(provider="demo"), state, linger=0, **kwargs)


def mode(state):
    return json.loads(state.read_text())["mode"]


@pytest.fixture
def fake_api(monkeypatch):
    """A local stand-in for Ollama and OpenAI that records requests."""
    seen = []
    reply = {"response": "from ollama", "choices": [{"message": {"content": "from openai"}}]}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers.get("Authorization"), body))
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("OLLAMA_URL", url)
    monkeypatch.setattr(leviathan_brain, "OPENAI_CHAT_URL", url + "/chat")
    yield seen
    server.shutdown()


# Replies

@pytest.mark.parametrize("key", PERSONAS)
def test_every_persona_keeps_event_names_and_leaves_no_blanks(key):
    brain, persona = LeviathanBrain(provider="demo"), get_persona(key)
    both = brain.announce([OUT, OUT_2, WIN], persona)
    assert both.source == "canned"
    assert all(name in both.text for name in ("Harbor Rats and Neon Otters", "Salt Wizards", "Last team standing."))
    no_reason = brain.announce([{"event": "x", "winner": {"name": "Ada"}}], persona).text
    assert "{" not in both.text + no_reason and "  " not in no_reason


def test_ollama_and_openai_get_the_persona_prompt(fake_api, monkeypatch):
    marlow = get_persona("marlow")
    assert LeviathanBrain(provider="ollama").reply("hi", marlow, "a game") == Reply("from ollama", "ollama")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    assert LeviathanBrain(provider="openai").reply("hi", marlow) == Reply("from openai", "openai")
    (path, _, ollama), (_, auth, openai) = fake_api
    assert path == "/api/generate" and "Marlow" in ollama["system"] and "Context: a game" in ollama["prompt"]
    assert auth == "Bearer test-key" and "Marlow" in openai["messages"][0]["content"]


@pytest.mark.parametrize("provider", ["openai", "ollama"])
def test_a_failed_model_falls_back_and_says_so(provider, monkeypatch):
    monkeypatch.setenv("OLLAMA_URL", "http://127.0.0.1:9")
    assert LeviathanBrain(provider=provider).reply("hello", get_persona("fizz")).source == "canned"


def test_unknown_names_are_refused():
    with pytest.raises(ValueError, match="Choose from"):
        get_persona("nobody")
    with pytest.raises(ValueError, match="Choose from"):
        LeviathanBrain(provider="nope")


# Turns

def test_a_turn_thinks_speaks_and_clears(state):
    seen = []
    cohost = make(state, speaker=lambda text: seen.append((mode(state), text)))
    reply = cohost.say("hello")
    assert seen == [("speak", reply.text)]
    assert mode(state) == "clear"


def test_speech_failure_does_not_end_the_show(state, monkeypatch):
    monkeypatch.setattr("cohost.reading_pause", lambda text: None)

    def broken(text):
        raise RuntimeError("no audio device")

    cohost = make(state, speaker=broken)
    cohost.say("one")
    assert mode(state) == "clear" and cohost.say("two").text


def test_busy_cohost_refuses_a_second_line_and_a_swap(state):
    release = threading.Event()
    cohost = make(state, speaker=lambda text: release.wait(5))
    assert cohost.say_in_background("one")
    assert not cohost.say_in_background("two")
    assert not cohost.set_persona("fizz")
    release.set()
    deadline = time.time() + 5
    while not cohost.set_persona("fizz") and time.time() < deadline:
        time.sleep(0.01)
    assert cohost.persona.key == "fizz"


def test_watcher_announces_new_events_once(state):
    cohost, log = make(state), state.parent / "gamestate.log"
    log.write_text(json.dumps(OUT) + "\n")
    watcher = GameWatcher(cohost, log)
    assert watcher.check() == []
    with log.open("a") as f:
        f.write("not json\n" + json.dumps(OUT_2) + "\n" + json.dumps(WIN) + "\n")
    assert watcher.check() == [OUT_2, WIN]
    assert watcher.check() == []
    assert len(cohost.history) == 1


# Server

@pytest.fixture
def web(state):
    cohost = make(state)
    server = start_overlay_server(state, port=0, cohost=cohost)

    def call(path, body=None, origin=None):
        headers = {"Origin": origin} if origin else {}
        data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}{path}", data, headers)
        try:
            with urllib.request.urlopen(request, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as err:
            return err.code, err.read()

    call.cohost = cohost
    yield call
    server.shutdown()


def test_pages_and_state(web):
    assert b"Co-host overlay" in web("/")[1]
    assert b"Voice co-host demo" in web("/demo")[1]
    assert json.loads(web("/state")[1])["mode"] == "clear"
    assert web("/../../cli.py")[0] == 404


def test_context_round_trip(web):
    assert web("/context", {"url": "u", "selection": "s"}) == (204, b"")
    assert json.loads(web("/context")[1])["selection"] == "s"


def test_other_websites_cannot_read_context_or_speak(web):
    evil = "https://evil.example"
    assert web("/context", origin=evil)[0] == 403
    assert web("/gamestate", OUT, origin=evil)[0] == 403
    assert web("/gamestate", OUT, origin="http://localhost:3000")[0] == 204


def test_bad_bodies_are_refused(web):
    for body in (b"nope", b"[1]", b"x" * 70_000):
        try:
            assert web("/gamestate", body)[0] == 400
        except urllib.error.URLError:  # the server may hang up on an oversized body
            pass


def test_demo_say_and_persona(web):
    assert web("/demo/persona", {"persona": "tally"})[0] == 204
    assert web("/demo/persona", {"persona": "nobody"})[0] == 400
    assert web("/demo/say", {"text": "  "})[0] == 400
    assert web("/demo/say", {"text": "hello"})[0] == 202
    deadline = time.time() + 5
    while not web.cohost.history and time.time() < deadline:
        time.sleep(0.01)
    assert json.loads(web("/demo/info")[1])["history"][0]["persona"] == "Tally"


def test_demo_is_off_in_live_mode(state):
    server = start_overlay_server(state, port=0)
    for path in ("/demo", "/demo.html", "/demo/info"):
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}{path}", timeout=5)
    server.shutdown()


# Settings and speech request

def test_blank_env_values_count_as_unset(tmp_path):
    (tmp_path / ".env").write_text("OPENAI_API_KEY=\nCOHOST_PERSONA=Fizz\n")
    settings = load_settings()
    assert settings.openai_api_key is None and settings.persona == "fizz"


def test_elevenlabs_output_format_goes_in_the_url():
    config = ElevenLabsConfig("key", "voice", optimize_streaming_latency=2)
    assert "output_format" not in config.as_payload("hi")
    assert "output_format=mp3_44100_128" in config.query() and "optimize_streaming_latency=2" in config.query()
