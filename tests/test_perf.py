"""
Performance diagnostic script — measures each phase of the PDF→EPUB pipeline.

Writes results to stderr with [PERF] prefix for easy grepping.
Usage:
    python tests/test_perf.py [--pages N] [--mode lite|full]
"""

from __future__ import annotations

import os
import sys
import time
import tempfile

# Ensure the project is importable
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pdf2epub import Converter, ConvertOptions
from pdf2epub.backends.mineru import MinerUBackend


TEST_PDF = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "test",
    "传世书  传世投资十圣道 (关善详) (z-library.sk, 1lib.sk, z-lib.sk).pdf",
)


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["lite", "full"], default="lite")
    parser.add_argument("--pages", type=int, default=None,
                        help="Only process first N pages (for quick testing)")
    args = parser.parse_args()

    pdf_path = TEST_PDF
    if not os.path.isfile(pdf_path):
        print(f"Test PDF not found: {pdf_path}", file=sys.stderr)
        return 1

    pdf_size_mb = os.path.getsize(pdf_path) / (1024 * 1024)
    print(f"[PERF] PDF size: {pdf_size_mb:.0f} MB", file=sys.stderr)
    print(f"[PERF] Mode: {args.mode}", file=sys.stderr)

    # If --pages is set, create a truncated PDF
    if args.pages:
        temp_pdf = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
        temp_pdf.close()
        try:
            import fitz
            src = fitz.open(pdf_path)
            n = min(args.pages, len(src))
            dst = fitz.open()
            dst.insert_pdf(src, from_page=0, to_page=n - 1)
            dst.save(temp_pdf.name)
            dst.close()
            src.close()
            pdf_path = temp_pdf.name
            print(f"[PERF] Truncated to {n} pages for quick test", file=sys.stderr)
        except ImportError:
            print("[PERF] fitz not available, using full PDF", file=sys.stderr)

    output_dir = tempfile.mkdtemp(prefix="perf-output-")

    backend = MinerUBackend(command_timeout=3600, model_mode=args.mode)
    converter = Converter(pdf_backend=backend)

    options = ConvertOptions(
        output_dir=output_dir,
        language="zh-CN",
        max_content_length=None,  # No truncation for perf test
    )

    t0 = time.time()
    try:
        result = converter.convert(pdf_path, options)
        total = time.time() - t0
        print(f"[PERF] Total time: {total:.1f}s", file=sys.stderr)
        print(f"[PERF] Pages: {result.pages_processed}", file=sys.stderr)
        print(f"[PERF] Chapters: {result.chapter_count}", file=sys.stderr)
        print(f"[PERF] Blocks: {result.total_blocks}", file=sys.stderr)
        print(f"[PERF] Output: {result.epub_path}", file=sys.stderr)

        if result.warnings:
            print(f"[PERF] Warnings ({len(result.warnings)}):", file=sys.stderr)
            for w in result.warnings[:10]:
                print(f"  - {w}", file=sys.stderr)

        print(f"\n[PERF] Pages/sec: {result.pages_processed / total:.2f}", file=sys.stderr)
        print(f"[PERF] MB/sec: {pdf_size_mb / total:.2f}", file=sys.stderr)

        return 0
    except Exception as exc:
        total = time.time() - t0
        print(f"[PERF] FAILED after {total:.1f}s: {exc}", file=sys.stderr)
        import traceback
        traceback.print_exc(file=sys.stderr)
        return 1
    finally:
        # Clean up truncated PDF if we created one
        if args.pages and os.path.exists(pdf_path):
            os.unlink(pdf_path)


if __name__ == "__main__":
    raise SystemExit(main())
