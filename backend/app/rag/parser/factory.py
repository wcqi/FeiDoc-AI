from __future__ import annotations

from pathlib import Path

from app.rag.parser.base import BaseParser, ParsedDocument
from app.rag.parser.docx_parser import DocxParser
from app.rag.parser.markdown_parser import MarkdownParser
from app.rag.parser.pdf_parser import PDFParser
from app.rag.parser.txt_parser import TxtParser

_PARSERS: tuple[BaseParser, ...] = (
    PDFParser(),
    DocxParser(),
    MarkdownParser(),
    TxtParser(),
)

_EXT_MAP: dict[str, BaseParser] = {
    ext: parser
    for parser in _PARSERS
    for ext in parser.supported_extensions
}

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(_EXT_MAP.keys())


class ParserFactory:
    """Factory that dispatches files to the matching format parser."""

    @staticmethod
    def get_parser(file_path: str | Path) -> BaseParser:
        ext = Path(file_path).suffix.lower()
        parser = _EXT_MAP.get(ext)
        if parser is None:
            supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
            raise ValueError(
                f"Unsupported file format '{ext}'. Supported extensions: {supported}"
            )
        return parser

    @classmethod
    def parse(cls, file_path: str | Path) -> ParsedDocument:
        path = Path(file_path)
        parser = cls.get_parser(path)
        return parser.parse(path)


def parse_document(file_path: str | Path) -> ParsedDocument:
    """Convenience entry point to parse any supported document."""
    return ParserFactory.parse(file_path)
