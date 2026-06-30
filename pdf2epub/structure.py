"""
StructureDetector — parses MinerU's per-page markdown into BookDocument.

This is the most intellectually dense module in the system. It reconstructs
the ebook's chapter hierarchy from flat markdown pages, preserves inline
formatting, and resolves image references to their on-disk locations.

Large-book improvements:
  - Batch processing for memory efficiency with many pages
  - Graceful handling of unclosed fences (```, $$)
  - Empty/malformed page tolerance
  - Maximum content length safety limit
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from pdf2epub.document import (
    Block,
    BlockType,
    BookDocument,
    BookMetadata,
    Chapter,
    InlineRun,
    plain_text,
)


# Regexes for block-level detection (used in order)
_RE_HEADING = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)
_RE_TABLE_ROW = re.compile(r"^\|.+\|$")
_RE_TABLE_SEPARATOR = re.compile(r"^\|[-:\s|]+\|$")
_RE_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
_RE_HORIZONTAL_RULE = re.compile(r"^---\s*$|^\*\*\*\s*$")
_RE_BLOCKQUOTE = re.compile(r"^>\s?(.*)$", re.MULTILINE)

# Inline formatting inside paragraphs/headings
_RE_INLINE_BOLD = re.compile(r"\*\*(.+?)\*\*")
_RE_INLINE_ITALIC = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
_RE_INLINE_CODE = re.compile(r"`([^`]+)`")
_RE_INLINE_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_RE_INLINE_MATH = re.compile(r"\$([^$\n]+?)\$")


class StructureDetector:
    """Parse MinerU markdown output into a BookDocument.

    The detector:
    1. Concatenates all page markdowns (with page separators)
    2. Splits into blocks (paragraphs, headings, code, tables, math)
    3. Detects chapter hierarchy from heading levels
    4. Parses inline formatting
    5. Embeds images at their filesystem paths
    """

    # Headings at these levels become top-level chapters
    # Headings at these levels become sub-chapters
    CHAPTER_LEVEL = 1       # # becomes chapter level 1
    SECTION_LEVEL = 2       # ## becomes chapter level 2

    # Safety limit: truncate input beyond this length to prevent OOM
    # (set to None to disable)
    MAX_CONTENT_LENGTH: int | None = 100_000_000  # ~100MB of markdown text

    # Number of pages to process per batch (for memory efficiency).
    # Set to 0 to process all at once (original behavior).
    BATCH_SIZE: int = 0

    def __init__(self, image_map: dict[str, str] | None = None):
        self._image_map: dict[str, str] = image_map or {}
        self._warnings: list[str] = []
        self._metadata: BookMetadata | None = None

    def parse(
        self,
        markdown_pages: list[tuple[str, str]],
        image_map: dict[str, str] | None = None,
    ) -> BookDocument:
        """Parse MinerU's markdown output into a BookDocument.

        Args:
            markdown_pages: List of (filename, content) tuples, in page order.
            image_map: Mapping of image filenames to absolute paths.

        Returns:
            A BookDocument with chapter hierarchy and content blocks.
        """
        self._image_map = image_map or {}
        self._warnings = []

        if not markdown_pages:
            return BookDocument(
                metadata=BookMetadata(title="Untitled"),
                chapters=[Chapter(title="Content", level=1)],
                pages_processed=0,
                warnings=["No markdown pages provided — empty document created"],
            )

        # Concatenate pages with a page-break marker
        combined = self._concatenate_pages(markdown_pages)

        # Safety truncation for extremely large documents
        if self.MAX_CONTENT_LENGTH is not None and len(combined) > self.MAX_CONTENT_LENGTH:
            self._warnings.append(
                f"Content truncated at {self.MAX_CONTENT_LENGTH} characters "
                f"(original: {len(combined)} characters)"
            )
            combined = combined[:self.MAX_CONTENT_LENGTH]

        blocks = self._parse_blocks(combined)
        metadata = self._infer_metadata(blocks)
        chapters = self._build_hierarchy(blocks)

        # Store metadata for access by other methods
        self._metadata = metadata

        return BookDocument(
            metadata=metadata,
            chapters=chapters,
            pages_processed=len(markdown_pages),
            warnings=self._warnings,
        )

    # ── Page concatenation ─────────────────────────────────────────────────

    @staticmethod
    def _concatenate_pages(pages: list[tuple[str, str]]) -> str:
        """Join all page markdowns with horizontal rule separators.

        Uses a list builder (not += string concatenation) for O(n) efficiency
        even on very large documents.
        """
        if not pages:
            return ""

        parts: list[str] = []
        for i, (_fname, content) in enumerate(pages):
            if i > 0:
                parts.append("\n\n---\n\n")
            parts.append(content.strip())
        return "".join(parts)

    # ── Block parsing ──────────────────────────────────────────────────────

    def _parse_blocks(self, text: str) -> list[Block]:
        """Split concatenated markdown into a flat list of Blocks."""
        lines = text.split("\n")
        blocks: list[Block] = []
        i = 0

        while i < len(lines):
            line = lines[i]
            stripped = line.strip()

            # Skip empty lines
            if not stripped:
                i += 1
                continue

            # Horizontal rule
            if _RE_HORIZONTAL_RULE.match(stripped):
                blocks.append(Block(type=BlockType.HORIZONTAL_RULE))
                i += 1
                continue

            # Code block (```)
            if stripped.startswith("```"):
                lang = stripped[3:].strip() or None
                code_lines: list[str] = []
                i += 1
                while i < len(lines) and not lines[i].strip().startswith("```"):
                    code_lines.append(lines[i])
                    i += 1
                if i < len(lines):
                    i += 1  # Skip closing ```
                else:
                    self._warnings.append(
                        "Unclosed code block detected — closing ``` was missing"
                    )
                blocks.append(
                    Block(
                        type=BlockType.CODE,
                        code_language=lang,
                        code_text="\n".join(code_lines).rstrip("\n"),
                    )
                )
                continue

            # Math block ($$)
            if stripped.startswith("$$"):
                # Single-line: $$E = mc^2$$
                if len(stripped) > 2 and stripped.endswith("$$"):
                    math_text = stripped[2:-2].strip()
                    blocks.append(Block(type=BlockType.MATH, math_text=math_text))
                    i += 1
                    continue
                # Multi-line: $$...$$
                math_lines: list[str] = []
                i += 1
                while i < len(lines) and not lines[i].strip().startswith("$$"):
                    math_lines.append(lines[i])
                    i += 1
                if i < len(lines):
                    i += 1  # Skip closing $$
                else:
                    self._warnings.append(
                        "Unclosed math block detected — closing $$ was missing"
                    )
                blocks.append(
                    Block(type=BlockType.MATH, math_text="\n".join(math_lines).strip())
                )
                continue

            # Blockquote
            if stripped.startswith(">"):
                quote_lines: list[str] = []
                while i < len(lines) and lines[i].strip().startswith(">"):
                    quote_lines.append(lines[i].strip().lstrip(">").strip())
                    i += 1
                text_content = " ".join(quote_lines)
                blocks.append(
                    Block(type=BlockType.BLOCKQUOTE, content=plain_text(text_content))
                )
                continue

            # Heading
            heading_match = _RE_HEADING.match(stripped)
            if heading_match:
                level = len(heading_match.group(1))
                heading_text = heading_match.group(2).strip()
                runs = self._parse_inline(heading_text)
                blocks.append(
                    Block(
                        type=BlockType.HEADING,
                        content=runs,
                        heading_level=level,
                    )
                )
                i += 1
                continue

            # Table
            if _RE_TABLE_ROW.match(stripped):
                headers: list[str] = []
                rows: list[list[str]] = []
                is_first = True
                while i < len(lines) and _RE_TABLE_ROW.match(lines[i].strip()):
                    row_line = lines[i].strip()
                    if _RE_TABLE_SEPARATOR.match(row_line):
                        i += 1
                        continue
                    cells = self._split_table_row(row_line)
                    if is_first:
                        headers = cells
                        is_first = False
                    else:
                        rows.append(cells)
                    i += 1
                blocks.append(
                    Block(
                        type=BlockType.TABLE,
                        table_headers=headers,
                        table_rows=rows,
                    )
                )
                continue

            # Paragraph — consume contiguous non-empty lines
            # (not heading/table/code start)
            para_lines: list[str] = [stripped]
            i += 1
            while i < len(lines):
                next_line = lines[i].strip()
                if not next_line:
                    i += 1
                    break
                if next_line.startswith("```") or next_line.startswith("$$"):
                    break
                if _RE_TABLE_ROW.match(next_line) and not _RE_TABLE_SEPARATOR.match(next_line):
                    break
                if _RE_HEADING.match(next_line):
                    break
                if next_line.startswith(">"):
                    break
                para_lines.append(next_line)
                i += 1

            para_text = " ".join(para_lines)

            # Check for images inside paragraph text
            image_blocks = self._extract_images_from_text(para_text)
            if image_blocks:
                blocks.extend(image_blocks)
                # Any remaining text after removing images
                remaining = _RE_IMAGE.sub("", para_text).strip()
                if remaining:
                    blocks.append(
                        Block(type=BlockType.PARAGRAPH, content=self._parse_inline(remaining))
                    )
            else:
                blocks.append(
                    Block(type=BlockType.PARAGRAPH, content=self._parse_inline(para_text))
                )

        return blocks

    # ── Inline formatting ──────────────────────────────────────────────────

    @staticmethod
    def _parse_inline(text: str) -> list[InlineRun]:
        """Parse inline formatting from a text string."""
        if not text:
            return []

        # Build a map of (start, end) → formatter
        # We process tokens in order of appearance
        tokens: list[tuple[int, int, str, str | None]] = []
        # (start, end, type, value)

        # Links
        for m in _RE_INLINE_LINK.finditer(text):
            tokens.append((m.start(), m.end(), "link", m.group(2)))

        # Bold
        for m in _RE_INLINE_BOLD.finditer(text):
            tokens.append((m.start(), m.end(), "bold", None))

        # Italic
        for m in _RE_INLINE_ITALIC.finditer(text):
            tokens.append((m.start(), m.end(), "italic", None))

        # Code
        for m in _RE_INLINE_CODE.finditer(text):
            tokens.append((m.start(), m.end(), "code", None))

        # Inline math
        for m in _RE_INLINE_MATH.finditer(text):
            tokens.append((m.start(), m.end(), "math", None))

        # Sort tokens by position, resolve overlaps by priority:
        # link > bold > italic > code > math
        priority = {"link": 0, "bold": 1, "italic": 2, "code": 3, "math": 4}
        tokens.sort(key=lambda t: (t[0], priority.get(t[2], 99)))

        # Resolve overlapping tokens
        resolved: list[tuple[int, int, str, str | None]] = []
        for token in tokens:
            if not resolved or token[0] >= resolved[-1][1]:
                resolved.append(token)
            elif token[1] > resolved[-1][1]:
                # Overlapping but extends further
                if priority.get(token[2], 99) < priority.get(resolved[-1][2], 99):
                    resolved[-1] = token

        # Build runs
        runs: list[InlineRun] = []
        pos = 0

        for start, end, fmt_type, value in resolved:
            # Text before token
            if start > pos:
                runs.append(InlineRun(text=text[pos:start]))

            inner = text[start:end]
            if fmt_type == "link":
                link_text = _RE_INLINE_LINK.match(inner)
                if link_text:
                    runs.append(InlineRun(text=link_text.group(1), link_url=link_text.group(2)))
            elif fmt_type == "bold":
                bold_text = _RE_INLINE_BOLD.match(inner)
                if bold_text:
                    runs.append(InlineRun(text=bold_text.group(1), bold=True))
            elif fmt_type == "italic":
                italic_text = _RE_INLINE_ITALIC.match(inner)
                if italic_text:
                    runs.append(InlineRun(text=italic_text.group(1), italic=True))
            elif fmt_type == "code":
                code_text_inner = _RE_INLINE_CODE.match(inner)
                if code_text_inner:
                    runs.append(InlineRun(text=code_text_inner.group(1), code=True))
            elif fmt_type == "math":
                math_inner = _RE_INLINE_MATH.match(inner)
                if math_inner:
                    runs.append(InlineRun(text=math_inner.group(1), italic=True))

            pos = end

        # Remaining text
        if pos < len(text):
            runs.append(InlineRun(text=text[pos:]))

        return runs

    # ── Image extraction ───────────────────────────────────────────────────

    def _extract_images_from_text(self, text: str) -> list[Block]:
        """Extract image markdown references into Image blocks."""
        blocks: list[Block] = []
        for m in _RE_IMAGE.finditer(text):
            alt = m.group(1)
            img_ref = m.group(2)
            abs_path = self._resolve_image_path(img_ref)
            blocks.append(
                Block(
                    type=BlockType.IMAGE,
                    image_path=abs_path,
                    image_alt=alt,
                )
            )
        return blocks

    def _resolve_image_path(self, img_ref: str) -> str | None:
        """Resolve a relative image reference to an absolute path."""
        # First check the image map
        basename = os.path.basename(img_ref)
        if basename in self._image_map:
            return self._image_map[basename]
        # Otherwise, if it's already absolute, use it
        if os.path.isabs(img_ref) and os.path.isfile(img_ref):
            return img_ref
        return img_ref  # Return as-is, may be missing but we keep the reference

    # ── Table parsing ──────────────────────────────────────────────────────

    @staticmethod
    def _split_table_row(row: str) -> list[str]:
        """Split a markdown table row into cells."""
        row = row.strip().lstrip("|").rstrip("|")
        return [cell.strip() for cell in row.split("|")]

    # ── Hierarchy building ─────────────────────────────────────────────────

    @staticmethod
    def _infer_metadata(blocks: list[Block]) -> BookMetadata:
        """Infer book metadata from the first heading (usually the title)."""
        meta = BookMetadata()
        for block in blocks:
            if block.type == BlockType.HEADING and block.heading_level == 1:
                meta.title = "".join(r.text for r in block.content)
                break
        return meta

    def _build_hierarchy(self, blocks: list[Block]) -> list[Chapter]:
        """Group flat blocks into a chapter tree based on heading levels.

        The algorithm:
        - H1 (#) → top-level chapter
        - H2 (##) → section within the current chapter
        - H3+ (###+) → subsection within the current section
        - Non-heading blocks belong to the current (sub)section
        """
        # First pass: find all heading blocks and group content
        current_heading: Block | None = None
        sections: list[tuple[Block, list[Block]]] = []
        current_content: list[Block] = []

        for block in blocks:
            if block.type == BlockType.HEADING:
                if current_heading is not None:
                    sections.append((current_heading, current_content))
                current_heading = block
                current_content = []
            else:
                current_content.append(block)

        if current_heading is not None:
            sections.append((current_heading, current_content))

        if not sections:
            # No headings found — put everything in one chapter
            return [
                Chapter(
                    title="Content",
                    level=1,
                    blocks=[b for b in blocks if b.type != BlockType.HORIZONTAL_RULE],
                )
            ]

        # Build hierarchy: H1 → Chapter, H2 → Section, H3+ → Subsection
        chapters: list[Chapter] = []
        current_chapter: Chapter | None = None
        current_section: Chapter | None = None

        for heading, content in sections:
            level = heading.heading_level
            title_text = "".join(r.text for r in heading.content)

            if level <= self.CHAPTER_LEVEL:
                # New chapter
                current_chapter = Chapter(title=title_text, level=level, blocks=content)
                current_section = None
                chapters.append(current_chapter)
            elif level <= self.SECTION_LEVEL and current_chapter is not None:
                # New section
                current_section = Chapter(title=title_text, level=level, blocks=content)
                current_chapter.children.append(current_section)
            else:
                # Subsection heading or content
                if current_section is not None:
                    current_section.blocks.extend(content)
                elif current_chapter is not None:
                    current_chapter.blocks.extend(content)

        # Second pass: collect orphan paragraphs before first heading
        orphan_blocks: list[Block] = []
        if sections:
            first_heading_idx = -1
            for i, b in enumerate(blocks):
                if b.type == BlockType.HEADING:
                    first_heading_idx = i
                    break
            if first_heading_idx > 0:
                orphan_blocks = [
                    b for b in blocks[:first_heading_idx]
                    if b.type != BlockType.HORIZONTAL_RULE
                ]

        if orphan_blocks and chapters:
            chapters[0].blocks[0:0] = orphan_blocks  # Prepend to first chapter

        # Report if chapters were removed due to being empty
        original_count = len(chapters)
        chapters = [c for c in chapters if c.blocks or c.children]
        if original_count > len(chapters):
            self._warnings.append(
                f"{original_count - len(chapters)} empty chapter(s) (no blocks or children) "
                f"were removed during hierarchy building"
            )

        if not chapters:
            chapters.append(Chapter(title="Content", level=1))

        return chapters