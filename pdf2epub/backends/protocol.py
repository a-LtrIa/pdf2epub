"""
PdfBackendProtocol — the seam between PDF extraction and the rest of the system.

Only one adapter (MinerU) exists today. This protocol exists so tests can provide
a fake adapter without invoking MinerU's heavy dependency chain.

Keep this seam lean. Adding more methods here reduces leverage for tests.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pdf2epub.document import BookDocument


@runtime_checkable
class PdfBackendProtocol(Protocol):
    """Anything that can extract an ebook's content from a PDF.

    The backend returns a BookDocument. It is responsible for:
    - Extracting text, images, tables, and structure
    - Detecting chapter/section headings
    - Setting bibliographic metadata when available

    The backend SHOULD NOT know about EPUB format.
    """

    def extract(self, pdf_path: str, work_dir: str | None = None) -> BookDocument:
        """Extract document content from a PDF file.

        Args:
            pdf_path: Path to the input PDF file.
            work_dir: Optional working directory for intermediate files.
                      Defaults to system temp directory.

        Returns:
            A fully populated BookDocument.

        Raises:
            PdfExtractionError: On unrecoverable extraction failure.
            BackendNotAvailableError: If required dependencies are not installed.
        """
        ...


class PdfExtractionError(Exception):
    """Raised when PDF extraction fails unrecoverably."""


class BackendNotAvailableError(Exception):
    """Raised when the selected backend's dependencies are not installed."""
