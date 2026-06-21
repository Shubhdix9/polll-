# run_loop.py — Room 76
"""
Continuous automation loop: record → transcribe → generate poll → post → repeat.
CLI-mode alternative to the web dashboard.
"""

import os
import time
import logging
import threading
from typing import Optional

from rich.console import Console

import config
from audio_capture import record_segment
from transcribe_whisper import WhisperTranscriber
from poller import generate_poll_from_transcript, post_poll_to_zoom

logger = logging.getLogger("run_loop")
console = Console()


def run_loop(
    device,
    should_stop: threading.Event,
    meeting_id: Optional[str] = None,
    zoom_token: Optional[str] = None,
    segment_duration: int = 30,
):
    """
    Continuously:
      1. Record audio segment
      2. Transcribe with Whisper
      3. Generate poll via LLaMA
      4. Post poll to Zoom
      5. Repeat until should_stop is set

    Args:
        device: Audio device (name/index/dict/None).
        should_stop: Threading event to terminate the loop.
        meeting_id: Zoom meeting ID (override env var if provided).
        zoom_token: Zoom OAuth token (override env var if provided).
        segment_duration: Seconds to record per cycle.
    """
    # Resolve credentials from args or environment
    zoom_token = zoom_token or os.getenv("ZOOM_TOKEN", "")
    meeting_id = meeting_id or os.getenv("MEETING_ID", "")

    if not zoom_token or not meeting_id:
        console.log("[red]❌ Missing ZOOM_TOKEN or MEETING_ID. Set in .env or pass as arguments.[/]")
        return

    whisper = WhisperTranscriber(model_name="base.en")
    cycle = 0
    full_transcript = []

    console.log("[green]✅ Room 76 automation loop started[/]")

    while not should_stop.is_set():
        cycle += 1
        console.log(f"[blue]▶️  Cycle {cycle}[/]")

        try:
            # 1. Record segment
            console.log(f"  🎙️  Recording {segment_duration}s…")
            audio_path = record_segment(
                device=device,
                duration=segment_duration,
            )

            if not audio_path:
                console.log("[yellow]  ⚠️  Recording failed, skipping cycle[/]")
                time.sleep(5)
                continue

            # 2. Transcribe
            console.log("  🧠 Transcribing…")
            result = whisper.transcribe_file(audio_path)
            text = result.get("text", "").strip()

            if not text:
                console.log("[yellow]  ⚠️  Empty transcript, skipping poll[/]")
                _cleanup(audio_path)
                continue

            console.log(f"  📝 Transcript: {text[:120]}…")
            full_transcript.append(text)

            # 3. Generate poll
            combined = " ".join(full_transcript[-3:])  # use last 3 chunks for context
            console.log("  🤖 Generating poll…")
            title, question, options = generate_poll_from_transcript(combined)

            if not title:
                console.log("[yellow]  ⚠️  Poll generation failed, skipping[/]")
                _cleanup(audio_path)
                continue

            console.log(f"  🗳️  Poll: [bold]{title}[/bold]")
            for i, opt in enumerate(options, 1):
                console.log(f"      {i}. {opt}")

            # 4. Post to Zoom
            console.log("  📤 Posting to Zoom…")
            result = post_poll_to_zoom(meeting_id, title, question, options, zoom_token)
            if result:
                console.log("[green]  ✅ Poll posted successfully![/]")
            else:
                console.log("[red]  ❌ Failed to post poll to Zoom[/]")

            # 5. Cleanup
            _cleanup(audio_path)

        except KeyboardInterrupt:
            console.log("[yellow]Interrupted by user[/]")
            should_stop.set()
            break
        except Exception as e:
            logger.error(f"Error in run_loop cycle {cycle}: {e}", exc_info=True)
            console.log(f"[red]  ❌ Error in cycle {cycle}: {e}[/]")
            time.sleep(5)

    console.log("[green]✅ Room 76 automation loop stopped[/]")


def _cleanup(path: Optional[str]):
    """Delete a temp audio file."""
    if path and os.path.exists(path):
        try:
            os.unlink(path)
        except OSError:
            pass
