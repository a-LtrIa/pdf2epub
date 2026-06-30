"""
Document Model — the intermediate representation between PDF extraction and EPUB generation.

This is the core abstraction of the system. Both the PDF backend (MinerU) and the EPUB builder
depend on this model, but do not depend on each other. The model captures all semantics
of an ebook: metadata, chapter hierarchy, and rich content blocks with inline formatting.

A BookDocument is the entire artifact. A Chapter is a structural unit (may nest).
A Block is a content unit at the paragraph level. Inline runs carry formatting.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Sequence


# ── Inline formatting ──────────────────────────────────────────────────────

@dataclass
class InlineRun:
    """A span of inline text with uniform formatting."""
    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    strikethrough: bool = False
    subscript: bool = False
    superscript: bool = False
    link_url: str | None = None          # Only for links
    footnote_ref: str | None = None      # Footnote identifier


# ── Block types ────────────────────────────────────────────────────────────

class BlockType(Enum):
    PARAGRAPH      = auto()
    HEADING        = auto()
    IMAGE          = auto()
    TABLE          = auto()
    CODE           = auto()
    MATH           = auto()
    HORIZONTAL_RULE = auto()
    BLOCKQUOTE     = auto()
    FOOTNOTE       = auto()              # Footnote definition (body)


@dataclass
class Block:
    """A content block at the paragraph level."""
    type: BlockType
    content: list[InlineRun] = field(default_factory=list)

    # Heading level (1-6), 0 for non-heading blocks
    heading_level: int = 0

    # Code / math raw text
    code_language: str | None = None
    code_text: str | None = None
    math_text: str | None = None

    # Image
    image_path: str | None = None        # Local filesystem path
    image_data: bytes | None = None      # In-memory bytes
    image_mime: str | None = None
    image_alt: str = ""
    image_caption: str | None = None

    # Table
    table_headers: list[str] | None = None
    table_rows: list[list[str]] | None = None

    # Blockquote attribution (optional)
    quote_attribution: str | None = None

    # Footnote identifier (for FOOTNOTE type blocks)
    footnote_id: str | None = None


# ── Chapter hierarchy ──────────────────────────────────────────────────────

@dataclass
class Chapter:
    """A structural unit in the book. May nest recursively."""
    title: str
    level: int = 1                        # 1 = top-level (chapter), 2 = section, 3 = subsection…
    blocks: list[Block] = field(default_factory=list)
    children: list[Chapter] = field(default_factory=list)


@dataclass
class BookMetadata:
    """Bibliographic metadata extracted from the PDF."""
    title: str = "Untitled"
    authors: list[str] = field(default_factory=list)
    language: str = "zh-CN"
    subject: str | None = None
    isbn: str | None = None
    publisher: str | None = None
    cover_image: bytes | None = None
    cover_mime: str | None = None


@dataclass
class BookDocument:
    """The complete intermediate representation of an ebook.

    Both the PDF backend (extraction) and the EPUB builder consume/produce this.
    """
    metadata: BookMetadata
    chapters: list[Chapter]
    pages_processed: int = 0
    warnings: list[str] = field(default_factory=list)

    def total_blocks(self) -> int:
        """Count all blocks recursively across all chapters."""
        def _count(c: Chapter) -> int:
            n = len(c.blocks)
            for child in c.children:
                n += _count(child)
            return n
        return sum(_count(ch) for ch in self.chapters)

    def footnote_bodies(self) -> dict[str, Block]:
        """Gather all footnote-definition blocks in the document.
        Returns a dict keyed by footnote_id."""
        result: dict[str, Block] = {}
        def _walk(c: Chapter):
            for b in c.blocks:
                if b.type == BlockType.FOOTNOTE and b.footnote_id:
                    result[b.footnote_id] = b
            for child in c.children:
                _walk(child)
        for ch in self.chapters:
            _walk(ch)
        return result


# ── Inline formatting helpers ──────────────────────────────────────────────

def plain_text(text: str) -> list[InlineRun]:
    """Create a plain (unformatted) inline run."""
    return [InlineRun(text=text)]


def bold_text(text: str) -> list[InlineRun]:
    return [InlineRun(text=text, bold=True)]


def italic_text(text: str) -> list[InlineRun]:
    return [InlineRun(text=text, italic=True)]


def code_text(text: str, language: str | None = None) -> Block:
    return Block(type=BlockType.CODE, code_language=language, code_text=text)


def math_text(text: str) -> Block:
    return Block(type=BlockType.MATH, math_text=text)


def image_block(path: str, alt: str = "", caption: str | None = None) -> Block:
    return Block(type=BlockType.IMAGE, image_path=path, image_alt=alt, image_caption=caption)


def heading(text: str, level: int = 2) -> Block:
    return Block(type=BlockType.HEADING, content=plain_text(text), heading_level=level)


def paragraph(runs: list[InlineRun] | None = None) -> Block:
    return Block(type=BlockType.PARAGRAPH, content=runs or [])
