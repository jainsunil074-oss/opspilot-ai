"""Structure-aware chunking: split on headings/paragraphs, pack to a target size with overlap."""

from __future__ import annotations

import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(#{1,6}\s.+|[A-Z][A-Za-z0-9 /&-]{2,60}:?)$")


@dataclass(frozen=True)
class Chunk:
    index: int
    content: str
    heading: str | None


def _split_long(paragraph: str, size: int) -> list[str]:
    if len(paragraph) <= size:
        return [paragraph]
    parts: list[str] = []
    current = ""
    for sentence in re.split(r"(?<=[.!?])\s+|\n", paragraph):
        while len(sentence) > size:  # pathological single "sentence"
            parts.append(sentence[:size])
            sentence = sentence[size:]
        if current and len(current) + len(sentence) + 1 > size:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        parts.append(current)
    return parts


def _tail(text: str, overlap: int) -> str:
    tail = text[-overlap:]
    return tail[tail.find(" ") + 1 :] if " " in tail else tail


def chunk_text(text: str, size: int = 900, overlap: int = 150) -> list[Chunk]:
    if not 0 <= overlap < size:
        raise ValueError("overlap must be >= 0 and smaller than size")
    pieces: list[tuple[str, str | None]] = []
    heading: str | None = None
    for paragraph in (p.strip() for p in re.split(r"\n\s*\n", text)):
        if not paragraph:
            continue
        first_line = paragraph.split("\n", 1)[0].strip()
        if len(first_line) < 80 and _HEADING.match(first_line):
            heading = first_line.lstrip("# ").rstrip(":")
        pieces.extend((piece, heading) for piece in _split_long(paragraph, size - overlap))

    chunks: list[Chunk] = []
    buffer: list[str] = []
    buffer_heading: str | None = None
    has_new = False
    for piece, piece_heading in pieces:
        if has_new and sum(len(b) + 2 for b in buffer) + len(piece) > size:
            chunks.append(Chunk(len(chunks), "\n\n".join(buffer), buffer_heading))
            buffer = [_tail(chunks[-1].content, overlap)] if overlap else []
            has_new = False
        if not has_new:
            buffer_heading = piece_heading
        buffer.append(piece)
        has_new = True
    if has_new:
        chunks.append(Chunk(len(chunks), "\n\n".join(buffer), buffer_heading))
    return chunks
