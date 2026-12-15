from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import ClassVar

import pymupdf

from app.rag.parser.base import BaseParser, ParsedBlock, ParsedDocument, normalize_text


class PDFParser(BaseParser):
    """PDF document parser powered by PyMuPDF with page & heading metadata."""

    supported_extensions: ClassVar[tuple[str, ...]] = (".pdf",)

    def parse(self, file_path: Path) -> ParsedDocument:
        if not file_path.exists():
            raise FileNotFoundError(f"PDF file not found: {file_path}")

        blocks: list[ParsedBlock] = []
        with pymupdf.open(str(file_path)) as doc:
            total_pages = len(doc)
            pdf_meta = doc.metadata or {}
            doc_title = (pdf_meta.get("title") or "").strip() or None

            toc_by_page = self._index_toc_by_page(doc.get_toc(simple=True))
            heading_stack: list[tuple[int, str]] = []

            for page_idx in range(total_pages):
                page_number = page_idx + 1
                page = doc.load_page(page_idx)

                # Update active heading stack from PDF TOC bookmarks on this page.
                if page_number in toc_by_page:
                    for level, title in toc_by_page[page_number]:
                        while heading_stack and heading_stack[-1][0] >= level:
                            heading_stack.pop()
                        heading_stack.append((level, title))

                # Extract text preserving paragraph flow across blocks.
                raw_text = self._extract_page_text(page)
                cleaned_text = normalize_text(raw_text)
                if not cleaned_text:
                    continue

                heading_path = [title for _, title in heading_stack]
                current_heading = heading_path[-1] if heading_path else None

                # If PDF has no TOC bookmarks, infer heading from larger font spans on page.
                if current_heading is None:
                    inferred = self._infer_page_heading(page)
                    if inferred:
                        current_heading = inferred
                        heading_path = [inferred]
                    elif doc_title:
                        current_heading = doc_title
                        heading_path = [doc_title]

                blocks.append(
                    ParsedBlock(
                        text=cleaned_text,
                        page_number=page_number,
                        heading=current_heading,
                        heading_path=heading_path,
                    )
                )

        return ParsedDocument(
            filename=file_path.name,
            file_ext=".pdf",
            blocks=blocks,
            total_pages=total_pages,
            metadata={
                "title": doc_title or file_path.stem,
                "author": (pdf_meta.get("author") or "").strip() or None,
            },
        )

    @staticmethod
    def _index_toc_by_page(
        toc: list[list[object]],
    ) -> dict[int, list[tuple[int, str]]]:
        indexed: dict[int, list[tuple[int, str]]] = defaultdict(list)
        for entry in toc:
            if len(entry) < 3:
                continue
            level, title, page_num = int(entry[0]), str(entry[1]).strip(), int(entry[2])
            if title and page_num >= 1:
                indexed[page_num].append((level, title))
        return indexed

    @staticmethod
    def _extract_page_text(page: pymupdf.Page) -> str:
        # Reading text blocks in visual reading order preserves paragraph breaks cleanly.
        text_blocks = page.get_text("blocks", sort=True)
        paragraphs: list[str] = []
        for block in text_blocks:
            # block tuple: (x0, y0, x1, y1, text, block_no, block_type)
            if len(block) >= 7 and block[6] != 0:
                continue
            content = str(block[4]).strip()
            if content:
                paragraphs.append(content)
        if paragraphs:
            return "\n\n".join(paragraphs)
        return page.get_text("text")

    @staticmethod
    def _infer_page_heading(page: pymupdf.Page) -> str | None:
        """Heuristic heading detector using dominant font sizes when TOC is absent."""
        page_dict = page.get_text("dict")
        line_candidates: list[tuple[float, str]] = []
        all_sizes: list[float] = []

        for block in page_dict.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                spans = [s for s in line.get("spans", []) if str(s.get("text", "")).strip()]
                if not spans:
                    continue
                line_text = "".join(str(s.get("text", "")) for s in spans).strip()
                max_size = max(float(s.get("size", 0.0)) for s in spans)
                for s in spans:
                    size = float(s.get("size", 0.0))
                    if size > 0:
                        all_sizes.append(size)
                if line_text:
                    line_candidates.append((max_size, line_text))

        if not all_sizes or not line_candidates:
            return None

        body_size = median(all_sizes)
        for size, text in line_candidates:
            if size >= body_size * 1.25 and 2 <= len(text) <= 80:
                return text
        return None
