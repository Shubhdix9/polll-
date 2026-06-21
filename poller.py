# poller.py — Room 76
"""
Poll generation via Ollama (LLaMA 3.2) and Zoom API posting.
"""

import json
import logging
import requests
from typing import Dict, List, Any, Optional, Tuple

import config
from poll_prompt import POLL_PROMPT, extract_json_from_text, build_poll_payload

logger = logging.getLogger("poller")

# ── LLaMA client (lazy) ────────────────────────────────────────────────────────

_llama_client = None


def _get_llama_client():
    """Return (and lazily create) the Ollama OpenAI-compatible client."""
    global _llama_client
    if _llama_client is None:
        try:
            from openai import OpenAI
            _llama_client = OpenAI(
                base_url=config.LLAMA_HOST,
                api_key="ollama",  # Ollama ignores this but openai client requires it
            )
            logger.info(f"LLaMA client initialised → {config.LLAMA_HOST}")
        except ImportError:
            logger.error("openai package not installed; LLaMA poll generation unavailable")
            raise
    return _llama_client


# ── Poll generation ────────────────────────────────────────────────────────────

def generate_poll_from_transcript(
    transcript: str,
    model: str = "llama3.2:latest",
) -> Tuple[Optional[str], Optional[str], Optional[List[str]]]:
    """
    Generate a poll (title, question, options) from a meeting transcript.

    Uses Ollama's OpenAI-compatible API running locally.

    Args:
        transcript: The full or partial meeting transcript.
        model: Ollama model tag to use.

    Returns:
        Tuple of (title, question, options) — all None on failure.
    """
    clean = transcript.strip()
    if not clean or len(clean.split()) < 10:
        logger.warning("Transcript too short for poll generation (< 10 words)")
        return None, None, None

    # Fill the prompt template
    filled_prompt = POLL_PROMPT.replace("[Insert transcript here]", clean)

    logger.info(f"Generating poll from {len(clean)} char transcript via {model}…")

    try:
        client = _get_llama_client()
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": filled_prompt}],
            temperature=0.7,
            max_tokens=800,
            response_format={"type": "json_object"},
        )

        raw = response.choices[0].message.content.strip()
        logger.debug(f"LLaMA raw response ({len(raw)} chars): {raw[:200]}…")

        poll_data = extract_json_from_text(raw)
        if poll_data is None:
            logger.error("Could not extract JSON from LLaMA response")
            return None, None, None

        title: str = poll_data.get("title") or "Meeting Poll"
        question: str = poll_data.get("question") or "What was the main topic discussed?"
        options: List[str] = poll_data.get("options", [])

        if not isinstance(options, list):
            options = []

        # Ensure exactly 4 options
        if len(options) > 4:
            options = options[:4]
        while len(options) < 4:
            options.append(f"Point {len(options) + 1} from discussion")

        logger.info(f"Poll generated: '{title}'")
        return title, question, options

    except Exception as e:
        logger.error(f"Poll generation error: {e}", exc_info=True)
        return None, None, None


# ── Zoom API ───────────────────────────────────────────────────────────────────

ZOOM_API_BASE = "https://api.zoom.us/v2"


def post_poll_to_meeting(
    meeting_id: str,
    poll_data: Dict[str, Any],
    token: str,
    timeout: int = 30,
) -> Optional[Dict[str, Any]]:
    """
    Create a poll in a Zoom meeting via the REST API.

    Args:
        meeting_id: Zoom meeting ID (numeric string).
        poll_data: Zoom-format poll payload (use build_poll_payload()).
        token: Valid Zoom OAuth Bearer token.
        timeout: Request timeout in seconds.

    Returns:
        Zoom API response dict, or None on failure.
    """
    url = f"{ZOOM_API_BASE}/meetings/{meeting_id}/polls"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    try:
        resp = requests.post(url, headers=headers, json=poll_data, timeout=timeout)

        if resp.status_code in (200, 201):
            logger.info(f"Poll posted to meeting {meeting_id}: {resp.status_code}")
            return resp.json()

        logger.error(
            f"Zoom API error posting poll: HTTP {resp.status_code} — {resp.text[:300]}"
        )
        return None

    except requests.Timeout:
        logger.error(f"Timeout posting poll to meeting {meeting_id}")
        return None
    except Exception as e:
        logger.error(f"Error posting poll: {e}", exc_info=True)
        return None


def post_poll_to_zoom(
    meeting_id: str,
    title: str,
    question: str,
    options: List[str],
    token: str,
) -> Optional[Dict[str, Any]]:
    """
    Convenience wrapper: build payload then post to Zoom.
    """
    payload = build_poll_payload(title, question, options)
    return post_poll_to_meeting(meeting_id, payload, token)
