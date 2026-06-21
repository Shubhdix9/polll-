# audio_capture.py — Room 76
"""
Real-time audio capture module.
Lists audio input devices and records audio segments to WAV files.
"""

import logging
import os
import time
import threading
import wave
import tempfile
from pathlib import Path
from typing import Optional, List, Dict, Union, Any

import numpy as np

try:
    import sounddevice as sd
    import soundfile as sf
    SOUNDDEVICE_AVAILABLE = True
except ImportError:
    SOUNDDEVICE_AVAILABLE = False
    logging.warning("sounddevice not available — audio capture disabled")

try:
    import pyaudio
    PYAUDIO_AVAILABLE = True
except ImportError:
    PYAUDIO_AVAILABLE = False
    logging.warning("PyAudio not available")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("audio_capture")


# ── Data classes ───────────────────────────────────────────────────────────────

class AudioDevice:
    """Represents a single audio input device."""

    def __init__(self, index: int, name: str, channels: int, sample_rate: float = 44100.0):
        self.index = index
        self.name = name
        self.channels = channels
        self.sample_rate = sample_rate

    def __str__(self) -> str:
        return f"{self.name} (ch={self.channels}, sr={int(self.sample_rate)})"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "name": self.name,
            "channels": self.channels,
            "sample_rate": self.sample_rate,
        }


# ── Public helpers ─────────────────────────────────────────────────────────────

def list_audio_devices() -> List[Dict[str, Any]]:
    """
    Return all available audio input devices as a list of dicts.
    Each dict has: index, name, channels, sample_rate.
    """
    devices: List[Dict[str, Any]] = []

    if not SOUNDDEVICE_AVAILABLE:
        logger.warning("sounddevice not installed; cannot list devices")
        return devices

    try:
        all_devices = sd.query_devices()
        for i, dev in enumerate(all_devices):
            if dev.get("max_input_channels", 0) > 0:
                devices.append(
                    AudioDevice(
                        index=i,
                        name=dev["name"],
                        channels=dev["max_input_channels"],
                        sample_rate=dev.get("default_samplerate", 44100.0),
                    ).to_dict()
                )
        logger.info(f"Found {len(devices)} input device(s)")
    except Exception as e:
        logger.error(f"Error listing audio devices: {e}", exc_info=True)

    return devices


def find_device_index(device_spec: Union[str, int, Dict, None]) -> Optional[int]:
    """
    Resolve a device specification (name, index, dict, or None) to a device index.
    Returns None to use system default.
    """
    if device_spec is None:
        return None

    if isinstance(device_spec, int):
        return device_spec

    if isinstance(device_spec, dict):
        if "index" in device_spec:
            return int(device_spec["index"])
        device_spec = device_spec.get("name", "")

    if isinstance(device_spec, str) and SOUNDDEVICE_AVAILABLE:
        all_devs = sd.query_devices()
        for i, dev in enumerate(all_devs):
            if device_spec.lower() in dev["name"].lower():
                return i

    logger.warning(f"Device '{device_spec}' not found; using system default")
    return None


def record_segment(
    device: Optional[Union[str, int, Dict]],
    duration: int = 30,
    samplerate: int = 16000,
    channels: int = 1,
    output_path: Optional[str] = None,
) -> Optional[str]:
    """
    Record `duration` seconds of audio from `device`.

    Args:
        device: Device name/index/dict or None for default.
        duration: Recording length in seconds.
        samplerate: Sample rate (16 kHz default for Whisper).
        channels: Number of channels.
        output_path: Optional path for the WAV file. Auto-generates if None.

    Returns:
        Path to the saved WAV file, or None on failure.
    """
    if not SOUNDDEVICE_AVAILABLE:
        logger.error("sounddevice not installed; cannot record")
        return None

    device_index = find_device_index(device)

    if output_path is None:
        tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False, prefix="room76_")
        output_path = tmp.name
        tmp.close()

    try:
        logger.info(f"Recording {duration}s from device {device_index} → {output_path}")
        audio = sd.rec(
            int(duration * samplerate),
            samplerate=samplerate,
            channels=channels,
            dtype="int16",
            device=device_index,
        )
        sd.wait()
        sf.write(output_path, audio, samplerate, subtype="PCM_16")
        logger.info(f"Saved recording → {output_path}")
        return output_path
    except Exception as e:
        logger.error(f"Recording error: {e}", exc_info=True)
        return None


