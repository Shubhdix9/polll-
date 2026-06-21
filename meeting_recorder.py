# meeting_recorder.py — Room 76
"""
MeetingRecorder: the full recording pipeline.
Captures audio → transcribes → generates notes and polls → fires callbacks.
"""

import os
import time
import threading
import json
import logging
import queue
from pathlib import Path
from typing import Optional, Dict, List, Any, Callable
from datetime import datetime

import numpy as np

from audio_capture import AudioCapture
from virtual_audio import VirtualAudioRecorder
from transcribe_whisper import WhisperTranscriber
from poller import generate_poll_from_transcript, post_poll_to_zoom
from ai_notes import AINotesGenerator, MeetingSummary, MeetingNote
import config

logger = logging.getLogger("meeting_recorder")


class MeetingRecorder:
    """
    Orchestrates the full meeting recording pipeline:
      1. Capture audio from the selected device
      2. Chunk audio every N seconds
      3. Transcribe each chunk with Whisper
      4. Generate polls from transcript via LLaMA
      5. Post polls to Zoom (if token + meeting ID provided)
      6. Generate AI meeting notes
      7. Fire WebSocket-friendly callbacks for live UI updates
    """

    CHUNK_SECONDS = 30       # seconds per transcription segment
    SAMPLERATE = 16000

    def __init__(
        self,
        device_index: Optional[int] = None,
        device_name: Optional[str] = None,
        audio_source: str = "all",          # 'all' or 'host'
        zoom_token: Optional[str] = None,
        meeting_id: Optional[str] = None,
        auto_post_polls: bool = True,
        chunk_seconds: int = 30,
    ):
        self.device_name = device_name
        self.device_index = device_index
        self.audio_source = audio_source
        self.zoom_token = zoom_token
        self.zoom_meeting_id = meeting_id
        self.auto_post_polls = auto_post_polls
        self.CHUNK_SECONDS = chunk_seconds

        # State
        self.is_recording = False
        self.is_paused = False
        self.start_time: Optional[datetime] = None
        self.session_id = f"room76-{datetime.now().strftime('%Y%m%d-%H%M%S')}"

        # Transcript accumulator
        self.full_transcript: List[Dict[str, Any]] = []   # list of {text, timestamp}
        self._transcript_lock = threading.Lock()

        # Generated polls
        self.polls: List[Dict[str, Any]] = []
        # AI notes
        self.notes_generator = AINotesGenerator(use_llama=True)
        self.current_summary: Optional[MeetingSummary] = None
        self.live_notes: List[MeetingNote] = []

        # Threads
        self._audio_capture = AudioCapture(device=device_index or device_name)
        self._transcriber = WhisperTranscriber(model_name="small.en")
        self._chunk_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

        # Output directory
        self._output_dir = Path("meetings") / self.session_id
        self._output_dir.mkdir(parents=True, exist_ok=True)

        # Callbacks (set by app.py for WebSocket broadcasting)
        self.on_transcript_update: Optional[Callable[[str, str], None]] = None   # (text, timestamp)
        self.on_poll_created: Optional[Callable[[Dict], None]] = None            # (poll_dict)
        self.on_note_generated: Optional[Callable[[str], None]] = None           # (note_text)
        self.on_error: Optional[Callable[[str], None]] = None                    # (error_msg)
        self.on_status_change: Optional[Callable[[str], None]] = None            # (status_text)

    # ── Public API ─────────────────────────────────────────────────────────────

    def start(self) -> bool:
        """Start the recording pipeline."""
        if self.is_recording:
            logger.warning("Already recording")
            return False

        self.is_recording = True
        self.is_paused = False
        self.start_time = datetime.now()
        self._stop_event.clear()

        # Start audio capture
        if not self._audio_capture.start():
            logger.error("Failed to start audio capture")
            self.is_recording = False
            return False

        # Start the chunking / transcription loop
        self._chunk_thread = threading.Thread(
            target=self._chunk_loop,
            daemon=True,
            name="ChunkLoop",
        )
        self._chunk_thread.start()

        self._emit_status("Recording started 🎙️")
        logger.info(f"MeetingRecorder started — session {self.session_id}")
        return True

    def stop(self) -> MeetingSummary:
        """Stop recording and generate final meeting summary."""
        if not self.is_recording:
            logger.warning("Not recording")
            return self._empty_summary()

        self.is_recording = False
        self.is_paused = False
        self._stop_event.set()

        # Stop audio
        remaining_audio = self._audio_capture.stop()

        # Wait for chunk thread
        if self._chunk_thread:
            self._chunk_thread.join(timeout=10)

        # Process any leftover audio
        if isinstance(remaining_audio, list):
            leftovers = np.concatenate(remaining_audio, axis=0) if remaining_audio else np.array([])
        else:
            leftovers = remaining_audio

        samplerate_threshold = self.SAMPLERATE * 3
        if leftovers.size > samplerate_threshold:
            self._process_audio_chunk(leftovers)

        # Generate final summary
        full_text = self._full_transcript_text()
        self.current_summary = self.notes_generator.generate_notes(full_text, self.session_id)
        self._save_session()

        self._emit_status("Recording stopped ⏹️")
        logger.info("MeetingRecorder stopped")
        return self.current_summary

    def pause(self) -> bool:
        """Pause recording (audio continues capturing but transcription pauses)."""
        if not self.is_recording:
            return False
        self.is_paused = not self.is_paused
        status = "Paused ⏸️" if self.is_paused else "Resumed ▶️"
        self._emit_status(status)
        return self.is_paused

    def set_audio_source(self, source: str):
        """Update audio source: 'all' (everyone) or 'host' (speaker only)."""
        if source not in ("all", "host"):
            raise ValueError("audio_source must be 'all' or 'host'")
        self.audio_source = source
        logger.info(f"Audio source set to: {source}")

    def get_transcript_text(self) -> str:
        return self._full_transcript_text()

    def get_polls(self) -> List[Dict[str, Any]]:
        return list(self.polls)

    def get_live_notes(self) -> List[Dict[str, Any]]:
        return [n.to_dict() for n in self.live_notes]

    def status_dict(self) -> Dict[str, Any]:
        """Return a snapshot of recorder state for API responses."""
        elapsed = 0
        if self.start_time:
            elapsed = int((datetime.now() - self.start_time).total_seconds())
        return {
            "is_recording": self.is_recording,
            "is_paused": self.is_paused,
            "session_id": self.session_id,
            "elapsed_seconds": elapsed,
            "transcript_segments": len(self.full_transcript),
            "polls_generated": len(self.polls),
            "notes_count": len(self.live_notes),
        }

    # ── Internal pipeline ──────────────────────────────────────────────────────

    def _chunk_loop(self):
        """Background thread: flush audio every CHUNK_SECONDS and transcribe."""
        while not self._stop_event.is_set():
            time.sleep(self.CHUNK_SECONDS)
            if self.is_paused:
                continue

            audio_chunk = self._audio_capture.flush_chunks(keep_seconds=1.0)
            if audio_chunk.size < self.SAMPLERATE * 2:  # skip very short chunks
                continue

            # Run processing in a background thread so it doesn't delay the next chunk
            threading.Thread(target=self._process_audio_chunk, args=(audio_chunk,), daemon=True).start()

    def _process_audio_chunk(self, audio: np.ndarray):
        """Transcribe a chunk and trigger downstream processing."""
        import tempfile
        import soundfile as sf

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False, prefix="room76_chunk_") as f:
            tmp_path = f.name

        try:
            sf.write(tmp_path, audio, self.SAMPLERATE, subtype="PCM_16")
            
            # Use the last 200 characters of the previous transcript as a prompt for accuracy
            prev_context = ""
            with self._transcript_lock:
                if self.full_transcript:
                    prev_context = " ".join([t["text"] for t in self.full_transcript[-3:]])
            
            result = self._transcriber.transcribe_file(tmp_path, prompt=prev_context)
            text = result.get("text", "").strip()

            if text:
                ts = datetime.now().strftime("%H:%M:%S")
                with self._transcript_lock:
                    self.full_transcript.append({"text": text, "timestamp": ts})

                # Fire transcript callback
                if self.on_transcript_update:
                    try:
                        self.on_transcript_update(text, ts)
                    except Exception:
                        pass

                # Live note
                note = self.notes_generator.add_realtime_note(text)
                self.live_notes.append(note)
                if self.on_note_generated:
                    try:
                        self.on_note_generated(text)
                    except Exception:
                        pass

                # Poll generation (every chunk)
                self._try_generate_poll(self._full_transcript_text())

        except Exception as e:
            logger.error(f"Chunk processing error: {e}", exc_info=True)
            if self.on_error:
                try:
                    self.on_error(str(e))
                except Exception:
                    pass
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            try:
                os.unlink(f"{tmp_path}.json")
            except OSError:
                pass

    def _try_generate_poll(self, transcript: str):
        """Attempt to generate and post a poll from the current transcript."""
        if getattr(self, "_is_polling", False):
            return
            
        self._is_polling = True
        try:
            title, question, options = generate_poll_from_transcript(transcript)
            if title and question and options:
                poll = {
                    "title": title,
                    "question": question,
                    "options": options,
                    "timestamp": datetime.now().strftime("%H:%M:%S"),
                    "posted": False,
                }

                # Post to Zoom if credentials are available
                if self.auto_post_polls and self.zoom_token and self.zoom_meeting_id:
                    result = post_poll_to_zoom(
                        self.zoom_meeting_id,
                        title,
                        question,
                        options,
                        self.zoom_token,
                    )
                    poll["posted"] = result is not None
                    poll["zoom_response"] = result

                self.polls.append(poll)

                if self.on_poll_created:
                    try:
                        self.on_poll_created(poll)
                    except Exception:
                        pass

                logger.info(f"Poll created: '{title}' (posted={poll['posted']})")

        except Exception as e:
            logger.error(f"Poll generation error: {e}", exc_info=True)
        finally:
            self._is_polling = False

    def _full_transcript_text(self) -> str:
        with self._transcript_lock:
            return " ".join(seg["text"] for seg in self.full_transcript)

    def _save_session(self):
        """Save transcript, polls, and summary to disk."""
        try:
            # Save transcript
            transcript_path = self._output_dir / "transcript.txt"
            transcript_path.write_text(self._full_transcript_text(), encoding="utf-8")

            # Save polls
            polls_path = self._output_dir / "polls.json"
            polls_path.write_text(json.dumps(self.polls, indent=2), encoding="utf-8")

            # Save summary
            if self.current_summary:
                summary_path = self._output_dir / "summary.json"
                self.current_summary.save(str(summary_path))

                md_path = self._output_dir / "notes.md"
                md_path.write_text(self.current_summary.to_markdown(), encoding="utf-8")

            logger.info(f"Session saved → {self._output_dir}")
        except Exception as e:
            logger.error(f"Error saving session: {e}")

    def _empty_summary(self) -> MeetingSummary:
        return MeetingSummary(
            meeting_id=self.session_id,
            date=datetime.now().strftime("%Y-%m-%d %H:%M"),
        )

    def _emit_status(self, msg: str):
        if self.on_status_change:
            try:
                self.on_status_change(msg)
            except Exception:
                pass
