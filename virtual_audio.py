# virtual_audio.py — Room 76
"""
VirtualAudioRecorder: captures internal system audio using virtual audio
devices (BlackHole on macOS, VB-Cable on Windows, PulseAudio loopback on Linux).
"""

import os
import time
import wave
import logging
import threading
import tempfile
from pathlib import Path
from typing import Optional, List

import numpy as np

try:
    import sounddevice as sd
    import soundfile as sf
    AUDIO_AVAILABLE = True
except ImportError:
    AUDIO_AVAILABLE = False

logger = logging.getLogger("virtual_audio")

# Well-known virtual audio device name substrings per platform
VIRTUAL_DEVICE_HINTS = [
    "blackhole",        # macOS BlackHole
    "vb-audio",         # Windows VB-Cable
    "virtual",          # generic
    "loopback",         # PulseAudio loopback
    "cable",            # VB-Cable alias
    "soundflower",      # legacy macOS
]


def find_virtual_device() -> Optional[int]:
    """
    Auto-detect a virtual audio device index.
    Returns None if no virtual device is found (falls back to default).
    """
    if not AUDIO_AVAILABLE:
        return None
    try:
        devices = sd.query_devices()
        for i, dev in enumerate(devices):
            name_lower = dev["name"].lower()
            if any(hint in name_lower for hint in VIRTUAL_DEVICE_HINTS):
                if dev.get("max_input_channels", 0) > 0:
                    logger.info(f"Found virtual audio device: [{i}] {dev['name']}")
                    return i
    except Exception as e:
        logger.error(f"Error detecting virtual device: {e}")
    return None


class VirtualAudioRecorder:
    """
    Records audio from a virtual audio device (or specified device).
    Saves chunks to disk and provides the list of recorded files.
    """

    SAMPLERATE = 16000
    CHANNELS = 1
    CHUNK_DURATION = 30  # seconds per segment

    def __init__(self, output_dir: str = "meetings/audio", device_index: Optional[int] = None):
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        # If no device specified, try to find a virtual device; fall back to default
        self.device_index = device_index if device_index is not None else find_virtual_device()

        self._is_recording = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._saved_files: List[str] = []
        self._current_chunk: List[np.ndarray] = []
        self._chunk_lock = threading.Lock()
        self._chunk_start = 0.0

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    @property
    def saved_files(self) -> List[str]:
        return list(self._saved_files)

    def start(self) -> bool:
        if self._is_recording:
            logger.warning("VirtualAudioRecorder already running")
            return False
        if not AUDIO_AVAILABLE:
            logger.error("sounddevice/soundfile not available")
            return False

        self._stop_event.clear()
        self._saved_files = []
        self._current_chunk = []
        self._is_recording = True
        self._chunk_start = time.time()
        self._thread = threading.Thread(target=self._record_loop, daemon=True, name="VirtualAudioRecorder")
        self._thread.start()
        logger.info(f"VirtualAudioRecorder started (device={self.device_index})")
        return True

    def stop(self) -> List[str]:
        """Stop recording and flush remaining audio. Returns all saved file paths."""
        self._stop_event.set()
        self._is_recording = False
        if self._thread:
            self._thread.join(timeout=10)
        # Flush remaining chunk
        self._flush_chunk()
        logger.info(f"VirtualAudioRecorder stopped. {len(self._saved_files)} file(s) saved.")
        return self._saved_files

    def _flush_chunk(self):
        """Save current audio buffer to a WAV file."""
        with self._chunk_lock:
            if not self._current_chunk:
                return
            audio = np.concatenate(self._current_chunk, axis=0)
            self._current_chunk = []

        timestamp = time.strftime("%Y%m%d_%H%M%S")
        filename = self.output_dir / f"segment_{timestamp}.wav"
        try:
            sf.write(str(filename), audio, self.SAMPLERATE, subtype="PCM_16")
            self._saved_files.append(str(filename))
            logger.info(f"Saved audio segment: {filename}")
        except Exception as e:
            logger.error(f"Failed to save audio segment: {e}")

    def _record_loop(self):
        """Main recording loop — accumulates chunks and auto-flushes every CHUNK_DURATION seconds."""
        try:
            block_size = 1024
            with sd.InputStream(
                device=self.device_index,
                channels=self.CHANNELS,
                samplerate=self.SAMPLERATE,
                dtype=np.int16,
                blocksize=block_size,
            ) as stream:
                while not self._stop_event.is_set():
                    data, overflowed = stream.read(block_size)
                    if overflowed:
                        logger.debug("Buffer overflow in VirtualAudioRecorder")

                    with self._chunk_lock:
                        self._current_chunk.append(data.copy())

                    # Auto-flush every CHUNK_DURATION seconds
                    if time.time() - self._chunk_start >= self.CHUNK_DURATION:
                        self._flush_chunk()
                        self._chunk_start = time.time()

        except Exception as e:
            logger.error(f"VirtualAudioRecorder stream error: {e}", exc_info=True)
            self._is_recording = False
