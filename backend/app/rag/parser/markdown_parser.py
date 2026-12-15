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

_ATX_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^(`{3,}|~{3,})")
_SETEXT_H1_RE = re.compile(r"^={3,}\s*$")
_SETEXT_H2_RE = re.compile(r"^-{3,}\s*$")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]+\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_INLINE_EMPHASIS_RE = re.compile(r"(\*\*|__)(.+?)\1")


class MarkdownParser(BaseParser):
    """Markdown parser that tracks hierarchical headings while extracting plain text."""

    supported_extensions: ClassVar[tuple[str, ...]] = (".md", ".markdown")

    def parse(self, file_path: Path) -> ParsedDocument:
        if not file_path.exists():
            raise FileNotFoundError(f"Markdown file not found: {file_path}")

        raw_text = read_text_with_fallback(file_path)
        frontmatter, body = self._strip_frontmatter(raw_text)

        lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        blocks: list[ParsedBlock] = []
        heading_stack: list[tuple[int, str]] = []
        current_lines: list[str] = []
        in_code_fence = False
        fence_marker = ""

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

        idx = 0
        while idx < len(lines):
            line = lines[idx]
            stripped = line.strip()

            fence_match = _FENCE_RE.match(stripped)
            if fence_match:
                marker = fence_match.group(1)[0]
                if not in_code_fence:
                    in_code_fence = True
                    fence_marker = marker
                elif marker == fence_marker:
                    in_code_fence = False
                    fence_marker = ""
                idx += 1
                continue

            if not in_code_fence:
                atx_match = _ATX_HEADING_RE.match(stripped)
                if atx_match:
                    flush_section()
                    level = len(atx_match.group(1))
                    title = self._clean_inline_markdown(atx_match.group(2).strip())
                    while heading_stack and heading_stack[-1][0] >= level:
                        heading_stack.pop()
                    heading_stack.append((level, title))
                    idx += 1
                    continue

                # Setext-style headings (Title followed by === or ---)
                if (
                    stripped
                    and idx + 1 < len(lines)
                    and (
                        _SETEXT_H1_RE.match(lines[idx + 1].strip())
                        or _SETEXT_H2_RE.match(lines[idx + 1].strip())
                    )
                ):
                    flush_section()
                    level = 1 if _SETEXT_H1_RE.match(lines[idx + 1].strip()) else 2
                    title = self._clean_inline_markdown(stripped)
                    while heading_stack and heading_stack[-1][0] >= level:
                        heading_stack.pop()
                    heading_stack.append((level, title))
                    idx += 2
                    continue

                current_lines.append(self._clean_inline_markdown(line))
            else:
                current_lines.append(line)

            idx += 1

        flush_section()

        title = frontmatter.get("title") or (
            blocks[0].heading if blocks and blocks[0].heading else file_path.stem
        )
        return ParsedDocument(
            filename=file_path.name,
            file_ext=file_path.suffix.lower(),
            blocks=blocks,
            total_pages=None,
            metadata={"title": title, **frontmatter},
        )

    @staticmethod
    def _strip_frontmatter(text: str) -> tuple[dict[str, str], str]:
        if not text.startswith("---\n") and not text.startswith("---\r\n"):
            return {}, text
        lines = text.replace("\r\n", "\n").split("\n")
        meta: dict[str, str] = {}
        for i in range(1, min(len(lines), 100)):
            if lines[i].strip() == "---":
                for row in lines[1:i]:
                    if ":" in row:
                        k, v = row.split(":", 1)
                        meta[k.strip().lower()] = v.strip().strip("\"'")
                return meta, "\n".join(lines[i + 1 :])
        return {}, text

    @staticmethod
    def _clean_inline_markdown(line: str) -> str:
        # Remove blockquote '>' prefix while keeping content
        cleaned = re.sub(r"^\s*>\s?", "", line)
        cleaned = _IMAGE_RE.sub(r"\1", cleaned)
        cleaned = _LINK_RE.sub(r"\1", cleaned)
        cleaned = _INLINE_EMPHASIS_RE.sub(r"\2", cleaned)
        return cleaned
