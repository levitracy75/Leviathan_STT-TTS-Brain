# Leviathan voice co-host

A co-host for livestreams. Hold a key and talk: it transcribes you, gets a short reply from an AI model, says it out loud, and an animated character acts it out on a browser overlay. It also calls eliminations and wins from a game.

![Demo page with Fizz the jellyfish answering](docs/demo.png)

## Try the demo

You need Python 3.11 or later. There is nothing to install.

```bash
python cli.py --demo
```

Type to the co-host, switch characters and trigger game events at http://127.0.0.1:5005/demo.

Demo mode uses canned lines written ahead of time, not AI, and labels them that way. To type to a real model on the same page, add `--provider ollama` or `--provider openai`.

## The cast

| Character | Personality |
| --- | --- |
| Leviathan | The headliner. Quick and sharp |
| Fizz | A jellyfish made of pure hype |
| Marlow | A deadpan anglerfish |
| Tally | An octopus who keeps score of everything |

Pick one with `--persona marlow` or `COHOST_PERSONA`. Each is a prompt, a few canned lines and an SVG drawing. To add one, edit `leviathan_brain/personas.py` and `overlay/static/index.html`.

## Use it live

```bash
pip install -r requirements.txt   # microphone and local Whisper
cp .env.example .env              # then choose a model and add keys
python cli.py
```

You also need `ffmpeg` and `ffplay` on your PATH. Hold Ctrl to talk and release to send. In OBS, add http://127.0.0.1:5005 as a browser source. The original parchment overlay is at `/classic.html`.

A game announces events by posting to the overlay server:

```bash
curl -X POST http://127.0.0.1:5005/gamestate -d '{"event": "Harbor Rats eliminated", "event_id": "match1-3"}'
```

Add `"winner": {"name": "...", "reason": "..."}` for a victory call. Run `python cli.py --help` for the other options.

## How it works

```mermaid
flowchart LR
  A[Push to talk] --> B[Whisper] --> D[CoHost turn]
  C[Demo page] --> D
  G[Game events] --> D
  D --> E[Ollama, OpenAI or canned line]
  D --> F[ElevenLabs voice]
  D --> H[state.json] --> I[Browser overlay]
```

- `cohost.py` runs one turn at a time, so a game call never talks over a reply.
- If the model fails, a canned line is used and the log says so. If speech fails, the text still shows. The stream keeps going either way.
- The server refuses requests from other websites. Captured context can contain clipboard text, so an open browser tab must not be able to read it.
- The core uses only the Python standard library.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

They need no microphone, key or model. The Ollama and OpenAI requests run against a local stand-in.

## Limits

- After the latest cleanup, only demo mode and the tests have been run. Microphone recording, Whisper, ElevenLabs playback, and live Ollama and OpenAI calls have not been rechecked.
- It has no memory. Each reply sees only the current line and any captured context.
- One reply per turn, with no tools or actions.
- It is built for one person on their own computer. The server has no sign-in, so don't put it on the internet.
- Capturing the window title works on Windows only. On Linux, the `keyboard` package needs root.

Cleaned up with Claude.
