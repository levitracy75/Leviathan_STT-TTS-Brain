from __future__ import annotations

import argparse
import ctypes
import logging
import threading
import webbrowser
from pathlib import Path

from cohost import CoHost, GameWatcher, reading_pause
from config import configure_logging, load_settings
from leviathan_brain import PERSONAS, PROVIDERS, LeviathanBrain
from overlay import read_context, write_context
from overlay.server import start_overlay_server

logger = logging.getLogger("cli")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Leviathan, a voice co-host for livestreams")
    parser.add_argument("--demo", action="store_true",
                        help="Type to the co-host in a browser. Needs no microphone, key or model.")
    parser.add_argument("--no-browser", action="store_true", help="With --demo, don't open a browser.")
    parser.add_argument("--say", help="Answer one line of text, then exit.")
    parser.add_argument("--persona", choices=list(PERSONAS), help="Who is co-hosting.")
    parser.add_argument("--provider", choices=PROVIDERS,
                        help="What writes the replies. Default: LLM_PROVIDER, or canned lines with --demo.")
    parser.add_argument("--context", help="Extra context for the reply.")
    parser.add_argument("--stream", action="store_true", help="Use streaming TTS playback.")
    parser.add_argument("--cloud-stt", action="store_true",
                        help="Transcribe with OpenAI. Default: local Whisper.")
    parser.add_argument("--overlay-path", default=str(Path(__file__).parent / "overlay" / "state.json"),
                        help="Overlay state file. Context and game files sit beside it.")
    parser.add_argument("--overlay-font-size", type=int, default=30, help="Font size for overlay text.")
    parser.add_argument("--overlay-host", default="127.0.0.1", help="Host for the overlay server.")
    parser.add_argument("--overlay-port", type=int, default=5005, help="Port for the overlay server.")
    parser.add_argument("--use-context", action="store_true",
                        help="Include the latest captured clipboard text and window title.")
    parser.add_argument("--capture-clipboard-hotkey", default="ctrl+shift+c",
                        help="Hotkey that captures context (default: ctrl+shift+c).")
    parser.add_argument("--log-level", help="Override log level (e.g., DEBUG, INFO).")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    settings = load_settings()
    configure_logging(args.log_level)

    brain = LeviathanBrain(settings, args.provider or ("demo" if args.demo else None))
    cohost = CoHost(
        brain,
        args.overlay_path,
        speaker=reading_pause if args.demo else _make_speaker(settings, args.stream),
        persona=args.persona or settings.persona,
        font_size=args.overlay_font_size,
        beat=0.9 if args.demo else 0.0,
    )
    server = start_overlay_server(args.overlay_path, args.overlay_host, args.overlay_port,
                                  cohost=cohost if args.demo else None)
    folder = Path(args.overlay_path).parent

    if args.say:
        cohost.say(args.say, _context(args, folder))
        return

    GameWatcher(cohost, folder / "gamestate.log").start()
    if args.demo:
        _run_demo(server.server_port, open_browser=not args.no_browser)
        return
    if args.use_context:
        _start_clipboard_listener(args.capture_clipboard_hotkey, folder)
    run_listen_mode(args, settings, cohost, folder)


def _make_speaker(settings, stream: bool):
    if not settings.elevenlabs_api_key:
        logger.warning("ELEVENLABS_API_KEY is not set, so replies will show on the overlay without sound.")
        return reading_pause
    from tts import speak, stream_speech

    return stream_speech if stream else speak


def _run_demo(port: int, open_browser: bool) -> None:
    url = f"http://127.0.0.1:{port}/demo"
    print(f"Demo running at {url}  (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass


def run_listen_mode(args, settings, cohost: CoHost, folder: Path) -> None:
    from stt import record_push_to_talk, transcribe_auto

    logger.info("Push-to-talk mode. Hold Ctrl to record, release to transcribe. Ctrl+C to exit.")
    try:
        while True:
            try:
                audio = record_push_to_talk(on_start=lambda: cohost.show("listen"))
            except RuntimeError as exc:  # missing packages
                logger.error("%s Or try: python cli.py --demo", exc)
                return
            if not audio:
                cohost.idle()
                continue
            cohost.show("think", "...")
            try:
                transcript = transcribe_auto(
                    audio,
                    api_key=settings.openai_api_key,
                    openai_model=settings.openai_stt_model,
                    local_model=settings.local_whisper_model,
                    prefer_local=not args.cloud_stt,
                ).strip()
            except Exception as exc:
                logger.error("Transcription failed: %s", exc)
                cohost.idle()
                continue
            if not transcript:
                logger.info("Heard nothing recognizable.")
                cohost.idle()
                continue
            logger.info("You said: %s", transcript)
            cohost.say(transcript, _context(args, folder))
    except KeyboardInterrupt:
        logger.info("Exiting listen mode.")


def _context(args, folder: Path) -> str | None:
    if args.use_context:
        ctx = read_context(folder / "context.json")
        bits = [f"{label}: {ctx[key]}" for label, key in (("URL", "url"), ("Selection", "selection")) if ctx[key]]
        if bits:
            return " | ".join(bits)
    return args.context


def _start_clipboard_listener(hotkey: str, folder: Path) -> None:
    try:
        import keyboard  # type: ignore

        keyboard.add_hotkey(hotkey, lambda: _capture_clipboard(folder))
        logger.info("Clipboard capture hotkey active: %s", hotkey)
    except Exception as exc:
        logger.error("Failed to register clipboard hotkey: %s", exc)


def _capture_clipboard(folder: Path) -> None:
    selection, title = _read_clipboard_text(), _get_active_window_title()
    write_context(folder / "context.json", url=title, selection=selection)
    logger.info("Captured context from clipboard (title=%s, chars=%s)", title, len(selection))


def _read_clipboard_text() -> str:
    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        try:
            return root.clipboard_get() or ""
        finally:
            root.destroy()
    except Exception:
        return ""


def _get_active_window_title() -> str:
    """Windows only. Empty elsewhere."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(hwnd)
        buff = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buff, length + 1)
        return buff.value
    except Exception:
        return ""


if __name__ == "__main__":
    main()
