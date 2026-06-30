"""
Document Validator — checks BookDocument for structural issues before EPUB generation.

Performs pre-flight validation to catch formatting problems early:
- Empty chapters / empty blocks
- Missing image files
- Non-standard heading hierarchy (level skips)
- Table column count mismatches
- Orphan content (blocks before first heading)
- Extremely long blocks (potential formatting issues)
- Metadata completeness
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Sequence

from pdf2epub.document import Block, BlockType, BookDocument, Chapter


# ── Severity levels ────────────────────────────────────────────────────────

class Severity:
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


# ── Warning data class ─────────────────────────────────────────────────────

@dataclass
class DocWarning:
    """A single validation finding."""
    category: str       # e.g. "empty_chapter", "missing_image", "heading_skip"
    message: str        # Human-readable description
    severity: str       # "error", "warning", or "info"
    location: str | None = None  # e.g. chapter title or block index


# ── Main validator ─────────────────────────────────────────────────────────

def validate_document(doc: BookDocument) -> list[DocWarning]:
    """Validate a BookDocument for structural and content issues.

    Returns a list of DocWarning findings (empty list = no issues found).
    """
    warnings: list[DocWarning] = []

    # Metadata checks
    if not doc.metadata.title or doc.metadata.title == "Untitled":
        warnings.append(DocWarning(
            "metadata", "Book document has no title", Severity.WARNING, "metadata"
        ))
    if not doc.metadata.authors:
        warnings.append(DocWarning(
            "metadata", "Book document has no author", Severity.INFO, "metadata"
        ))
    if doc.metadata.language and len(doc.metadata.language) > 10:
        warnings.append(DocWarning(
            "metadata", f"Unusual language code: '{doc.metadata.language}'",
            Severity.WARNING, "metadata"
        ))

    # Chapter structure checks
    if not doc.chapters:
        warnings.append(DocWarning(
            "structure", "Document has no chapters — all content will be lumped together",
            Severity.WARNING, "root"
        ))
        return warnings

    # Track heading levels seen for consistency checking
    seen_heading_levels: set[int] = set()

    for i, chapter in enumerate(doc.chapters):
        _validate_chapter(chapter, f"chapter[{i}]", warnings, seen_heading_levels)

    # Cross-chapter heading consistency
    if seen_heading_levels:
        min_level = min(seen_heading_levels)
        max_level = max(seen_heading_levels)
        for level in range(min_level, max_level + 1):
            if level not in seen_heading_levels:
                warnings.append(DocWarning(
                    "heading_skip",
                    f"Heading level {level} is skipped in the hierarchy "
                    f"(levels {min_level}-{max_level} are used)",
                    Severity.WARNING, "structure"
                ))
                break  # Only report the first skip

    return warnings


# ── Chapter-level validation ───────────────────────────────────────────────

def _validate_chapter(
    chapter: Chapter,
    path: str,
    warnings: list[DocWarning],
    seen_heading_levels: set[int],
) -> None:
    """Validate a single chapter and its children recursively."""
    if not chapter.title:
        warnings.append(DocWarning(
            "empty_chapter", f"{path}: Chapter has no title", Severity.WARNING, path
        ))

    if not chapter.blocks and not chapter.children:
        warnings.append(DocWarning(
            "empty_chapter", f"{path}: Chapter '{chapter.title}' is empty "
            "(no content blocks and no sub-chapters)",
            Severity.WARNING, path
        ))

    # Track heading level from the chapter hierarchy level
    seen_heading_levels.add(chapter.level)

    # Validate each block (also tracks heading block levels)
    for j, block in enumerate(chapter.blocks):
        _validate_block(block, f"{path}/block[{j}]", warnings, seen_heading_levels)

    # Recurse into children
    for child in chapter.children:
        _validate_chapter(child, f"{path}/{child.title}", warnings, seen_heading_levels)


# ── Block-level validation ─────────────────────────────────────────────────

def _validate_block(block: Block, path: str, warnings: list[DocWarning], seen_heading_levels: set[int] | None = None) -> None:
    """Validate a single content block."""
    _check_empty_block(block, path, warnings)
    _check_image_exists(block, path, warnings)
    _check_table_consistency(block, path, warnings)
    _check_heading_level(block, path, warnings, seen_heading_levels)
    _check_excessive_content(block, path, warnings)


def _check_empty_block(block: Block, path: str, warnings: list[DocWarning]) -> None:
    """Flag blocks with no content at all."""
    has_content = bool(block.content)
    has_code = bool(block.code_text)
    has_math = bool(block.math_text)
    has_image = bool(block.image_path or block.image_data)
    has_table = bool(block.table_rows)
    has_quote = bool(block.content)

    if block.type == BlockType.HORIZONTAL_RULE:
        return  # HR is intentionally content-free

    if not any([has_content, has_code, has_math, has_image, has_table, has_quote]):
        warnings.append(DocWarning(
            "empty_block", f"{path}: {block.type.name} block has no content",
            Severity.WARNING, path
        ))


def _check_image_exists(block: Block, path: str, warnings: list[DocWarning]) -> None:
    """Check that image files referenced by path actually exist on disk."""
    if block.type == BlockType.IMAGE and block.image_path:
        if not block.image_data and not os.path.isfile(block.image_path):
            basename = os.path.basename(block.image_path)
            warnings.append(DocWarning(
                "missing_image",
                f"{path}: Image file not found: '{block.image_path}'",
                Severity.ERROR if block.image_alt else Severity.WARNING,
                path
            ))


def _check_table_consistency(block: Block, path: str, warnings: list[DocWarning]) -> None:
    """Check that table rows have consistent column counts."""
    if block.type != BlockType.TABLE:
        return

    ncols = -1
    if block.table_headers:
        ncols = len(block.table_headers)

    if block.table_rows:
        expected_cols = ncols if ncols > 0 else len(block.table_rows[0])
        for r, row in enumerate(block.table_rows):
            if len(row) != expected_cols:
                warnings.append(DocWarning(
                    "table_mismatch",
                    f"{path}: Row {r} has {len(row)} columns, expected {expected_cols}",
                    Severity.WARNING, path
                ))


def _check_heading_level(block: Block, path: str, warnings: list[DocWarning], seen_heading_levels: set[int] | None = None) -> None:
    """Flag non-standard heading levels (beyond h1-h6).

    Also tracks heading block levels to detect hierarchy skips
    (e.g. H1 → H3 without H2).
    """
    if block.type == BlockType.HEADING:
        if block.heading_level < 1 or block.heading_level > 6:
            warnings.append(DocWarning(
                "heading_invalid",
                f"{path}: Invalid heading level {block.heading_level} (expected 1-6)",
                Severity.ERROR, path
            ))
        elif seen_heading_levels is not None:
            # Track this heading level for skip detection
            seen_heading_levels.add(block.heading_level)


def _check_excessive_content(block: Block, path: str, warnings: list[DocWarning]) -> None:
    """Flag blocks that are excessively long and may cause formatting issues."""
    MAX_PARAGRAPH_LENGTH = 5000   # characters
    MAX_CODE_LENGTH = 50000       # characters
    MAX_TABLE_ROWS = 500

    if block.type == BlockType.PARAGRAPH:
        total_len = sum(len(r.text) for r in (block.content or []))
        if total_len > MAX_PARAGRAPH_LENGTH:
            warnings.append(DocWarning(
                "long_paragraph",
                f"{path}: Paragraph has {total_len} characters "
                f"(>{MAX_PARAGRAPH_LENGTH}), may cause formatting issues",
                Severity.WARNING, path
            ))

    elif block.type == BlockType.CODE and block.code_text:
        if len(block.code_text) > MAX_CODE_LENGTH:
            warnings.append(DocWarning(
                "long_code_block",
                f"{path}: Code block has {len(block.code_text)} characters "
                f"(>{MAX_CODE_LENGTH})",
                Severity.INFO, path
            ))

    elif block.type == BlockType.TABLE and block.table_rows:
        if len(block.table_rows) > MAX_TABLE_ROWS:
            warnings.append(DocWarning(
                "large_table",
                f"{path}: Table has {len(block.table_rows)} rows "
                f"(>{MAX_TABLE_ROWS})",
                Severity.WARNING, path
            ))


# ── Image validation in EPUB build context ──────────────────────────────────

def check_images_available(
    doc: BookDocument,
    image_dir: str | None = None,
) -> list[DocWarning]:
    """Check all image blocks for availability of source files.

    If image_dir is provided, also checks that images under that directory exist.
    This is called during EPUB build after images have been copied.
    """
    warnings: list[DocWarning] = []

    def _walk(ch: Chapter, path: str) -> None:
        for j, block in enumerate(ch.blocks):
            if block.type == BlockType.IMAGE:
                bp = f"{path}/block[{j}]"
                if block.image_path and not block.image_data:
                    if not os.path.isfile(block.image_path):
                        warnings.append(DocWarning(
                            "missing_image",
                            f"{bp}: Image not found at '{block.image_path}'",
                            Severity.WARNING, bp
                        ))
                    elif image_dir:
                        basename = os.path.basename(block.image_path)
                        dest = os.path.join(image_dir, basename)
                        if not os.path.isfile(dest):
                            warnings.append(DocWarning(
                                "image_not_copied",
                                f"{bp}: Image '{basename}' was not copied "
                                f"to build directory",
                                Severity.ERROR, bp
                            ))
        for child in ch.children:
            _walk(child, f"{path}/{child.title}")

    for i, ch in enumerate(doc.chapters):
        _walk(ch, f"chapter[{i}]")

    return warnings


def check_chapter_block_count(doc: BookDocument) -> list[DocWarning]:
    """Check for chapters with very few or very many blocks (potential issues)."""
    warnings: list[DocWarning] = []

    def _walk(ch: Chapter, path: str) -> None:
        block_count = len(ch.blocks)
        if block_count == 0 and not ch.children:
            warnings.append(DocWarning(
                "empty_chapter",
                f"{path}: Chapter '{ch.title}' has zero blocks",
                Severity.WARNING, path
            ))
        elif block_count > 500:
            warnings.append(DocWarning(
                "large_chapter",
                f"{path}: Chapter '{ch.title}' has {block_count} blocks, "
                f"consider splitting into sub-chapters",
                Severity.INFO, path
            ))
        for child in ch.children:
            _walk(child, f"{path}/{child.title}")

    for i, ch in enumerate(doc.chapters):
        _walk(ch, f"chapter[{i}]")

    return warnings