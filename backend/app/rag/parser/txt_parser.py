from __future__ import annotations

import re
from pathlib import Path
from typing import ClassVar

from app.rag.parser.base import (
    BaseParser,
    ParsedBlock,
    ParsedDocument,
    normalize_text,
    read_text_with_fallback,
)

# Common Chinese/English plain-text section heading patterns
_TXT_HEADING_PATTERNS: tuple[tuple[int, re.Pattern[str]], ...] = (
    (1, re.compile(r"^第[一二三四五六七八九十百千0-9]+[章节篇部]\s*\S.*$")),
    (1, re.compile(r"^[一二三四五六七八九十]+、\s*\S.*$")),
    (2, re.compile(r"^\d+\.\d+\s+\S.*$")),
    (1, re.compile(r"^\d+[.、]\s*\S.*$")),
)


class TxtParser(BaseParser):
    """Plain-text (.txt) parser with encoding fallback and lightweight heading detection."""

    supported_extensions: ClassVar[tuple[str, ...]] = (".txt",)

    def parse(self, file_path: Path) -> ParsedDocument:
        if not file_path.exists():
            raise FileNotFoundError(f"TXT file not found: {file_path}")

        raw_text = read_text_with_fallback(file_path)
        lines = raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

        blocks: list[ParsedBlock] = []
        heading_stack: list[tuple[int, str]] = []
        current_lines: list[str] = []

        def flush_section() -> None:
            if not current_lines:
                return
            cleaned = normalize_text("\n".join(current_lines))
            current_lines.clear()
            if not cleaned:
                return
            path = [title for _, title in heading_stack]
            blocks.append(
                ParsedBlock(
                    text=cleaned,
                    page_number=None,
                    heading=path[-1] if path else None,
                    heading_path=path,
                )
            )

        for idx, line in enumerate(lines):
            stripped = line.strip()
            prev_blank = idx == 0 or not lines[idx - 1].strip()
            next_blank = idx == len(lines) - 1 or not lines[idx + 1].strip()
            level = self._detect_heading_level(stripped, prev_blank=prev_blank, next_blank=next_blank)

            if level is not None:
                flush_section()
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, stripped))
                current_lines.append(stripped)
            else:
                current_lines.append(line)

        flush_section()

        return ParsedDocument(
            filename=file_path.name,
            file_ext=".txt",
            blocks=blocks,
            total_pages=None,
            metadata={"title": file_path.stem},
        )

    @staticmethod
    def _detect_heading_level(
        line: str,
        *,
        prev_blank: bool,
        next_blank: bool,
    ) -> int | None:
        if not line or len(line) > 50:
            return None
        # Avoid classifying normal prose sentences as headings
        if line.endswith(("。", "！", "？", ".", "!", "?", "，", ",", ";", "；")):
            return None
        if not (prev_blank or next_blank):
            return None
        for level, pattern in _TXT_HEADING_PATTERNS:
            if pattern.match(line):
                return level
        return None