# ── AudioCapture class (higher-level) ─────────────────────────────────────────

class AudioCapture:
    """
    Continuous audio capture that pushes chunks into an internal queue.
    Used by MeetingRecorder for streaming transcription.
    """

    DEFAULT_SAMPLERATE = 16000
    DEFAULT_CHANNELS = 1
    CHUNK_SIZE = 1024  # frames per buffer read

    def __init__(self, device: Optional[Union[str, int, Dict]] = None):
        self.device = device
        self.device_index = find_device_index(device)
        self.samplerate = self.DEFAULT_SAMPLERATE
        self.channels = self.DEFAULT_CHANNELS

        self._is_recording = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._audio_chunks: List[np.ndarray] = []
        self._lock = threading.Lock()

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    def start(self) -> bool:
        """Start background recording thread."""
        if self._is_recording:
            logger.warning("Already recording")
            return False

        if not SOUNDDEVICE_AVAILABLE:
            logger.error("sounddevice not available")
            return False

        self._stop_event.clear()
        self._audio_chunks = []
        self._is_recording = True
        self._thread = threading.Thread(target=self._record_loop, daemon=True)
        self._thread.start()
        logger.info("AudioCapture started")
        return True

    def stop(self) -> List[np.ndarray]:
        """Stop recording and return all captured chunks."""
        self._stop_event.set()
        self._is_recording = False
        if self._thread:
            self._thread.join(timeout=5)
        with self._lock:
            chunks = list(self._audio_chunks)
        logger.info(f"AudioCapture stopped ({len(chunks)} chunks)")
        return chunks

    def get_audio_array(self) -> np.ndarray:
        """Return all captured audio as a single numpy array."""
        with self._lock:
            if not self._audio_chunks:
                return np.array([], dtype=np.int16)
            return np.concatenate(self._audio_chunks, axis=0)

    def flush_chunks(self, keep_seconds: float = 0.0) -> np.ndarray:
        """Return and clear current chunks (for streaming segmentation)."""
        with self._lock:
            chunks = list(self._audio_chunks)
            if keep_seconds > 0:
                keep_samples = int(keep_seconds * self.samplerate)
                keep_list = []
                samples_kept = 0
                for chunk in reversed(chunks):
                    keep_list.insert(0, chunk)
                    samples_kept += len(chunk)
                    if samples_kept >= keep_samples:
                        break
                self._audio_chunks = keep_list
            else:
                self._audio_chunks = []
                
        if not chunks:
            return np.array([], dtype=np.int16)
        return np.concatenate(chunks, axis=0)

    def save_to_wav(self, path: str, audio: Optional[np.ndarray] = None) -> bool:
        """Save audio to a WAV file."""
        if audio is None:
            audio = self.get_audio_array()
        if audio.size == 0:
            logger.warning("No audio data to save")
            return False
        try:
            sf.write(path, audio, self.samplerate, subtype="PCM_16")
            return True
        except Exception as e:
            logger.error(f"Error saving WAV: {e}")
            return False

    def _record_loop(self):
        """Internal recording thread."""
        try:
            with sd.InputStream(
                device=self.device_index,
                channels=self.channels,
                samplerate=self.samplerate,
                dtype=np.int16,
                blocksize=self.CHUNK_SIZE,
            ) as stream:
                while not self._stop_event.is_set():
                    data, overflowed = stream.read(self.CHUNK_SIZE)
                    if overflowed:
                        logger.warning("Audio buffer overflow")
                    with self._lock:
                        self._audio_chunks.append(data.copy())
        except Exception as e:
            logger.error(f"Audio stream error: {e}", exc_info=True)
            self._is_recording = False
