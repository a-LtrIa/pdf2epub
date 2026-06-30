"""CLI entry point: python -m pdf2epub <pdf_path>"""

from __future__ import annotations

import argparse
import sys
import time

from pdf2epub import Converter, ConvertOptions
from pdf2epub.converter import ProgressStage


class ProgressPrinter:
    """Simple terminal progress reporter."""

    def __init__(self, verbose: bool = False):
        self._verbose = verbose
        self._start_time = time.time()

    def __call__(self, stage: str, message: str, progress: float) -> None:
        elapsed = time.time() - self._start_time
        if self._verbose:
            pct = int(progress * 100)
            print(f"\r  [{pct:3d}%] {message} ({elapsed:.0f}s)", flush=True)
        elif progress >= 0.99:
            print(f"  Done in {elapsed:.0f}s")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert PDF ebook to EPUB",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python -m pdf2epub book.pdf
  python -m pdf2epub book.pdf -o ./output
  python -m pdf2epub book.pdf --verbose --validated
  python -m pdf2epub book.pdf --timeout 3600
        """,
    )
    parser.add_argument("pdf", help="Path to the PDF file")
    parser.add_argument("-o", "--output-dir", default=".", help="Output directory (default: .)")
    parser.add_argument("--title", help="Override book title")
    parser.add_argument("--author", help="Override book author")
    parser.add_argument("--language", default="zh-CN", help="Language code (default: zh-CN)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Show detailed progress")
    parser.add_argument("--validated", action="store_true",
                        help="Strict validation — stop on structural errors")
    parser.add_argument("--timeout", type=int, default=None,
                        help="MinerU timeout in seconds (default: 1800)")
    parser.add_argument("--model-mode", choices=["lite", "full"], default="full",
                        help="MinerU model mode (default: full). lite is faster but less accurate")
    parser.add_argument("--method", choices=["auto", "txt", "ocr"], default="auto",
                        help="PDF parse method. txt is fastest for text-based books, "
                             "auto lets MinerU decide (default: auto)")
    parser.add_argument("--render-dpi", type=int, default=120,
                        help="DPI for PDF page rendering (default: 120). "
                             "Lower = faster, higher = more detail. Range 72-200.")
    args = parser.parse_args(argv)

    try:
        from pdf2epub.backends.mineru import MinerUBackend

        backend = MinerUBackend(
            command_timeout=args.timeout or 1800,
            model_mode=args.model_mode,
            parse_method=args.method,
            render_dpi=args.render_dpi,
        )

        progress = ProgressPrinter(verbose=args.verbose)
        converter = Converter(pdf_backend=backend, progress_callback=progress)

        options = ConvertOptions(
            output_dir=args.output_dir,
            title=args.title,
            author=args.author,
            language=args.language,
            strict_validation=args.validated,
        )

        print(f"Converting: {args.pdf}")
        if args.verbose:
            print(f"  Output:    {args.output_dir}")
            print(f"  Timeout:   {args.timeout or 1800}s")
            print(f"  Method:    {args.method}")
            print(f"  Model:     {args.model_mode}")
            print(f"  DPI:       {args.render_dpi}")

        result = converter.convert(args.pdf, options)

        print(f"\nCreated: {result.epub_path}")
        print(f"  Title:      {result.title}")
        print(f"  Chapters:   {result.chapter_count}")
        print(f"  Blocks:     {result.total_blocks}")
        print(f"  Pages:      {result.pages_processed}")

        # Show validation report
        if result.validation_issues:
            print(f"\n  Validation ({len(result.validation_issues)} issues):")
            for issue in result.validation_issues:
                icon = "✗" if issue.severity == "error" else "!" if issue.severity == "warning" else "i"
                print(f"    [{icon}] [{issue.category}] {issue.message}")

        if result.warnings and not args.verbose:
            warn_count = len(result.warnings)
            print(f"\n  Warnings: {warn_count} (use --verbose to see details)")
        elif result.warnings:
            print(f"\n  Warnings ({len(result.warnings)}):")
            for w in result.warnings:
                print(f"    - {w}")

        return 0
    except Exception as exc:
        print(f"\nError: {exc}", file=sys.stderr)
        if args.verbose:
            import traceback
            traceback.print_exc(file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())