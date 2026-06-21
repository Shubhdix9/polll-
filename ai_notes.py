# ai_notes.py — Room 76
"""
AI-powered meeting notes generator.
Produces structured summaries, key points, and action items from transcripts
using the local LLaMA model via Ollama (or falls back to simple extraction).
"""

import os
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple

import config

logger = logging.getLogger("ai_notes")

# ── Data structures ─────────────────────────────────────────────────────────────

@dataclass
class MeetingNote:
    """A single timestamped note from the meeting."""
    timestamp: str
    content: str
    tags: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "content": self.content,
            "tags": self.tags,
        }


@dataclass
class ActionItem:
    """An action item extracted from the meeting."""
    description: str
    assigned_to: Optional[str] = None
    due_date: Optional[str] = None
    priority: Optional[str] = "medium"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "description": self.description,
            "assigned_to": self.assigned_to,
            "due_date": self.due_date,
            "priority": self.priority,
        }


@dataclass
class MeetingSummary:
    """Comprehensive summary of a meeting session."""
    meeting_id: str
    date: str
    title: Optional[str] = None
    summary: Optional[str] = None
    key_points: List[str] = field(default_factory=list)
    action_items: List[ActionItem] = field(default_factory=list)
    notes: List[MeetingNote] = field(default_factory=list)
    transcript: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "meeting_id": self.meeting_id,
            "date": self.date,
            "title": self.title or "Untitled Meeting",
            "summary": self.summary or "",
            "key_points": self.key_points,
            "action_items": [a.to_dict() for a in self.action_items],
            "notes": [n.to_dict() for n in self.notes],
        }

    def save(self, file_path: str) -> None:
        """Persist meeting summary to a JSON file."""
        try:
            Path(file_path).parent.mkdir(parents=True, exist_ok=True)
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, indent=2, ensure_ascii=False)
            logger.info(f"Meeting summary saved → {file_path}")
        except Exception as e:
            logger.error(f"Error saving summary: {e}")

    def to_markdown(self) -> str:
        """Export summary as Markdown."""
        lines = [
            f"# {self.title or 'Meeting Notes'}",
            f"**Date:** {self.date}  |  **ID:** {self.meeting_id}",
            "",
        ]
        if self.summary:
            lines += ["## Summary", self.summary, ""]

        if self.key_points:
            lines.append("## Key Points")
            for pt in self.key_points:
                lines.append(f"- {pt}")
            lines.append("")

        if self.action_items:
            lines.append("## Action Items")
            for ai in self.action_items:
                who = f" *(assigned to {ai.assigned_to})*" if ai.assigned_to else ""
                due = f" *(due {ai.due_date})*" if ai.due_date else ""
                lines.append(f"- [ ] {ai.description}{who}{due}")
            lines.append("")

        if self.notes:
            lines.append("## Notes")
            for note in self.notes:
                lines.append(f"**[{note.timestamp}]** {note.content}")
            lines.append("")

        return "\n".join(lines)


# ── Prompts ─────────────────────────────────────────────────────────────────────

_NOTES_PROMPT = """
You are an expert meeting assistant. Analyze this meeting transcript and produce a structured summary.

Return ONLY a valid JSON object with this exact schema (no markdown, no other text):
{
  "title": "Brief descriptive title of this meeting",
  "summary": "2-3 sentence executive summary of what was discussed and decided",
  "key_points": [
    "First key point discussed",
    "Second key point",
    "Third key point"
  ],
  "action_items": [
    {
      "description": "What needs to be done",
      "assigned_to": "Person's name or null",
      "due_date": "Date string or null",
      "priority": "high|medium|low"
    }
  ]
}

TRANSCRIPT:
{transcript}
"""


# ── AI Notes Generator ──────────────────────────────────────────────────────────

