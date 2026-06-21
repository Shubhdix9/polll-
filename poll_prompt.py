# poll_prompt.py — Room 76
"""
Poll prompt template and JSON extraction utilities for LLaMA-based poll generation.
"""

import re
import json
import logging
from typing import Optional, Dict, Any, Tuple, List

logger = logging.getLogger("poll_prompt")

# ── Prompt Template ────────────────────────────────────────────────────────────

POLL_PROMPT = """
You are an expert meeting assistant tasked with creating a poll based SOLELY on the provided meeting transcript. The poll must be 100% relevant to the transcript and ONLY contain information directly from the transcript.

##CRITICAL REQUIREMENTS##
- EVERY element of the poll MUST come directly from the transcript
- If the transcript doesn't have 4 distinct points, create a poll about the CENTRAL TOPIC instead with options about different aspects discussed
- NEVER create options that weren't explicitly mentioned in the transcript
- Poll must reflect ACTUAL discussion points, not hypothetical ones
- The question must address a SPECIFIC issue/topic from the transcript, not a generic one
- Title must directly relate to the main subject being discussed

##TRANSCRIPT ANALYSIS PROCESS##
1. First, identify the CENTRAL TOPIC of discussion — what is being primarily discussed?
2. Next, look for POINTS OF DECISION or DIFFERENT PERSPECTIVES on this topic
3. Note any specific OPTIONS, ALTERNATIVES, or APPROACHES mentioned
4. Identify any VARYING OPINIONS or PREFERENCES expressed by participants
5. Look for any QUANTITATIVE DATA mentioned (e.g., timelines, percentages, metrics)
6. Pay attention to SPECIFIC QUESTIONS asked by participants that received multiple responses

##POLL CREATION GUIDELINES##
- TITLE: Create a specific, engaging title that clearly identifies the exact topic from the transcript
- QUESTION: Formulate a focused question about a specific decision point or area of discussion from the transcript
- OPTIONS: Extract 4 distinct alternatives/perspectives that were ACTUALLY mentioned in the transcript

##QUALITY CHECKS##
- Re-read the transcript after creating the poll to verify every element is directly traceable to transcript text
- Confirm options are mutually exclusive when possible
- Verify the question directly connects to the most important decision point or topic

##OUTPUT FORMAT##
Return ONLY a JSON object with this exact structure (no other text):
{
    "title": "Specific poll title from transcript",
    "question": "Specific question about a decision point discussed?",
    "options": [
        "Option 1 (directly from transcript)",
        "Option 2 (directly from transcript)",
        "Option 3 (directly from transcript)",
        "Option 4 (directly from transcript)"
    ]
}

##TRANSCRIPT##
[Insert transcript here]
"""

# ── JSON Extraction ────────────────────────────────────────────────────────────

_JSON_PATTERN = re.compile(
    r'\{(?:[^{}]|(?:\{(?:[^{}]|(?:\{[^{}]*\}))*\}))*\}',
    re.DOTALL,
)


def extract_json_from_text(text: str) -> Optional[Dict[str, Any]]:
    """
    Extract the first valid JSON object embedded in arbitrary text.
    Used to parse LLM responses that may include markdown or commentary.
    """
    match = _JSON_PATTERN.search(text)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass

    # Fallback: try entire text
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    return None


# ── Poll building ──────────────────────────────────────────────────────────────

def build_poll_payload(title: str, question: str, options: List[str]) -> Dict[str, Any]:
    """
    Build a Zoom-compatible poll API payload from title, question, and options.

    Zoom API format:
    {
        "title": "...",
        "questions": [
            {
                "name": "...",
                "type": "single",
                "answers": ["...", "...", "...", "..."]
            }
        ]
    }
    """
    return {
        "title": title,
        "questions": [
            {
                "name": question,
                "type": "single",
                "answers": options[:10],  # Zoom supports up to 10 answers
            }
        ],
    }


def generate_poll(transcript: str) -> Tuple[Optional[str], Optional[str], Optional[List[str]]]:
    """
    Convenience function: fill the prompt template and return (title, question, options).
    Actual LLM call is handled by poller.py.
    This function just prepares the filled prompt string.

    Returns the filled prompt (not a tuple) for direct use with LLaMA.
    """
    clean = transcript.strip()
    if not clean:
        return None, None, None
    return POLL_PROMPT.replace("[Insert transcript here]", clean), None, None
