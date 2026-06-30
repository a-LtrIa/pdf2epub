"""Tests for pdf2epub — all tests go through the Converter interface.

Per the deep module principle: the interface is the test surface.
We provide a fake PDF backend so tests don't need MinerU.

Uses unittest (stdlib) so no external test runner is needed.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
import zipfile

# Ensure the project is importable
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pdf2epub import (
    Converter,
    ConvertOptions,
    ConvertResult,
    PdfExtractionError,
)
from pdf2epub.backends.protocol import PdfBackendProtocol
from pdf2epub.document import (
    Block,
    BlockType,
    BookDocument,
    BookMetadata,
    Chapter,
    InlineRun,
    plain_text,
)
from pdf2epub.structure import StructureDetector
from pdf2epub.epub.builder import EpubBuilder, EpubBuildError
from pdf2epub.validator import validate_document


# ── Fake backend for testing ──────────────────────────────────────────────

class FakeBackend(PdfBackendProtocol):
    """A PDF backend that returns a canned BookDocument.

    This is the test adapter at the PDF extraction seam.
    """

    def __init__(self, document=None, fail=False):
        self._document = document or _make_test_document()
        self._fail = fail

    def extract(self, pdf_path, work_dir=None):
        if self._fail:
            raise PdfExtractionError("Simulated extraction failure")
        return self._document


def _make_test_document():
    """Create a realistic test document with multiple chapters and block types."""
    ch1 = Chapter(
        title="第一章",
        level=1,
        blocks=[
            Block(type=BlockType.PARAGRAPH, content=plain_text("这是第一段正文。")),
            Block(type=BlockType.PARAGRAPH, content=[
                InlineRun(text="这里有一段"),
                InlineRun(text="粗体字", bold=True),
                InlineRun(text="和"),
                InlineRun(text="斜体字", italic=True),
                InlineRun(text="。"),
            ]),
            Block(type=BlockType.TABLE,
                  table_headers=["姓名", "年龄", "城市"],
                  table_rows=[["张三", "28", "北京"], ["李四", "35", "上海"]]),
        ],
    )

    ch2 = Chapter(
        title="第二章",
        level=1,
        blocks=[
            Block(type=BlockType.HEADING, content=plain_text("2.1 小节"), heading_level=2),
            Block(type=BlockType.CODE, code_language="python",
                  code_text='print("hello")\nfor i in range(10):\n    pass'),
            Block(type=BlockType.BLOCKQUOTE, content=plain_text("这是一条引用。")),
        ],
        children=[
            Chapter(
                title="2.1 小节",
                level=2,
                blocks=[Block(type=BlockType.PARAGRAPH, content=plain_text("子章节内容。"))],
            ),
        ],
    )

    return BookDocument(
        metadata=BookMetadata(title="测试图书", authors=["作者"], language="zh-CN"),
        chapters=[ch1, ch2],
        pages_processed=10,
    )


# ── Converter tests ───────────────────────────────────────────────────────

class TestConverter(unittest.TestCase):
    """All tests exercise the Converter interface (the seam)."""

    def test_basic_conversion(self):
        converter = Converter(pdf_backend=FakeBackend())
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "test.pdf")
            with open(pdf_path, "w") as f: f.write("%PDF-1.4")
            options = ConvertOptions(output_dir=tmpdir, title="自定义标题")
            result = converter.convert(pdf_path, options)
            self.assertIsInstance(result, ConvertResult)
            self.assertTrue(result.epub_path.endswith(".epub"))
            self.assertTrue(os.path.isfile(result.epub_path))
            self.assertEqual(result.title, "自定义标题")
            self.assertEqual(result.chapter_count, 2)
            self.assertEqual(result.pages_processed, 10)
            self.assertGreater(result.total_blocks, 0)

    def test_converter_raises_on_missing_pdf(self):
        converter = Converter(pdf_backend=FakeBackend())
        with self.assertRaises(PdfExtractionError):
            converter.convert("/nonexistent/file.pdf")

    def test_converter_raises_on_backend_failure(self):
        converter = Converter(pdf_backend=FakeBackend(fail=True))
        with self.assertRaises(PdfExtractionError):
            with tempfile.TemporaryDirectory() as tmpdir:
                pdf_path = os.path.join(tmpdir, "dummy.pdf")
                with open(pdf_path, "w") as f:
                    f.write("%PDF-1.4 fake")
                converter.convert(pdf_path)

    def test_converter_with_minimal_document(self):
        doc = BookDocument(metadata=BookMetadata(title="空书"), chapters=[])
        converter = Converter(pdf_backend=FakeBackend(document=doc))
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "test.pdf")
            with open(pdf_path, "w") as f: f.write("%PDF-1.4")
            result = converter.convert(pdf_path, ConvertOptions(output_dir=tmpdir))
            self.assertTrue(os.path.isfile(result.epub_path))
            self.assertEqual(result.chapter_count, 0)

    def test_default_options(self):
        converter = Converter(pdf_backend=FakeBackend())
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "test.pdf")
            with open(pdf_path, "w") as f: f.write("%PDF-1.4")
            original_cwd = os.getcwd()
            os.chdir(tmpdir)
            try:
                result = converter.convert(pdf_path)
                self.assertTrue(os.path.isfile(result.epub_path))
                self.assertEqual(result.title, "测试图书")
            finally:
                os.chdir(original_cwd)


# ── StructureDetector tests ───────────────────────────────────────────────

class TestStructureDetector(unittest.TestCase):

    def test_single_heading(self):
        pages = [("page_001.md", "# 第一章\n\n这是正文。")]
        doc = StructureDetector().parse(pages)
        self.assertEqual(len(doc.chapters), 1)
        self.assertEqual(doc.chapters[0].title, "第一章")
        self.assertGreater(len(doc.chapters[0].blocks), 0)

    def test_multiple_headings(self):
        pages = [("p1.md", "# 第一章\n\naaa\n\n# 第二章\n\nbbb\n\n# 第三章\n\nccc")]
        doc = StructureDetector().parse(pages)
        self.assertGreaterEqual(len(doc.chapters), 3)
        titles = [c.title for c in doc.chapters]
        self.assertIn("第一章", titles)
        self.assertIn("第二章", titles)

    def test_no_headings(self):
        pages = [("p1.md", "纯文本内容。\n\n更多文本。")]
        doc = StructureDetector().parse(pages)
        self.assertEqual(len(doc.chapters), 1)
        self.assertTrue(doc.chapters[0].blocks)

    def test_code_block(self):
        pages = [("p1.md", "# Title\n\n```python\nx = 1\nprint(x)\n```")]
        doc = StructureDetector().parse(pages)
        code_blocks = [b for b in doc.chapters[0].blocks if b.type == BlockType.CODE]
        self.assertGreaterEqual(len(code_blocks), 1)
        self.assertEqual(code_blocks[0].code_language, "python")
        self.assertIn("print(x)", code_blocks[0].code_text or "")

    def test_table(self):
        md = "# Title\n\n| A | B |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |"
        pages = [("p1.md", md)]
        doc = StructureDetector().parse(pages)
        tables = [b for b in doc.chapters[0].blocks if b.type == BlockType.TABLE]
        self.assertGreaterEqual(len(tables), 1)
        self.assertEqual(tables[0].table_headers, ["A", "B"])
        self.assertEqual(len(tables[0].table_rows), 2)

    def test_inline_bold_italic(self):
        md = "# Title\n\n这是**粗体**和*斜体*文字。"
        pages = [("p1.md", md)]
        doc = StructureDetector().parse(pages)
        paras = [b for b in doc.chapters[0].blocks if b.type == BlockType.PARAGRAPH]
        self.assertGreaterEqual(len(paras), 1)
        runs = paras[0].content
        bold_runs = [r for r in runs if r.bold]
        italic_runs = [r for r in runs if r.italic]
        self.assertGreaterEqual(len(bold_runs), 1)
        self.assertEqual(bold_runs[0].text, "粗体")
        self.assertGreaterEqual(len(italic_runs), 1)
        self.assertEqual(italic_runs[0].text, "斜体")

    def test_image_detection(self):
        md = "# Title\n\n![alt text](image.png)"
        pages = [("p1.md", md)]
        doc = StructureDetector().parse(pages)
        images = [b for b in doc.chapters[0].blocks if b.type == BlockType.IMAGE]
        self.assertGreaterEqual(len(images), 1)
        self.assertEqual(images[0].image_alt, "alt text")

    def test_hierarchy_nesting(self):
        md = "# 第1章\n\n正文\n\n## 第1节\n\n节内容\n\n## 第2节\n\n更多内容"
        pages = [("p1.md", md)]
        doc = StructureDetector().parse(pages)
        self.assertEqual(len(doc.chapters), 1)
        child_titles = [c.title for c in doc.chapters[0].children]
        self.assertTrue("第1节" in child_titles or "第2节" in child_titles)

    def test_empty_content(self):
        doc = StructureDetector().parse([])
        self.assertTrue(doc.metadata.title)

    def test_blockquote(self):
        md = "# Title\n\n> 这是一段引用"
        pages = [("p1.md", md)]
        doc = StructureDetector().parse(pages)
        quotes = [b for b in doc.chapters[0].blocks if b.type == BlockType.BLOCKQUOTE]
        self.assertGreaterEqual(len(quotes), 1)

    def test_math_block(self):
        md = "# Title\n\n$$E = mc^2$$"
        pages = [("p1.md", md)]
        doc = StructureDetector().parse(pages)
        maths = [b for b in doc.chapters[0].blocks if b.type == BlockType.MATH]
        self.assertGreaterEqual(len(maths), 1)
        self.assertEqual(maths[0].math_text, "E = mc^2")

    def test_footnote_bodies(self):
        ch = Chapter(
            title="Ch1", level=1,
            blocks=[Block(type=BlockType.FOOTNOTE, content=plain_text("脚注正文。"), footnote_id="fn1")],
        )
        doc = BookDocument(metadata=BookMetadata(title="Test"), chapters=[ch])
        bodies = doc.footnote_bodies()
        self.assertIn("fn1", bodies)

    def test_hyperlink(self):
        md = "# Title\n\n请访问[Google](https://google.com)"
        pages = [("p1.md", md)]
        doc = StructureDetector().parse(pages)
        paras = [b for b in doc.chapters[0].blocks if b.type == BlockType.PARAGRAPH]
        self.assertGreaterEqual(len(paras), 1)
        link_runs = [r for r in paras[0].content if r.link_url]
        self.assertGreaterEqual(len(link_runs), 1)
        self.assertIn("google.com", link_runs[0].link_url or "")

    def test_multiple_pages(self):
        pages = [
            ("page_001.md", "# 第一章\n\n第一页内容。"),
            ("page_002.md", "## 1.1 节\n\n第二页内容。"),
            ("page_003.md", "# 第二章\n\n第三页内容。"),
        ]
        doc = StructureDetector().parse(pages)
        self.assertEqual(len(doc.chapters), 2)
        self.assertGreaterEqual(doc.pages_processed, 3)


# ── EPUB builder tests ───────────────────────────────────────────────────

class TestEpubBuilder(unittest.TestCase):

    def test_basic_epub_structure(self):
        doc = _make_test_document()
        with tempfile.TemporaryDirectory() as tmpdir:
            builder = EpubBuilder(output_dir=tmpdir)
            epub_path = builder.build(doc)
            self.assertTrue(os.path.isfile(epub_path))
            with zipfile.ZipFile(epub_path, "r") as zf:
                names = zf.namelist()
                self.assertIn("mimetype", names)
                self.assertIn("META-INF/container.xml", names)
                self.assertIn("OEBPS/content.opf", names)
                self.assertIn("OEBPS/styles/epub.css", names)
                self.assertIn("OEBPS/toc.ncx", names)
                xhtml_files = [n for n in names if n.endswith(".xhtml")]
                self.assertGreaterEqual(len(xhtml_files), 1)
                mimetype_info = zf.getinfo("mimetype")
                self.assertEqual(mimetype_info.compress_type, zipfile.ZIP_STORED)

    def test_opf_metadata(self):
        doc = _make_test_document()
        with tempfile.TemporaryDirectory() as tmpdir:
            builder = EpubBuilder(output_dir=tmpdir)
            epub_path = builder.build(doc)
            with zipfile.ZipFile(epub_path, "r") as zf:
                opf = zf.read("OEBPS/content.opf").decode("utf-8")
                self.assertIn("测试图书", opf)
                self.assertIn("作者", opf)
                self.assertIn("zh-CN", opf)

    def test_output_path_override(self):
        doc = _make_test_document()
        with tempfile.TemporaryDirectory() as tmpdir:
            custom_path = os.path.join(tmpdir, "mybook.epub")
            builder = EpubBuilder()
            result = builder.build(doc, output_path=custom_path)
            self.assertEqual(result, os.path.abspath(custom_path))
            self.assertTrue(os.path.isfile(result))

    def test_empty_document(self):
        doc = BookDocument(metadata=BookMetadata(title="空"), chapters=[])
        with tempfile.TemporaryDirectory() as tmpdir:
            builder = EpubBuilder(output_dir=tmpdir)
            epub_path = builder.build(doc)
            self.assertTrue(os.path.isfile(epub_path))
            with zipfile.ZipFile(epub_path, "r") as zf:
                self.assertIn("OEBPS/content.opf", zf.namelist())

    def test_ncx_navigation(self):
        doc = _make_test_document()
        with tempfile.TemporaryDirectory() as tmpdir:
            builder = EpubBuilder(output_dir=tmpdir)
            epub_path = builder.build(doc)
            with zipfile.ZipFile(epub_path, "r") as zf:
                ncx = zf.read("OEBPS/toc.ncx").decode("utf-8")
                self.assertIn("第一章", ncx)
                self.assertIn("第二章", ncx)

    def test_epub_has_no_empty_chapters(self):
        doc = BookDocument(
            metadata=BookMetadata(title="Test"),
            chapters=[
                Chapter(title="Ch1", level=1, blocks=[Block(type=BlockType.PARAGRAPH, content=plain_text("Hello"))]),
            ],
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            builder = EpubBuilder(output_dir=tmpdir)
            epub_path = builder.build(doc)
            with zipfile.ZipFile(epub_path, "r") as zf:
                xhtml = zf.read("OEBPS/text/chapter-0001.xhtml").decode("utf-8")
                self.assertIn("Hello", xhtml)

    def test_xhtml_well_formed(self):
        """Basic well-formedness check on XHTML output."""
        doc = _make_test_document()
        with tempfile.TemporaryDirectory() as tmpdir:
            builder = EpubBuilder(output_dir=tmpdir)
            epub_path = builder.build(doc)
            with zipfile.ZipFile(epub_path, "r") as zf:
                for name in zf.namelist():
                    if name.endswith(".xhtml"):
                        content = zf.read(name).decode("utf-8")
                        self.assertIn("<?xml", content)
                        self.assertIn("</html>", content)


# ── Integration test with fake backend ─────────────────────────────────────

class TestIntegration(unittest.TestCase):

    def test_full_pipeline(self):
        converter = Converter(pdf_backend=FakeBackend())
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "test.pdf")
            with open(pdf_path, "w") as f: f.write("%PDF-1.4")
            result = converter.convert(
                pdf_path,
                ConvertOptions(output_dir=tmpdir, author="测试作者"),
            )
            self.assertTrue(os.path.isfile(result.epub_path))
            self.assertEqual(result.title, "测试图书")
            self.assertGreaterEqual(result.chapter_count, 1)
            with zipfile.ZipFile(result.epub_path, "r") as zf:
                self.assertIn("mimetype", zf.namelist())
                opf = zf.read("OEBPS/content.opf").decode("utf-8")
                self.assertIn("测试图书", opf)
                self.assertIn("测试作者", opf)

    def test_pages_processed(self):
        doc = BookDocument(
            metadata=BookMetadata(title="Test"),
            chapters=[Chapter(title="Ch1", level=1)],
            pages_processed=42,
        )
        converter = Converter(pdf_backend=FakeBackend(document=doc))
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "test.pdf")
            with open(pdf_path, "w") as f: f.write("%PDF-1.4")
            result = converter.convert(pdf_path, ConvertOptions(output_dir=tmpdir))
            self.assertEqual(result.pages_processed, 42)

    def test_warnings_propagate(self):
        doc = _make_test_document()
        doc.warnings.append("Page 5 had missing images")
        converter = Converter(pdf_backend=FakeBackend(document=doc))
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "test.pdf")
            with open(pdf_path, "w") as f: f.write("%PDF-1.4")
            result = converter.convert(pdf_path, ConvertOptions(output_dir=tmpdir))
            self.assertIn("missing images", str(result.warnings))


# ── Validator tests ───────────────────────────────────────────────────────

class TestValidator(unittest.TestCase):

    def test_valid_document_no_issues(self):
        doc = _make_test_document()
        issues = validate_document(doc)
        errors = [w for w in issues if w.severity == "error"]
        self.assertEqual(len(errors), 0)

    def test_empty_chapter_detected(self):
        doc = BookDocument(
            metadata=BookMetadata(title="Test"),
            chapters=[Chapter(title="Ch1", level=1, blocks=[], children=[])],
        )
        issues = validate_document(doc)
        empty = [w for w in issues if w.category == "empty_chapter"]
        self.assertGreaterEqual(len(empty), 1)

    def test_missing_image_detected(self):
        ch = Chapter(
            title="Ch1", level=1,
            blocks=[Block(type=BlockType.IMAGE, image_path="/nonexistent/image.png", image_alt="img")],
        )
        doc = BookDocument(metadata=BookMetadata(title="Test"), chapters=[ch])
        issues = validate_document(doc)
        missing = [w for w in issues if w.category == "missing_image"]
        self.assertGreaterEqual(len(missing), 1)

    def test_table_column_mismatch(self):
        ch = Chapter(
            title="Ch1", level=1,
            blocks=[Block(type=BlockType.TABLE, table_headers=["A", "B"], table_rows=[["1", "2", "3"]])],
        )
        doc = BookDocument(metadata=BookMetadata(title="Test"), chapters=[ch])
        issues = validate_document(doc)
        mism = [w for w in issues if w.category == "table_mismatch"]
        self.assertGreaterEqual(len(mism), 1)

    def test_empty_document_warns(self):
        doc = BookDocument(metadata=BookMetadata(title=""), chapters=[])
        issues = validate_document(doc)
        self.assertGreaterEqual(len(issues), 1)

    def test_no_metadata_title_warns(self):
        doc = BookDocument(metadata=BookMetadata(title=""), chapters=[
            Chapter(title="Ch1", level=1, blocks=[Block(type=BlockType.PARAGRAPH, content=plain_text("a"))]),
        ])
        issues = validate_document(doc)
        meta = [w for w in issues if w.category == "metadata"]
        self.assertGreaterEqual(len(meta), 1)

    def test_long_paragraph_warns(self):
        long_text = "x" * 6000
        ch = Chapter(
            title="Ch1", level=1,
            blocks=[Block(type=BlockType.PARAGRAPH, content=plain_text(long_text))],
        )
        doc = BookDocument(metadata=BookMetadata(title="Test"), chapters=[ch])
        issues = validate_document(doc)
        long_par = [w for w in issues if w.category == "long_paragraph"]
        self.assertGreaterEqual(len(long_par), 1)

    def test_heading_skip_detected(self):
        """H1->H3 skip should be flagged (H2 missing)."""
        ch = Chapter(title="Ch1", level=3, blocks=[
            Block(type=BlockType.HEADING, content=plain_text("H1"), heading_level=1),
        ])
        doc = BookDocument(metadata=BookMetadata(title="Test"), chapters=[ch])
        issues = validate_document(doc)
        skip = [w for w in issues if w.category == "heading_skip"]
        self.assertGreaterEqual(len(skip), 1)

    def test_multiple_validation_issues(self):
        """Combined: empty chapter + missing image + no title."""
        ch = Chapter(
            title="Ch1", level=1, blocks=[],
            children=[Chapter(title="Sub", level=2, blocks=[
                Block(type=BlockType.IMAGE, image_path="/gone.jpg", image_alt="x"),
            ])],
        )
        doc = BookDocument(metadata=BookMetadata(title=""), chapters=[ch])
        issues = validate_document(doc)
        self.assertGreaterEqual(len(issues), 2)


# ── Progress callback tests ───────────────────────────────────────────────

class TestProgressCallback(unittest.TestCase):

    def test_progress_called(self):
        stages = []

        def callback(stage, message, progress):
            stages.append((stage, progress))

        converter = Converter(pdf_backend=FakeBackend(), progress_callback=callback)
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "test.pdf")
            with open(pdf_path, "w") as f: f.write("%PDF-1.4")
            converter.convert(pdf_path, ConvertOptions(output_dir=tmpdir))

        self.assertGreater(len(stages), 0)
        self.assertEqual(stages[0][1], 0.0)  # starts at 0
        self.assertEqual(stages[-1][1], 1.0)  # ends at 1

    def test_strict_validation_blocks_on_error(self):
        """strict_validation=True should raise when validation errors exist."""
        ch = Chapter(
            title="Ch1", level=1,
            blocks=[Block(type=BlockType.IMAGE, image_path="/notfound.jpg", image_alt="test")],
        )
        doc = BookDocument(metadata=BookMetadata(title="Test"), chapters=[ch])
        converter = Converter(pdf_backend=FakeBackend(document=doc))
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "test.pdf")
            with open(pdf_path, "w") as f: f.write("%PDF-1.4")
            with self.assertRaises(EpubBuildError):
                converter.convert(pdf_path, ConvertOptions(output_dir=tmpdir, strict_validation=True))


# ── Run ───────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    unittest.main(verbosity=2)