class AINotesGenerator:
    """
    Generates structured AI-powered meeting notes from transcripts.
    Uses Ollama/LLaMA locally; falls back to rule-based extraction if unavailable.
    """

    def __init__(self, use_llama: bool = True, model: str = "llama3.2:latest"):
        self.use_llama = use_llama
        self.model = model
        self._client = None

        if use_llama:
            self._init_llama()

    def _init_llama(self):
        try:
            from openai import OpenAI
            self._client = OpenAI(base_url=config.LLAMA_HOST, api_key="ollama")
            logger.info(f"AINotesGenerator using LLaMA @ {config.LLAMA_HOST}")
        except ImportError:
            logger.warning("openai package not installed; falling back to simple notes")
            self._client = None

    def generate_notes(
        self,
        transcript: str,
        meeting_id: Optional[str] = None,
    ) -> MeetingSummary:
        """
        Generate a MeetingSummary from a meeting transcript.

        Args:
            transcript: Full meeting transcript text.
            meeting_id: Optional meeting identifier.

        Returns:
            MeetingSummary dataclass.
        """
        now = datetime.now()
        summary = MeetingSummary(
            meeting_id=meeting_id or f"meeting-{now.strftime('%Y%m%d-%H%M%S')}",
            date=now.strftime("%Y-%m-%d %H:%M"),
            transcript=transcript,
        )

        if not transcript.strip():
            summary.title = "Empty Meeting"
            summary.summary = "No transcript content to analyze."
            return summary

        if self._client and self.use_llama:
            return self._generate_with_llama(transcript, summary)
        else:
            return self._generate_simple(transcript, summary)

    def _generate_with_llama(self, transcript: str, summary: MeetingSummary) -> MeetingSummary:
        """Use LLaMA to generate rich structured notes."""
        prompt = _NOTES_PROMPT.replace("{transcript}", transcript[:4000])  # token limit

        try:
            response = self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=1200,
                response_format={"type": "json_object"},
            )
            raw = response.choices[0].message.content.strip()
            data = self._extract_json(raw)

            if data:
                summary.title = data.get("title", "Meeting Notes")
                summary.summary = data.get("summary", "")
                summary.key_points = data.get("key_points", [])
                action_items_raw = data.get("action_items", [])
                summary.action_items = [
                    ActionItem(
                        description=a.get("description", ""),
                        assigned_to=a.get("assigned_to"),
                        due_date=a.get("due_date"),
                        priority=a.get("priority", "medium"),
                    )
                    for a in action_items_raw
                    if isinstance(a, dict) and a.get("description")
                ]
                logger.info(f"LLaMA notes generated: {len(summary.key_points)} points, {len(summary.action_items)} actions")
            else:
                logger.warning("Failed to parse LLaMA notes JSON; falling back to simple extraction")
                return self._generate_simple(transcript, summary)

        except Exception as e:
            logger.error(f"LLaMA notes generation error: {e}", exc_info=True)
            return self._generate_simple(transcript, summary)

        return summary

    def _generate_simple(self, transcript: str, summary: MeetingSummary) -> MeetingSummary:
        """
        Rule-based fallback: extract sentences and detect action items.
        Works without any AI model.
        """
        sentences = [s.strip() for s in re.split(r'[.!?]+', transcript) if len(s.strip()) > 20]

        summary.title = "Meeting Notes"
        summary.summary = " ".join(sentences[:3]) if sentences else transcript[:300]
        summary.key_points = sentences[3:8] if len(sentences) > 3 else sentences

        # Simple action item detection — sentences with action keywords
        action_keywords = ("will", "should", "need to", "must", "action:", "todo:", "follow up")
        action_items = []
        for sent in sentences:
            if any(kw in sent.lower() for kw in action_keywords):
                action_items.append(ActionItem(description=sent))
        summary.action_items = action_items[:5]

        return summary

    @staticmethod
    def _extract_json(text: str) -> Optional[Dict[str, Any]]:
        """Extract a JSON object from raw LLM text."""
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        match = re.search(r'\{.*\}', text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
        return None

    def add_realtime_note(
        self,
        content: str,
        tags: Optional[List[str]] = None,
    ) -> MeetingNote:
        """Create a timestamped note for real-time logging during a session."""
        note = MeetingNote(
            timestamp=datetime.now().strftime("%H:%M:%S"),
            content=content,
            tags=tags or [],
        )
        return note
