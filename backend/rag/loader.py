"""Markdown-aware chunking for the local testing knowledge base."""
from __future__ import annotations

import re
from dataclasses import dataclass

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


@dataclass
class ChunkDraft:
    heading: str
    content: str


def _split_long_text(text: str, max_chars: int, overlap: int) -> list[str]:
    text = text.strip()
    if len(text) <= max_chars:
        return [text] if text else []
    pieces: list[str] = []
    start = 0
    step = max(1, max_chars - overlap)
    while start < len(text):
        piece = text[start:start + max_chars].strip()
        if piece:
            pieces.append(piece)
        if start + max_chars >= len(text):
            break
        start += step
    return pieces


def chunk_markdown(text: str, max_chars: int = 400, overlap: int = 80) -> list[ChunkDraft]:
    """Split markdown by headings, then sliding-window long sections.

    Heading path is preserved so every chunk is self-describing for retrieval citations.
    """
    sections: list[tuple[str, str]] = []
    heading_stack: list[tuple[int, str]] = []
    buffer: list[str] = []

    def flush() -> None:
        body = "\n".join(buffer).strip()
        if body:
            heading = " / ".join(title for _, title in heading_stack) or "正文"
            sections.append((heading, body))
        buffer.clear()

    for line in text.splitlines():
        match = _HEADING_RE.match(line)
        if match:
            flush()
            level = len(match.group(1))
            title = match.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, title))
        else:
            buffer.append(line)
    flush()

    drafts: list[ChunkDraft] = []
    for heading, body in sections:
        for piece in _split_long_text(body, max_chars, overlap):
            drafts.append(ChunkDraft(heading=heading, content=piece))
    return drafts