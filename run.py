# run.py — Room 76
"""
CLI entry point for Room 76.
Usage:
  python run.py             # Start Flask web app
  python run.py --cli       # Run automation loop in CLI mode (no web UI)
  python run.py --test      # Run single test cycle
  python run.py --no-browser  # Start without opening browser
"""

import sys
import os
import threading
import argparse
from pathlib import Path

from rich.console import Console
from rich.panel import Panel

# Ensure logs dir exists
Path("logs").mkdir(exist_ok=True)

console = Console()

BANNER = """
[bold cyan]╦═╗╔═╗╔═╗╔╦╗  ╦ ╦╔═╗[/]
[bold cyan]╠╦╝║ ║║ ║║║║  ╚╦╝╚═╗[/]
[bold cyan]╩╚═╚═╝╚═╝╩ ╩   ╩ ╚═╝[/]
[dim]AI-Powered Zoom Poll Automator[/]
[dim]Version 1.0.0 · Room 76[/]
"""


def main():
    parser = argparse.ArgumentParser(
        description="Room 76 — AI Zoom Poll Automator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--cli", action="store_true", help="Run CLI automation loop (no web UI)")
    parser.add_argument("--test", action="store_true", help="Run a single automation test cycle")
    parser.add_argument("--no-browser", action="store_true", help="Don't auto-open browser")
    parser.add_argument("--device", type=str, default=None, help="Audio device name or index")
    parser.add_argument("--meeting-id", type=str, default=None, help="Zoom meeting ID")
    parser.add_argument("--duration", type=int, default=30, help="Segment duration in seconds")
    parser.add_argument("--port", type=int, default=8000, help="Web server port")
    parser.add_argument("--debug", action="store_true", help="Enable Flask debug mode")

    args = parser.parse_args()

    console.print(Panel(BANNER, border_style="cyan", padding=(0, 2)))

    if args.cli or args.test:
        _run_cli(args)
    else:
        _run_web(args)


def _run_cli(args):
    """Run the continuous automation loop in CLI mode."""
    import config
    from run_loop import run_loop

    console.log("[bold]Running in CLI mode[/]")

    should_stop = threading.Event()

    try:
        if args.test:
            console.log("[yellow]Test mode — one cycle only[/]")
            # Import poller directly for single test
            from audio_capture import record_segment
            from transcribe_whisper import WhisperTranscriber
            from poller import generate_poll_from_transcript

            console.log(f"Recording {args.duration}s test segment…")
            path = record_segment(device=args.device, duration=args.duration)
            if path:
                transcriber = WhisperTranscriber()
                result = transcriber.transcribe_file(path)
                text = result.get("text", "")
                console.log(f"Transcript: {text[:200]}")
                if text:
                    title, question, options = generate_poll_from_transcript(text)
                    if title:
                        console.log(f"Poll: {title}")
                        for i, opt in enumerate(options, 1):
                            console.log(f"  {i}. {opt}")
                import os
                try:
                    os.unlink(path)
                except Exception:
                    pass
            else:
                console.log("[red]Recording failed[/]")
        else:
            run_loop(
                device=args.device,
                should_stop=should_stop,
                meeting_id=args.meeting_id,
                segment_duration=args.duration,
            )
    except KeyboardInterrupt:
        should_stop.set()
        console.log("\n[yellow]Stopped by user[/]")


def _run_web(args):
    """Start the Flask web application."""
    import app as flask_app
    import webbrowser

    console.log(f"[bold green]Starting Room 76 web server on http://localhost:{args.port}[/]")

    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{args.port}")).start()

    flask_app.app.run(
        host="0.0.0.0",
        port=args.port,
        debug=args.debug,
        use_reloader=False,
    )


if __name__ == "__main__":
    main()
