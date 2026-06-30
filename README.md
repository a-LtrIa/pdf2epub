# pdf2epub

Convert PDF ebooks to EPUB format using [MinerU](https://github.com/opendatalab/MinerU) for PDF structure extraction.

```
┌──────────┐    ┌──────────┐    ┌──────────────┐    ┌───────────┐
│   PDF    │ →  │  MinerU  │ →  │ Structure    │ →  │   EPUB    │
│  file    │    │ Backend  │    │ Detector     │    │  Builder  │
└──────────┘    └──────────┘    └──────┬───────┘    └───────────┘
                                       │
                                 ┌─────▼──────┐
                                 │ BookDocument│
                                 │ (中间表示)  │
                                 └────────────┘
```

## Features

- Converts PDF ebooks to standard EPUB 3.0 format
- Automatic chapter structure detection from headings
- Supports tables, code blocks, math formulas, footnotes, images
- Inline formatting: bold, italic, code, hyperlinks
- Document validation (catches structural issues before EPUB generation)
- Progress reporting for long conversions
- Configurable OCR/method selection for different PDF types

## Installation

```bash
# Install MinerU backend (required)
pip install magic-pdf[full]

# Install pdf2epub
pip install pdf2epub
```

Or clone and install from source:

```bash
git clone https://github.com/yourusername/pdf2epub.git
cd pdf2epub
pip install -e .
pip install magic-pdf[full]
```

## Usage

### CLI

```bash
# Basic conversion
python -m pdf2epub book.pdf -o ./output

# Text-based PDF (fastest, no OCR overhead)
python -m pdf2epub book.pdf --method txt

# Image-based / scanned PDF (uses OCR, slower but accurate)
python -m pdf2epub book.pdf --method auto

# With detailed progress and strict validation
python -m pdf2epub book.pdf --verbose --validated

# Custom title and author
python -m pdf2epub book.pdf --title "My Book" --author "Author Name"
```

#### Options

| Option | Default | Description |
|--------|---------|-------------|
| `-o` / `--output-dir` | `.` | Output directory |
| `--title` | — | Override book title |
| `--author` | — | Override book author |
| `--language` | `zh-CN` | Language code |
| `--method` | `auto` | Parse method: `auto`, `txt`, or `ocr` |
| `--model-mode` | `full` | MinerU model: `full` (accurate) or `lite` (faster) |
| `--render-dpi` | `120` | PDF rendering DPI (72-200). Lower = faster |
| `--timeout` | `1800` | MinerU timeout in seconds |
| `--validated` | off | Strict validation — stop on structural errors |
| `-v` / `--verbose` | off | Show detailed progress |

### Python API

```python
from pdf2epub import Converter, ConvertOptions
from pdf2epub.backends.mineru import MinerUBackend

# Create backend with optional config
backend = MinerUBackend(
    parse_method="auto",
    render_dpi=120,
    model_mode="full",
)

# Create converter
converter = Converter(pdf_backend=backend)

# Run conversion
result = converter.convert("book.pdf", ConvertOptions(
    output_dir="./output",
    title="My Book",
    author="Author Name",
))

print(f"EPUB: {result.epub_path}")
print(f"Chapters: {result.chapter_count}")
print(f"Pages: {result.pages_processed}")
```

## Performance Notes

- **Text-based PDFs** (`--method txt`): ~0.2s per page. Use for PDFs with selectable text.
- **Image-based / scanned PDFs** (`--method auto`): ~4-5s per page (CPU OCR). Use for scanned books.
- Lower `--render-dpi` (e.g. 72) can speed up OCR at the cost of accuracy.
- `--model-mode lite` uses PaddleOCR (faster on CPU); `full` uses PEK (more accurate).

## Known Limitations

### OCR / Recognition Quality

- **Non-standard fonts** may cause recognition errors, producing garbled or missing text.
- **Complex layouts** (multi-column, text-wrapped images) may not preserve original formatting.
- **Headers/footers/page numbers** may appear inline if they cannot be distinguished from body text.
- Formulas and mathematical notation may not render correctly.
- Some OCR artifacts (e.g. "CONETNTS" for "CONTENTS") may appear in the output.
- Image-based PDFs require significant CPU time for OCR processing on each page.

### Structure Detection

- Heavily formatted documents may produce incorrect chapter hierarchy.
- Images may fail to display in the EPUB if their source paths are invalid.
- Empty pages or purely visual elements may be skipped.

### EPUB Output

- The generated EPUB follows EPUB 3.0 standard but may not display perfectly in all readers.
- Complex table formatting may not be preserved exactly.
- Embedded fonts are not supported — EPUB reader's default fonts are used.

## Open Source Credits

pdf2epub relies on the following open-source projects:

| Project | License | Purpose |
|---------|---------|---------|
| [MinerU / magic-pdf](https://github.com/opendatalab/MinerU) | AGPL-3.0 | PDF structure extraction, OCR, layout analysis |
| [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) | Apache-2.0 | OCR engine (used by MinerU in `lite` mode) |
| [PyMuPDF (fitz)](https://github.com/pymupdf/PyMuPDF) | AGPL-3.0 / Commercial | PDF page rendering and manipulation |
| [Pillow](https://github.com/python-pillow/Pillow) | Historical Permission Notice | Image processing |
| [PaddlePaddle](https://github.com/PaddlePaddle/Paddle) | Apache-2.0 | Deep learning framework (used by PaddleOCR) |

## License

MIT — see [LICENSE](LICENSE).

## Project Architecture

See [AGENTS.md](AGENTS.md) for detailed module design and development guide.
