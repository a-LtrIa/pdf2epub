"""
Converter — the deep module.

Small interface (one method), rich implementation behind it.
The caller learns one method and gets:
  - PDF extraction via MinerU
  - Chapter structure detection
  - Document validation (formatting checks)
  - EPUB generation (OPF, NCX, XHTML, CSS, images, packaging)
  - Error recovery and reporting
  - Progress reporting for long operations
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from typing import Callable, Protocol

from pdf2epub.backends.mineru import MinerUBackend
from pdf2epub.backends.protocol import (
    BackendNotAvailableError,
    PdfBackendProtocol,
    PdfExtractionError,
)
from pdf2epub.document import BookDocument
from pdf2epub.epub.builder import EpubBuilder, EpubBuildError
from pdf2epub.validator import DocWarning, validate_document


# ── Progress reporting ────────────────────────────────────────────────────

class ProgressStage:
    """Named stages for progress reporting."""
    STARTING = "starting"
    EXTRACTING = "extracting_pdf"
    ANALYZING = "analyzing_structure"
    VALIDATING = "validating_document"
    BUILDING = "building_epub"
    PACKAGING = "packaging"
    COMPLETE = "complete"


ProgressCallback = Callable[[str, str, float], None]
# Callback signature: (stage: ProgressStage, message: str, progress: float)
# progress is 0.0 to 1.0


# ── Configuration ─────────────────────────────────────────────────────────

@dataclass
class ConvertOptions:
    """Configuration for a single conversion.

    All fields have sensible defaults. Most callers need only output_dir.
    """

    # Output directory for the EPUB file
    output_dir: str = "."

    # EPUB filename (auto-derived from title if None)
    output_filename: str | None = None

    # Temporary working directory (system default if None)
    work_dir: str | None = None

    # Override book metadata (supplements what MinerU extracts)
    title: str | None = None
    author: str | None = None
    language: str | None = None

    # Validation: if True, stop on validation errors (severity="error")
    # Warnings are always collected but don't stop the process
    strict_validation: bool = False

    # Maximum content length in characters for StructureDetector
    # (set to None to disable truncation)
    max_content_length: int | None = 100_000_000


@dataclass
class ConvertResult:
    """Result of a successful conversion."""
    epub_path: str
    title: str
    chapter_count: int
    total_blocks: int
    pages_processed: int
    warnings: list[str] = field(default_factory=list)
    validation_issues: list[DocWarning] = field(default_factory=list)


class Converter:
    """PDF-to-EPUB converter. The system's single entry point.

    Usage:
        converter = Converter()
        result = converter.convert("book.pdf", ConvertOptions(output_dir="./output"))
        print(f"Created: {result.epub_path}")

    Depth: one method on the interface, everything else is implementation.
    """

    def __init__(
        self,
        pdf_backend: PdfBackendProtocol | None = None,
        epub_builder: EpubBuilder | None = None,
        progress_callback: ProgressCallback | None = None,
    ):
        self._backend = pdf_backend or MinerUBackend()
        self._builder = epub_builder
        self._progress_callback = progress_callback

    def _report(self, stage: str, message: str, progress: float) -> None:
        """Report progress if a callback is configured."""
        if self._progress_callback:
            self._progress_callback(stage, message, progress)

    def convert(self, pdf_path: str, options: ConvertOptions | None = None) -> ConvertResult:
        """Convert a PDF ebook to EPUB.

        Args:
            pdf_path: Path to the input PDF file.
            options: Conversion options (defaults used if None).

        Returns:
            ConvertResult with the EPUB path and conversion metadata.

        Raises:
            PdfExtractionError: PDF extraction failed.
            EpubBuildError: EPUB generation failed.
            BackendNotAvailableError: MinerU is not installed.
        """
        options = options or ConvertOptions()
        pdf_path = os.path.abspath(pdf_path)

        self._report(ProgressStage.STARTING, f"Starting conversion of {os.path.basename(pdf_path)}", 0.0)

        if not os.path.isfile(pdf_path):
            raise PdfExtractionError(f"PDF file not found: {pdf_path}")

        work_dir = options.work_dir or tempfile.mkdtemp(prefix="pdf2epub-")
        os.makedirs(work_dir, exist_ok=True)

        # Step 1: Extract PDF content via backend
        self._report(ProgressStage.EXTRACTING, "Extracting PDF content with MinerU...", 0.1)
        document = self._backend.extract(pdf_path, work_dir=work_dir)

        self._report(ProgressStage.ANALYZING, f"Analyzing structure ({document.pages_processed} pages)...", 0.4)

        # Apply max_content_length to structure detector if configured
        if options.max_content_length is not None:
            from pdf2epub.structure import StructureDetector
            StructureDetector.MAX_CONTENT_LENGTH = options.max_content_length

        # Step 2: Apply user overrides to metadata
        if options.title:
            document.metadata.title = options.title
        if options.author:
            document.metadata.authors = [options.author]
        if options.language:
            document.metadata.language = options.language

        # Step 3: Validate document
        self._report(ProgressStage.VALIDATING, "Validating document structure...", 0.5)
        validation_issues = validate_document(document)

        # Collect all warnings (from both document and validation)
        warnings = list(document.warnings)

        if validation_issues:
            for issue in validation_issues:
                warnings.append(f"[{issue.severity}] {issue.category}: {issue.message}")

            if options.strict_validation:
                errors = [w for w in validation_issues if w.severity == "error"]
                if errors:
                    error_msgs = "\n  ".join(f"[{e.category}] {e.message}" for e in errors)
                    raise EpubBuildError(
                        f"Validation failed with {len(errors)} error(s):\n  {error_msgs}"
                    )

        self._report(ProgressStage.BUILDING, f"Building EPUB ({len(document.chapters)} chapters)...", 0.6)

        # Step 4: Build EPUB
        builder = self._builder or EpubBuilder(output_dir=options.output_dir)
        epub_path = builder.build(document, output_path=options.output_filename)

        self._report(ProgressStage.COMPLETE, "Conversion complete!", 1.0)

        return ConvertResult(
            epub_path=epub_path,
            title=document.metadata.title,
            chapter_count=len(document.chapters),
            total_blocks=document.total_blocks(),
            pages_processed=document.pages_processed,
            warnings=warnings,
            validation_issues=validation_issues,
        )