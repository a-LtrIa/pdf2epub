"""pdf2epub — convert PDF ebooks to EPUB format."""

from pdf2epub.converter import ConvertOptions, ConvertResult, Converter, ProgressStage, ProgressCallback
from pdf2epub.backends.mineru import MinerUBackend
from pdf2epub.backends.protocol import BackendNotAvailableError, PdfExtractionError
from pdf2epub.epub.builder import EpubBuildError
from pdf2epub.validator import DocWarning, Severity, validate_document

__all__ = [
    "Converter",
    "ConvertOptions",
    "ConvertResult",
    "MinerUBackend",
    "BackendNotAvailableError",
    "PdfExtractionError",
    "EpubBuildError",
    "ProgressStage",
    "ProgressCallback",
    "DocWarning",
    "Severity",
    "validate_document",
]