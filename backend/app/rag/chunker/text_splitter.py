from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.rag.parser.base import ParsedBlock, ParsedDocument

_CJK_SENTENCE_ENDINGS = frozenset("。！？；")
_ASCII_SENTENCE_ENDINGS = frozenset(".!?;")
_CLAUSE_PUNCTUATION = frozenset("，、：")
_CLOSING_WRAPPERS = frozenset("”’\"'）)]】》」』")


@dataclass(slots=True)
class TextChunk:
    """A single document chunk ready for embedding and vector storage."""

    doc_id: str
    filename: str
    chunk_index: int
    text: str
    page_number: int | None = None
    heading: str | None = None
    heading_path: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def char_count(self) -> int:
        return len(self.text)


class SmartTextChunker:
    """Character-budget chunker with overlap that prefers paragraph & sentence boundaries."""

    def __init__(
        self,
        chunk_size: int = 500,
        chunk_overlap: int = 100,
        min_chunk_ratio: float = 0.4,
    ) -> None:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be a positive integer.")
        if chunk_overlap < 0 or chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap must satisfy 0 <= chunk_overlap < chunk_size.")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.min_chunk_ratio = min_chunk_ratio

    def split_text(self, text: str) -> list[str]:
        """Split a plain-text string into overlapping chunks honoring natural boundaries."""
        cleaned = text.strip()
        if not cleaned:
            return []
        if len(cleaned) <= self.chunk_size:
            return [cleaned]

        chunks: list[str] = []
        n = len(cleaned)
        start = 0

        while start < n:
            # Skip leading whitespace on subsequent chunks
            while start < n and cleaned[start].isspace():
                start += 1
            if start >= n:
                break

            target_end = min(start + self.chunk_size, n)
            if target_end == n:
                tail = cleaned[start:n].strip()
                if tail:
                    chunks.append(tail)
                break

            # Ensure each split makes meaningful forward progress beyond overlap
            min_end = start + max(self.chunk_overlap + 1, int(self.chunk_size * self.min_chunk_ratio))
            min_end = min(min_end, target_end)

            end = self._find_best_split_point(cleaned, start=start, min_end=min_end, max_end=target_end)
            piece = cleaned[start:end].strip()
            if piece:
                chunks.append(piece)

            if self.chunk_overlap == 0:
                start = end
                continue

            raw_next_start = max(start + 1, end - self.chunk_overlap)
            next_start = self._align_overlap_start(cleaned, raw_start=raw_next_start, limit_end=end)
            start = max(start + 1, next_start)

        return chunks

    def split_document(self, parsed_doc: ParsedDocument, doc_id: str) -> list[TextChunk]:
        """Split a ParsedDocument into indexed TextChunks while preserving page & heading metadata."""
        merged_blocks = self._coalesce_blocks(parsed_doc.blocks)
        results: list[TextChunk] = []
        chunk_index = 0

        for block in merged_blocks:
            pieces = self.split_text(block.text)
            for piece in pieces:
                results.append(
                    TextChunk(
                        doc_id=str(doc_id),
                        filename=parsed_doc.filename,
                        chunk_index=chunk_index,
                        text=piece,
                        page_number=block.page_number,
                        heading=block.heading,
                        heading_path=list(block.heading_path),
                        metadata=dict(block.metadata),
                    )
                )
                chunk_index += 1

        return results

    @staticmethod
    def _coalesce_blocks(blocks: list[ParsedBlock]) -> list[ParsedBlock]:
        """Merge adjacent blocks that share identical page & heading metadata."""
        coalesced: list[ParsedBlock] = []
        for block in blocks:
            text = block.text.strip()
            if not text:
                continue
            if coalesced:
                prev = coalesced[-1]
                if (
                    prev.page_number == block.page_number
                    and prev.heading == block.heading
                    and prev.heading_path == block.heading_path
                ):
                    prev.text = f"{prev.text}\n\n{text}"
                    continue
            coalesced.append(
                ParsedBlock(
                    text=text,
                    page_number=block.page_number,
                    heading=block.heading,
                    heading_path=list(block.heading_path),
                    metadata=dict(block.metadata),
                )
            )
        return coalesced

    def _find_best_split_point(self, text: str, *, start: int, min_end: int, max_end: int) -> int:
        """Select the highest-priority natural boundary inside [min_end, max_end]."""
        window = text[min_end:max_end]

        # Priority 1: Paragraph break (\n\n)
        para_idx = window.rfind("\n\n")
        if para_idx != -1:
            return min_end + para_idx + 2

        # Priority 2: Line break (\n)
        nl_idx = window.rfind("\n")
        if nl_idx != -1:
            return min_end + nl_idx + 1

        # Priority 3: Sentence endings (Chinese or English)
        for pos in range(max_end - 1, min_end - 1, -1):
            ch = text[pos]
            if ch in _CJK_SENTENCE_ENDINGS:
                end_pos = pos + 1
                while end_pos < max_end and text[end_pos] in _CLOSING_WRAPPERS:
                    end_pos += 1
                return end_pos
            if ch in _ASCII_SENTENCE_ENDINGS:
                next_pos = pos + 1
                # Avoid splitting decimals (e.g. 3.14) or identifiers (e.g. v1.2)
                if next_pos >= len(text) or text[next_pos].isspace() or text[next_pos] in _CLOSING_WRAPPERS:
                    end_pos = next_pos
                    while end_pos < max_end and text[end_pos] in _CLOSING_WRAPPERS:
                        end_pos += 1
                    return end_pos

        # Priority 4: Clause punctuation
        for pos in range(max_end - 1, min_end - 1, -1):
            ch = text[pos]
            if ch in _CLAUSE_PUNCTUATION:
                return pos + 1
            if ch == "," and (pos + 1 >= len(text) or text[pos + 1].isspace()):
                return pos + 1

        # Priority 5: Whitespace boundary
        for pos in range(max_end - 1, min_end - 1, -1):
            if text[pos].isspace():
                return pos + 1

        # Fallback: hard character limit
        return max_end

    def _align_overlap_start(self, text: str, *, raw_start: int, limit_end: int) -> int:
        """Nudge overlap start slightly forward to avoid starting mid-word or on stray punctuation."""
        if raw_start >= limit_end:
            return raw_start

        # If raw_start lands right inside an ASCII word, advance to next whitespace/punctuation
        pos = raw_start
        search_cap = min(limit_end - 1, raw_start + max(16, int(self.chunk_overlap * 0.35)))

        # Prefer starting right after a paragraph/line/sentence boundary near raw_start
        for idx in range(raw_start, search_cap):
            ch = text[idx]
            if ch == "\n":
                candidate = idx + 1
                while candidate < limit_end and text[candidate].isspace():
                    candidate += 1
                if candidate < limit_end:
                    return candidate
            if ch in _CJK_SENTENCE_ENDINGS:
                candidate = idx + 1
                while candidate < limit_end and (
                    text[candidate] in _CLOSING_WRAPPERS or text[candidate].isspace()
                ):
                    candidate += 1
                if candidate < limit_end:
                    return candidate

        # Otherwise avoid splitting in the middle of an ASCII alphanumeric token
        if pos > 0 and text[pos - 1].isascii() and text[pos - 1].isalnum() and text[pos].isascii() and text[pos].isalnum():
            while pos < search_cap and text[pos].isascii() and text[pos].isalnum():
                pos += 1

        while pos < limit_end and text[pos].isspace():
            pos += 1
        return pos if pos < limit_end else raw_start
