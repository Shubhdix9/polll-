# transcribe_whisper.py — Room 76
"""
WhisperTranscriber: wraps whisper.cpp for local transcription.
Uses subprocess to call the compiled binary.
"""

import os
import time
import json
import logging
import subprocess
import tempfile
from pathlib import Path
from typing import Optional, Dict, Any

import numpy as np

logger = logging.getLogger("transcriber")

class WhisperTranscriber:
    """
    Transcribes audio using whisper.cpp binary.
    """

    DEFAULT_MODEL = "small.en"
    
    def __init__(self, model_name: str = DEFAULT_MODEL):
        self.model_name = model_name
        self.base_dir = Path(__file__).parent / "whisper.cpp"
        self.bin_path = self.base_dir / "build" / "bin" / "whisper-cli"
        self.model_path = self.base_dir / "models" / f"ggml-{model_name}.bin"

    # ── Public API ─────────────────────────────────────────────────────────────

    def transcribe_file(self, audio_path: str, language: Optional[str] = None, prompt: Optional[str] = None) -> Dict[str, Any]:
        """
        Transcribe an audio file. whisper.cpp expects 16kHz WAV.
        Returns dict: {text, segments, language, duration}
        """
        if not os.path.exists(audio_path):
            raise FileNotFoundError(f"Audio file not found: {audio_path}")

        if not self.bin_path.exists():
            raise RuntimeError(f"whisper.cpp binary not found at {self.bin_path}. Run make first.")
            
        if not self.model_path.exists():
            raise RuntimeError(f"Model not found at {self.model_path}. Download it first.")

        t0 = time.time()
        json_out = f"{audio_path}.json"
        
        try:
            # -oj outputs json to <audio_path>.json
            cmd = [
                str(self.bin_path),
                "-m", str(self.model_path),
                "-f", audio_path,
                "-t", "8", # force 8 threads for faster CPU execution
                "-oj",
                "-nt", # don't print transcript to stdout
            ]
            
            if language:
                cmd.extend(["-l", language])
            
            if prompt:
                # Truncate prompt to last 200 chars to avoid token limits
                cmd.extend(["--prompt", prompt[-200:]])
                cmd.append("--carry-initial-prompt")
                
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            
            # Read the JSON output
            with open(json_out, "r") as f:
                data = json.load(f)
                
            seg_list = []
            full_text_parts = []
            
            # whisper.cpp json format has {"transcription": [{"text": "...", "offsets": {"from": ..., "to": ...}}]}
            for seg in data.get("transcription", []):
                text = seg.get("text", "").strip()
                if text:
                    full_text_parts.append(text)
                    # offsets are in milliseconds
                    start = seg.get("offsets", {}).get("from", 0) / 1000.0
                    end = seg.get("offsets", {}).get("to", 0) / 1000.0
                    seg_list.append({
                        "start": round(start, 2),
                        "end":   round(end, 2),
                        "text":  text,
                    })

            full_text = " ".join(full_text_parts)
            elapsed   = time.time() - t0

            logger.info(
                f"Transcribed {Path(audio_path).name} in {elapsed:.1f}s "
                f"({len(full_text)} chars)"
            )

            return {
                "text":       full_text,
                "segments":   seg_list,
                "language":   "en",
                "duration":   elapsed,
                "audio_path": audio_path,
            }

        except Exception as e:
            logger.error(f"Transcription error: {e}", exc_info=True)
            return {
                "text":     "",
                "segments": [],
                "language": "unknown",
                "duration": time.time() - t0,
                "error":    str(e),
            }
        finally:
            if os.path.exists(json_out):
                try:
                    os.unlink(json_out)
                except OSError:
                    pass

    def transcribe_array(
        self,
        audio: np.ndarray,
        samplerate: int = 16000,
        language: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Transcribe a numpy array by writing to temp WAV first."""
        try:
            import soundfile as sf
        except ImportError:
            return {"text": "", "segments": [], "language": "unknown",
                    "error": "soundfile not installed"}

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False, prefix="room76_tx_") as f:
            tmp = f.name
        try:
            sf.write(tmp, audio, samplerate, subtype="PCM_16")
            return self.transcribe_file(tmp, language=language)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
