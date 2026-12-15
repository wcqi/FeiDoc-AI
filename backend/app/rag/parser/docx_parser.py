from __future__ import annotations

import re
from pathlib import Path
from typing import ClassVar

from docx import Document
from docx.oxml.ns import qn
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from app.rag.parser.base import BaseParser, ParsedBlock, ParsedDocument, normalize_text

_HEADING_STYLE_RE = re.compile(r"^(?:heading|标题)\s*(\d+)$", re.IGNORECASE)


class DocxParser(BaseParser):
    """Word (.docx) parser preserving heading hierarchy, tables, and page breaks."""

    supported_extensions: ClassVar[tuple[str, ...]] = (".docx",)

    def parse(self, file_path: Path) -> ParsedDocument:
        if not file_path.exists():
            raise FileNotFoundError(f"DOCX file not found: {file_path}")

        doc = Document(str(file_path))
        blocks: list[ParsedBlock] = []

        heading_stack: list[tuple[int, str]] = []
        current_page = 1
        has_page_breaks = False

        buffer_parts: list[str] = []
        buffer_page: int = current_page
        buffer_heading_path: list[str] = []

        def flush_buffer() -> None:
            if not buffer_parts:
                return
            merged = normalize_text("\n\n".join(buffer_parts))
            buffer_parts.clear()
            if not merged:
                return
            blocks.append(
                ParsedBlock(
                    text=merged,
                    page_number=buffer_page if has_page_breaks else 1,
                    heading=buffer_heading_path[-1] if buffer_heading_path else None,
                    heading_path=list(buffer_heading_path),
                )
            )

        for child in doc.element.body.iterchildren():
            if isinstance(child, CT_P):
                para = Paragraph(child, doc)
                page_breaks_before = self._count_page_breaks(child)
                if page_breaks_before > 0:
                    flush_buffer()
                    has_page_breaks = True
                    current_page += page_breaks_before
                    buffer_page = current_page

                text = normalize_text(para.text)
                if not text:
                    continue

                heading_level = self._detect_heading_level(para)
                if heading_level is not None:
                    flush_buffer()
                    while heading_stack and heading_stack[-1][0] >= heading_level:
                        heading_stack.pop()
                    heading_stack.append((heading_level, text))
                    buffer_page = current_page
                    buffer_heading_path = [title for _, title in heading_stack]
                    # Keep the heading text at the start of its section so short
                    # heading-only sections are not silently dropped.
                    buffer_parts.append(text)
                else:
                    if not buffer_parts:
                        buffer_page = current_page
                        buffer_heading_path = [title for _, title in heading_stack]
                    buffer_parts.append(text)

            elif isinstance(child, CT_Tbl):
                table = Table(child, doc)
                table_text = self._extract_table_text(table)
                if table_text:
                    if not buffer_parts:
                        buffer_page = current_page
                        buffer_heading_path = [title for _, title in heading_stack]
                    buffer_parts.append(table_text)

        flush_buffer()

        core_title = (doc.core_properties.title or "").strip() if doc.core_properties else ""
        return ParsedDocument(
            filename=file_path.name,
            file_ext=".docx",
            blocks=blocks,
            total_pages=current_page if has_page_breaks else (1 if blocks else 0),
            metadata={
                "title": core_title or file_path.stem,
                "author": (doc.core_properties.author or "").strip() or None
                if doc.core_properties
                else None,
            },
        )

    @staticmethod
    def _detect_heading_level(para: Paragraph) -> int | None:
        style_name = (para.style.name or "").strip() if para.style else ""
        if style_name.lower() in {"title", "主标题", "文档标题"}:
            return 0
        match = _HEADING_STYLE_RE.match(style_name)
        if match:
            return int(match.group(1))

        # Check XML outlineLvl (0-based in OOXML)
        p_pr = para._p.pPr
        if p_pr is not None:
            outline = p_pr.find(qn("w:outlineLvl"))
            if outline is not None:
                val = outline.get(qn("w:val"))
                if val is not None and val.isdigit():
                    return int(val) + 1
        return None

    @staticmethod
    def _count_page_breaks(paragraph_el: CT_P) -> int:
        breaks = 0
        for br in paragraph_el.findall(f".//{qn('w:br')}"):
            if br.get(qn("w:type")) == "page":
                breaks += 1
        breaks += len(paragraph_el.findall(f".//{qn('w:lastRenderedPageBreak')}"))
        return breaks

    @staticmethod
    def _extract_table_text(table: Table) -> str:
        rows_text: list[str] = []
        for row in table.rows:
            cells = [normalize_text(cell.text).replace("\n", " ") for cell in row.cells]
            if any(cells):
                rows_text.append(" | ".join(cells))
        return "\n".join(rows_text)
