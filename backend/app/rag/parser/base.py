from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MULTI_NEWLINES_RE = re.compile(r"\n{3,}")
_TRAILING_SPACES_RE = re.compile(r"[ \t]+\n")


def normalize_text(text: str) -> str:
    """Clean control characters and normalize newlines while keeping paragraph breaks."""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _CONTROL_CHARS_RE.sub("", cleaned)
    cleaned = _TRAILING_SPACES_RE.sub("\n", cleaned)
    cleaned = _MULTI_NEWLINES_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def read_text_with_fallback(file_path: Path) -> str:
    """Read a text file with common UTF-8 / Chinese encoding fallbacks."""
    raw = file_path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk", "utf-16", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


@dataclass(slots=True)
class ParsedBlock:
    """A logical text unit extracted from a document with location metadata."""

    text: str
    page_number: int | None = None
    heading: str | None = None
    heading_path: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ParsedDocument:
    """Structured output returned by any document parser."""

    filename: str
    file_ext: str
    blocks: list[ParsedBlock]
    total_pages: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def full_text(self) -> str:
        return "\n\n".join(block.text for block in self.blocks if block.text.strip())


class BaseParser(ABC):
    """Abstract base class for all format-specific document parsers."""

    supported_extensions: ClassVar[tuple[str, ...]] = ()

    @abstractmethod
    def parse(self, file_path: Path) -> ParsedDocument:
        """Parse a file into normalized text blocks with page/heading metadata."""
