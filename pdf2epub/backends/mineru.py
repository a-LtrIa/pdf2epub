"""
MinerUBackend — PDF extraction via MinerU (magic-pdf).

Calls magic-pdf as a subprocess, collects the per-page markdown output and
extracted images, then uses StructureDetector to build a BookDocument.

Performance features:
  - render_dpi: Lower DPI for faster page rendering (default 120)
  - parse_method: "txt" skips OCR for 20x faster text-based PDF processing
  - model_mode: "lite" uses PaddleOCR (faster), "full" uses PEK (more accurate)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from pdf2epub.backends.protocol import PdfBackendProtocol, PdfExtractionError, BackendNotAvailableError
from pdf2epub.document import BookDocument
from pdf2epub.structure import StructureDetector


_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".gif"}


class MinerUBackend(PdfBackendProtocol):
    """PDF extraction using MinerU's magic-pdf CLI.

    Requires magic-pdf to be installed and available on PATH.

    Args:
        cli_command: The magic-pdf CLI command name or path.
                     Defaults to "magic-pdf".
        command_timeout: Maximum time in seconds for MinerU to process a PDF.
                         Defaults to 1800 (30 minutes).
        model_mode: MinerU model mode ("lite" or "full"). Defaults to "full".
                    "lite" uses PaddleOCR (faster on CPU), "full" uses PEK.
        parse_method: How to parse the PDF: "auto", "txt", or "ocr".
                      "txt" is fastest for text-based PDFs (skip OCR).
                      "auto" lets MinerU decide (best for mixed content).
                      Defaults to "auto".
        render_dpi: DPI for PDF page rendering (default: 120).
                    Lower = faster, higher = more detail. Range 72-200.
    """

    def __init__(
        self,
        cli_command: str = "magic-pdf",
        command_timeout: int = 1800,
        model_mode: str = "full",
        parse_method: str = "auto",
        render_dpi: int = 120,
    ):
        self._cli = cli_command
        self._timeout = command_timeout
        self._model_mode = model_mode
        self._parse_method = parse_method
        self._render_dpi = render_dpi

    # ── Public interface ───────────────────────────────────────────────────

    def extract(self, pdf_path: str, work_dir: str | None = None) -> BookDocument:
        pdf_path = os.path.abspath(pdf_path)
        if not os.path.isfile(pdf_path):
            raise PdfExtractionError(f"PDF file not found: {pdf_path}")

        self._check_available()

        # Detect page count for accurate progress reporting
        page_count = self._get_page_count(pdf_path)

        work_dir = work_dir or tempfile.mkdtemp(prefix="pdf2epub-")
        os.makedirs(work_dir, exist_ok=True)

        # Check PDF size for user guidance
        pdf_size_mb = os.path.getsize(pdf_path) / (1024 * 1024)
        if pdf_size_mb > 50:
            print(
                f"  Note: Large PDF ({pdf_size_mb:.0f} MB, ~{page_count} pages). "
                f"This may take a while in auto/OCR mode."
            )

        try:
            mineru_dir = self._run_mineru(pdf_path, work_dir)
            markdown_pages = self._collect_markdown(mineru_dir)
            image_map = self._collect_images(mineru_dir)

            if not markdown_pages:
                raise PdfExtractionError(
                    "MinerU produced no markdown output. The PDF may be empty or unreadable."
                )

            detector = StructureDetector(image_map=image_map)
            doc = detector.parse(markdown_pages, image_map)
            doc.pages_processed = page_count
            return doc
        except PdfExtractionError:
            raise
        except subprocess.TimeoutExpired:
            raise PdfExtractionError(
                f"MinerU timed out after {self._timeout}s. "
                f"Try a smaller PDF, or create the backend with a larger "
                f"command_timeout:\n"
                f"  MinerUBackend(command_timeout={self._timeout * 2})"
            )
        except Exception as exc:
            raise PdfExtractionError(f"MinerU extraction failed: {exc}") from exc

    def _get_page_count(self, pdf_path: str) -> int:
        """Get PDF page count using PyMuPDF (returns 0 on failure)."""
        try:
            import fitz
            doc = fitz.open(pdf_path)
            count = doc.page_count
            doc.close()
            return count
        except Exception:
            return 0

    # ── Internals ──────────────────────────────────────────────────────────

    def _check_available(self) -> None:
        """Raise BackendNotAvailableError if magic-pdf is not on PATH."""
        if not shutil.which(self._cli):
            raise BackendNotAvailableError(
                f"'{self._cli}' not found. Install MinerU:\n"
                f"  pip install magic-pdf[full]"
            )

    def _run_mineru(self, pdf_path: str, work_dir: str) -> str:
        """Run magic-pdf CLI and return the output directory path.

        Creates an isolated config via MAGIC_PDF_CONFIG env var, so
        multiple concurrent calls (e.g. in tests) don't race on the
        global ~/magic-pdf.json.
        """
        # Create temp config pointing to work_dir, preserving model settings
        config_dir = tempfile.mkdtemp(prefix="pdf2epub-config-")
        config_path = os.path.join(config_dir, "magic-pdf.json")

        home = os.path.expanduser("~")
        orig_config_path = os.path.join(home, "magic-pdf.json")
        temp_config = {"device-mode": "cpu", "temp-output-dir": work_dir}
        if os.path.isfile(orig_config_path):
            with open(orig_config_path, "r") as f:
                orig = json.load(f)
            for key in ("models-dir", "device-mode"):
                if key in orig:
                    temp_config[key] = orig[key]
        if "models-dir" not in temp_config:
            temp_config["models-dir"] = "/tmp/models"

        with open(config_path, "w") as f:
            json.dump(temp_config, f)

        try:
            cmd = [
                self._cli, "pdf-command",
                "--pdf", pdf_path,
                "--inside_model", "True",
                "--model_mode", self._model_mode,
            ]
            if self._parse_method != "auto":
                cmd.extend(["--method", self._parse_method])

            # Isolated config path + lower DPI for faster rendering
            proc_env = os.environ.copy()
            proc_env["MAGIC_PDF_CONFIG"] = config_path
            proc_env["MAGIC_PDF_DPI"] = str(self._render_dpi)

            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self._timeout,
                env=proc_env,
            )

            # Print MinerU's performance log lines from stderr
            if result.stderr:
                for line in result.stderr.splitlines():
                    line_s = line.strip()
                    if any(kw in line_s for kw in (
                        "cost", "init", "analyze", "layout", "formula",
                        "ocr", "rendering", "page", "model_mode"
                    )):
                        print(f"  [MINERU] {line_s}")

            if result.returncode != 0:
                stderr = result.stderr[:2000]
                raise PdfExtractionError(
                    f"MinerU exited with code {result.returncode}.\n"
                    f"stderr: {stderr}"
                )
        finally:
            shutil.rmtree(config_dir, ignore_errors=True)

        # Find output in {work_dir}/magic-pdf/{pdf_stem}/*/
        pdf_stem = Path(pdf_path).stem
        expected_root = Path(work_dir) / "magic-pdf"
        return self._find_output_dir(str(expected_root), pdf_stem)

    def _find_output_dir(self, work_dir: str, pdf_stem: str) -> str:
        """Find MinerU's output directory.

        Supports multiple output layout patterns across MinerU versions.
        """
        root = Path(work_dir)

        for candidate in sorted(root.iterdir()):
            if not candidate.is_dir():
                continue

            # Pattern 1: <dir>/auto/ or <dir>/txt/ or <dir>/ocr/
            for sub in ("auto", "txt", "ocr"):
                sub_dir = candidate / sub
                if sub_dir.is_dir():
                    md_files = list(sub_dir.rglob("*.md"))
                    if md_files:
                        return str(sub_dir)

            # Pattern 2: <dir>/md/
            md_dir = candidate / "md"
            if md_dir.is_dir():
                md_files = list(md_dir.rglob("*.md"))
                if md_files:
                    return str(md_dir)

            # Pattern 3: <dir>/ directly contains markdown
            md_files = list(candidate.rglob("*.md"))
            if md_files:
                return str(candidate)

        # Fallbacks: search broadly
        md_files = list(root.rglob("*.md"))
        if md_files:
            return work_dir

        for candidate in sorted(root.iterdir()):
            if candidate.is_dir():
                return str(candidate)

        return work_dir

    def _collect_markdown(self, mineru_dir: str) -> list[tuple[str, str]]:
        """Collect markdown files sorted by page number."""
        root = Path(mineru_dir)

        # Try md/pages/, pages/, then flat, then deep search
        pages_dir = root / "md" / "pages"
        if pages_dir.is_dir():
            md_files = sorted(pages_dir.glob("*.md"), key=self._page_sort_key)
        else:
            pages_dir = root / "pages"
            if pages_dir.is_dir():
                md_files = sorted(pages_dir.glob("*.md"), key=self._page_sort_key)
            else:
                md_files = sorted(root.glob("*.md"), key=self._page_sort_key)

        if not md_files:
            md_files = sorted(root.rglob("*.md"), key=self._page_sort_key)

        result: list[tuple[str, str]] = []
        empty_count = 0
        for f in md_files:
            content = f.read_text(encoding="utf-8", errors="replace")
            if content.strip():
                result.append((f.name, content))
            else:
                empty_count += 1

        if empty_count > 0:
            print(f"  Note: {empty_count} empty markdown page(s) skipped.")

        return result

    @staticmethod
    def _page_sort_key(path: Path) -> tuple[int, str]:
        """Sort key that extracts page numbers from filenames like page_001.md"""
        match = re.search(r"(\d+)", path.stem)
        if match:
            return (0, match.group(1).zfill(6))
        return (1, path.stem)

    def _collect_images(self, mineru_dir: str) -> dict[str, str]:
        """Collect extracted images. Returns dict of {filename: absolute_path}."""
        root = Path(mineru_dir)
        image_map: dict[str, str] = {}

        candidates = [
            root.parent / "images",
            root / "images",
            root.parent / "image",
            root / "image",
        ]

        images_found = False
        for img_dir in candidates:
            if img_dir.is_dir():
                for img in img_dir.iterdir():
                    if img.suffix.lower() in _IMAGE_EXTENSIONS:
                        image_map[img.name] = str(img)
                        images_found = True

        if not images_found:
            for img in root.rglob("*"):
                if img.is_file() and img.suffix.lower() in _IMAGE_EXTENSIONS:
                    image_map[img.name] = str(img)

        return image_map
