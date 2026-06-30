"""PDF extraction backends — each adapter satisfies PdfBackendProtocol."""

from pdf2epub.backends.protocol import PdfBackendProtocol
from pdf2epub.backends.mineru import MinerUBackend

__all__ = ["PdfBackendProtocol", "MinerUBackend"]
