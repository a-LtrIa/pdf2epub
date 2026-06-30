"""
EpubBuilder — converts a BookDocument into a valid EPUB file.

EPUB is essentially a ZIP file with a specific XML-based directory structure.
This module handles all the EPUB plumbing so the Converter doesn't need to
know about OPF manifests, NCX navigation, or ZIP packaging.

Pre-build validation:
  - Checks image file existence before embedding
  - Warns about empty chapters (no blocks)
  - Gracefully handles missing assets
"""

from __future__ import annotations

import os
import shutil
import tempfile
import zipfile
from datetime import datetime
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET

from pdf2epub.document import Block, BlockType, BookDocument, Chapter, InlineRun
from pdf2epub.validator import check_chapter_block_count


class EpubBuildError(Exception):
    """Raised when EPUB generation fails."""


class EpubBuilder:
    """Build an EPUB file from a BookDocument.

    The builder:
    1. Creates the EPUB directory structure in a temp folder
    2. Writes XHTML files for each chapter
    3. Builds the OPF manifest and NCX navigation
    4. Packages everything into a .epub ZIP file
    5. Validates document before building, collects warnings
    """

    def __init__(self, output_dir: str = "."):
        self._output_dir = os.path.abspath(output_dir)

    # ── Public API ─────────────────────────────────────────────────────────

    def build(self, document: BookDocument, output_path: str | None = None) -> str:
        """Convert a BookDocument into an EPUB file.

        Args:
            document: The book document to convert.
            output_path: Desired output path. If None, derived from the title.

        Returns:
            The absolute path to the generated .epub file.
        """
        os.makedirs(self._output_dir, exist_ok=True)

        epub_path = output_path or self._default_path(document)
        if not epub_path.endswith(".epub"):
            epub_path += ".epub"
        epub_path = os.path.abspath(epub_path)

        # Pre-build validation: check chapter block counts
        chapter_issues = check_chapter_block_count(document)
        if chapter_issues:
            document.warnings.extend(
                f"[{w.severity}] {w.category}: {w.message}" for w in chapter_issues
            )

        # Build in a temp directory then archive
        build_dir = tempfile.mkdtemp(prefix="epub-build-")
        try:
            self._create_structure(build_dir, document)
            self._write_mimetype(build_dir)
            self._write_container_xml(build_dir)
            image_map = self._write_images(build_dir, document)
            chapter_files = self._write_chapters(build_dir, document, image_map)
            self._write_content_opf(build_dir, document, chapter_files, image_map)
            self._write_toc_ncx(build_dir, document, chapter_files)
            self._write_css(build_dir)
            self._package(build_dir, epub_path)
        finally:
            shutil.rmtree(build_dir, ignore_errors=True)

        return epub_path

    # ── EPUB structure ─────────────────────────────────────────────────────

    def _create_structure(self, build_dir: str, doc: BookDocument) -> None:
        """Create the EPUB directory tree."""
        dirs = [
            os.path.join(build_dir, "META-INF"),
            os.path.join(build_dir, "OEBPS", "text"),
            os.path.join(build_dir, "OEBPS", "styles"),
            os.path.join(build_dir, "OEBPS", "images"),
        ]
        for d in dirs:
            os.makedirs(d, exist_ok=True)

    def _write_mimetype(self, build_dir: str) -> None:
        """Write the mimetype file (must be first in archive, uncompressed)."""
        path = os.path.join(build_dir, "mimetype")
        with open(path, "w") as f:
            f.write("application/epub+zip")

    def _write_container_xml(self, build_dir: str) -> None:
        """Write META-INF/container.xml pointing to the OPF."""
        container = ET.Element("container", {
            "version": "1.0",
            "xmlns": "urn:oasis:names:tc:opendocument:xmlns:container",
        })
        rootfiles = ET.SubElement(container, "rootfiles")
        ET.SubElement(rootfiles, "rootfile", {
            "full-path": "OEBPS/content.opf",
            "media-type": "application/oebps-package+xml",
        })
        path = os.path.join(build_dir, "META-INF", "container.xml")
        self._write_xml(path, container)

    # ── Chapter rendering ──────────────────────────────────────────────────

    def _write_chapters(
        self,
        build_dir: str,
        doc: BookDocument,
        image_map: dict[str, str],
    ) -> list[dict]:
        """Write each chapter as an XHTML file. Returns chapter metadata."""
        chapter_files: list[dict] = []
        chapter_num = 0

        def _walk(parent: Chapter, parent_num: int | None):
            nonlocal chapter_num

            chapters_to_process: list[Chapter] = []
            if parent_num is None:
                chapters_to_process = doc.chapters
            else:
                chapters_to_process = parent.children

            for ch in chapters_to_process:
                chapter_num += 1
                ch_id = "chapter-{:04d}".format(chapter_num)
                filename = ch_id + ".xhtml"
                filepath = os.path.join(build_dir, "OEBPS", "text", filename)

                self._write_xhtml_chapter(filepath, ch, ch_id, doc, image_map)

                entry = {
                    "id": ch_id,
                    "filename": "text/" + filename,
                    "title": ch.title,
                    "level": ch.level,
                }
                chapter_files.append(entry)

                if ch.children:
                    _walk(ch, chapter_num)

        _walk(None, None)
        return chapter_files

    def _write_xhtml_chapter(
        self,
        filepath: str,
        chapter: Chapter,
        chapter_id: str,
        doc: BookDocument,
        image_map: dict[str, str],
    ) -> None:
        """Render a single chapter as XHTML."""
        lines: list[str] = []
        lines.append('<?xml version="1.0" encoding="utf-8"?>')
        lines.append('<!DOCTYPE html>')
        lines.append('<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">')
        lines.append('<head>')
        lines.append("  <title>" + escape(chapter.title) + "</title>")
        lines.append('  <link rel="stylesheet" type="text/css" href="../styles/epub.css"/>')
        lines.append('</head>')
        lines.append('<body>')

        # Chapter title
        if chapter.level <= 2:
            lines.append("  <h{}>{}</h{}>".format(chapter.level, escape(chapter.title), chapter.level))

        # Content blocks
        footnote_bodies = doc.footnote_bodies()
        for block in chapter.blocks:
            lines.extend(self._render_block(block, doc, image_map, footnote_bodies, filepath))

        lines.append('</body>')
        lines.append('</html>')

        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

    # ── Block rendering ────────────────────────────────────────────────────

    def _render_block(
        self,
        block: Block,
        doc: BookDocument,
        image_map: dict[str, str],
        footnote_bodies: dict[str, Block],
        current_filepath: str,
    ) -> list[str]:
        """Render a Block to XHTML lines."""
        result: list[str] = []

        if block.type == BlockType.PARAGRAPH:
            runs_html = self._render_inline(block.content)
            result.append("    <p>" + runs_html + "</p>")

        elif block.type == BlockType.HEADING:
            level = min(block.heading_level, 6)
            runs_html = self._render_inline(block.content)
            result.append("    <h{}>{}</h{}>".format(level, runs_html, level))

        elif block.type == BlockType.IMAGE:
            alt = escape(block.image_alt or "")
            if block.image_path:
                img_rel = self._resolve_image_ref(block.image_path, image_map)
                if img_rel:
                    result.append('    <p class="image-wrapper"><img src="' + escape(img_rel) + '" alt="' + alt + '"/>')
                    if block.image_caption:
                        result.append('<br/><em>' + escape(block.image_caption) + '</em>')
                    result.append('</p>')
                else:
                    result.append('    <p class="image-wrapper"><em>[Image: ' + alt + ']</em></p>')
            else:
                result.append('    <p class="image-wrapper"><em>[Image: ' + alt + ']</em></p>')

        elif block.type == BlockType.CODE:
            lang = escape(block.code_language or "")
            code = escape(block.code_text or "")
            lang_class = ' class="language-' + lang + '"' if lang else ""
            result.append('    <pre{}><code>{}</code></pre>'.format(lang_class, code))

        elif block.type == BlockType.MATH:
            result.append('    <p class="math">\(' + escape(block.math_text or "") + '\)</p>')

        elif block.type == BlockType.TABLE:
            result.extend(self._render_table(block))

        elif block.type == BlockType.BLOCKQUOTE:
            runs_html = self._render_inline(block.content)
            result.append('    <blockquote><p>' + runs_html + '</p></blockquote>')
            if block.quote_attribution:
                result.append('    <p class="quote-attribution">\u2014 ' + escape(block.quote_attribution) + '</p>')

        elif block.type == BlockType.HORIZONTAL_RULE:
            result.append('    <hr/>')

        elif block.type == BlockType.FOOTNOTE and block.footnote_id:
            runs_html = self._render_inline(block.content)
            result.append(
                '    <p id="fn-{}" class="footnote"><sup>{}</sup> {}</p>'.format(
                    block.footnote_id, block.footnote_id, runs_html
                )
            )

        return result

    def _render_table(self, block: Block) -> list[str]:
        """Render a table block as XHTML."""
        lines: list[str] = ['    <table>']
        if block.table_headers:
            lines.append('      <thead><tr>')
            for h in block.table_headers:
                lines.append('        <th>' + escape(h) + '</th>')
            lines.append('      </tr></thead>')
        if block.table_rows:
            lines.append('      <tbody>')
            for row in block.table_rows:
                lines.append('        <tr>')
                for cell in row:
                    lines.append('          <td>' + escape(cell) + '</td>')
                lines.append('        </tr>')
            lines.append('      </tbody>')
        lines.append('    </table>')
        return lines

    # ── Inline rendering ───────────────────────────────────────────────────

    def _render_inline(self, runs: list[InlineRun]) -> str:
        """Render inline formatting runs to XHTML."""
        parts: list[str] = []
        for run in runs:
            text = escape(run.text)
            if run.code:
                text = "<code>" + text + "</code>"
            if run.link_url:
                text = '<a href="' + escape(run.link_url) + '">' + text + '</a>'
            if run.footnote_ref:
                text = '<a class="footnote-ref" href="#fn-' + run.footnote_ref + '"><sup>[' + run.footnote_ref + ']</sup></a>'
            if run.bold:
                text = "<strong>" + text + "</strong>"
            if run.italic:
                text = "<em>" + text + "</em>"
            if run.strikethrough:
                text = "<del>" + text + "</del>"
            if run.subscript:
                text = "<sub>" + text + "</sub>"
            if run.superscript:
                text = "<sup>" + text + "</sup>"
            parts.append(text)
        return "".join(parts)

    # ── Image handling ─────────────────────────────────────────────────────

    def _write_images(
        self,
        build_dir: str,
        doc: BookDocument,
    ) -> dict[str, str]:
        """Copy images from source paths to the EPUB build directory.
        Returns a map of {original_basename: relative_epub_path_from_OPF}.
        """
        image_map: dict[str, str] = {}
        images_dir = os.path.join(build_dir, "OEBPS", "images")

        def _walk(ch: Chapter) -> None:
            for block in ch.blocks:
                if block.type == BlockType.IMAGE and block.image_path:
                    src = block.image_path
                    if os.path.isfile(src):
                        basename = os.path.basename(src)
                        dst_name = basename
                        dst_path = os.path.join(images_dir, dst_name)
                        counter = 1
                        while os.path.exists(dst_path):
                            stem, ext = os.path.splitext(basename)
                            dst_name = stem + "_" + str(counter) + ext
                            dst_path = os.path.join(images_dir, dst_name)
                            counter += 1
                        shutil.copy2(src, dst_path)
                        image_map[basename] = "images/" + dst_name
            for child in ch.children:
                _walk(child)

        for ch in doc.chapters:
            _walk(ch)

        return image_map

    def _resolve_image_ref(self, image_path: str, image_map: dict[str, str]) -> str | None:
        """Resolve an image path to an EPUB-relative URL for XHTML (OEBPS/text/)."""
        basename = os.path.basename(image_path)
        rel = image_map.get(basename)
        if rel:
            # XHTML files are in OEBPS/text/, images in OEBPS/images/
            return "../" + rel
        return None

    # ── OPF / NCX ──────────────────────────────────────────────────────────

    def _write_content_opf(
        self,
        build_dir: str,
        doc: BookDocument,
        chapter_files: list[dict],
        image_map: dict[str, str],
    ) -> None:
        """Write the content.opf file."""
        ns = "http://www.idpf.org/2007/opf"
        dc_ns = "http://purl.org/dc/elements/1.1/"

        package = ET.Element("package", {
            "xmlns": ns,
            "version": "3.0",
            "unique-identifier": "book-id",
        })

        # Metadata
        metadata = ET.SubElement(package, "metadata")
        metadata.set("xmlns:dc", dc_ns)

        meta = doc.metadata
        _add_dc(metadata, dc_ns, "identifier", meta.isbn or "urn:uuid:" + _uuid(), {"id": "book-id"})
        _add_dc(metadata, dc_ns, "title", meta.title)
        for author in meta.authors:
            _add_dc(metadata, dc_ns, "creator", author)
        _add_dc(metadata, dc_ns, "language", meta.language or "zh-CN")
        if meta.subject:
            _add_dc(metadata, dc_ns, "subject", meta.subject)
        if meta.publisher:
            _add_dc(metadata, dc_ns, "publisher", meta.publisher)

        # Modified date
        modified = ET.SubElement(metadata, "meta", {"property": "dcterms:modified"})
        modified.text = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")

        # Manifest
        manifest = ET.SubElement(package, "manifest")

        ET.SubElement(manifest, "item", {
            "id": "ncx",
            "href": "toc.ncx",
            "media-type": "application/x-dtbncx+xml",
        })
        ET.SubElement(manifest, "item", {
            "id": "css",
            "href": "styles/epub.css",
            "media-type": "text/css",
        })

        for ch in chapter_files:
            ET.SubElement(manifest, "item", {
                "id": ch["id"],
                "href": ch["filename"],
                "media-type": "application/xhtml+xml",
            })

        for orig_name, rel_path in image_map.items():
            img_id = "img-" + _sanitize_id(rel_path)
            mime = _guess_mime(rel_path)
            ET.SubElement(manifest, "item", {
                "id": img_id,
                "href": rel_path,
                "media-type": mime,
            })

        # Spine
        spine = ET.SubElement(package, "spine", {"toc": "ncx"})
        for ch in chapter_files:
            ET.SubElement(spine, "itemref", {"idref": ch["id"]})

        path = os.path.join(build_dir, "OEBPS", "content.opf")
        self._write_xml(path, package)

    def _write_toc_ncx(
        self,
        build_dir: str,
        doc: BookDocument,
        chapter_files: list[dict],
    ) -> None:
        """Write the NCX navigation file (EPUB 2/3 backward compat)."""
        ncx_ns = "http://www.daisy.org/z3986/2005/ncx/"
        ncx = ET.Element("ncx", {
            "xmlns": ncx_ns,
            "version": "2005-1",
        })

        head = ET.SubElement(ncx, "head")
        ET.SubElement(head, "meta", {"name": "dtb:uid", "content": doc.metadata.isbn or _uuid()})
        ET.SubElement(head, "meta", {"name": "dtb:depth", "content": str(len(chapter_files))})
        ET.SubElement(head, "meta", {"name": "dtb:totalPageCount", "content": "0"})
        ET.SubElement(head, "meta", {"name": "dtb:maxPageNumber", "content": "0"})

        doc_title = ET.SubElement(ncx, "docTitle")
        text = ET.SubElement(doc_title, "text")
        text.text = doc.metadata.title

        nav_map = ET.SubElement(ncx, "navMap")
        play_order = 0

        for ch in chapter_files:
            play_order += 1
            nav_point = ET.SubElement(nav_map, "navPoint", {
                "id": ch["id"],
                "playOrder": str(play_order),
                "class": "chapter-level-" + str(ch["level"]),
            })
            nav_label = ET.SubElement(nav_point, "navLabel")
            label_text = ET.SubElement(nav_label, "text")
            label_text.text = ch["title"]
            ET.SubElement(nav_point, "content", {"src": ch["filename"]})

        path = os.path.join(build_dir, "OEBPS", "toc.ncx")
        self._write_xml(path, ncx)

    # ── CSS ─────────────────────────────────────────────────────────────────

    def _write_css(self, build_dir: str) -> None:
        """Write the EPUB stylesheet."""
        css = """/* pdf2epub — default ebook stylesheet */
body {
  font-family: serif;
  line-height: 1.8;
  margin: 0;
  padding: 0;
  text-align: justify;
  word-wrap: break-word;
}

h1 { font-size: 1.8em; margin-top: 2em; margin-bottom: 1em; text-align: center; }
h2 { font-size: 1.4em; margin-top: 1.6em; margin-bottom: 0.8em; }
h3 { font-size: 1.2em; margin-top: 1.4em; margin-bottom: 0.6em; }
h4 { font-size: 1.1em; margin-top: 1.2em; margin-bottom: 0.4em; }
h5, h6 { font-size: 1.0em; margin-top: 1em; margin-bottom: 0.4em; }

p { margin: 0.5em 0; text-indent: 0em; }

p.image-wrapper {
  text-align: center;
  margin: 1em 0;
}
p.image-wrapper img {
  max-width: 100%;
  height: auto;
}

pre {
  font-family: monospace;
  font-size: 0.85em;
  background-color: #f5f5f5;
  padding: 0.8em;
  margin: 0.8em 0;
  white-space: pre-wrap;
  border: 1px solid #ddd;
  border-radius: 4px;
}

code {
  font-family: monospace;
  font-size: 0.9em;
  background-color: #f5f5f5;
  padding: 0.1em 0.3em;
}

blockquote {
  margin: 0.8em 0;
  padding: 0.5em 1em;
  border-left: 3px solid #ccc;
  color: #555;
}

table {
  width: 100%;
  border-collapse: collapse;
  margin: 0.8em 0;
}
th, td {
  border: 1px solid #ccc;
  padding: 0.4em 0.6em;
}
th {
  background-color: #f0f0f0;
  font-weight: bold;
}

hr {
  border: none;
  border-top: 1px solid #ccc;
  margin: 1.5em 0;
}

.footnote {
  font-size: 0.85em;
  margin: 0.3em 0;
}
.footnote-ref {
  text-decoration: none;
}

.math {
  text-align: center;
  margin: 0.8em 0;
  font-family: monospace;
}

.quote-attribution {
  text-align: right;
  font-style: italic;
  margin-top: 0;
}
"""

        path = os.path.join(build_dir, "OEBPS", "styles", "epub.css")
        with open(path, "w", encoding="utf-8") as f:
            f.write(css)

    # ── Packaging ──────────────────────────────────────────────────────────

    def _package(self, build_dir: str, epub_path: str) -> None:
        """Create the EPUB as a ZIP file with proper ordering.

        The mimetype file must be first and stored uncompressed (EPUB spec).
        """
        os.makedirs(os.path.dirname(epub_path) or ".", exist_ok=True)

        with zipfile.ZipFile(epub_path, "w", zipfile.ZIP_DEFLATED) as zf:
            # mimetype first, stored uncompressed
            mimetype_path = os.path.join(build_dir, "mimetype")
            zf.write(mimetype_path, "mimetype", compress_type=zipfile.ZIP_STORED)

            # Everything else, sorted for reproducibility
            for root, _, files in os.walk(build_dir):
                for file in sorted(files):
                    filepath = os.path.join(root, file)
                    arcname = os.path.relpath(filepath, build_dir)
                    if arcname == "mimetype":
                        continue
                    zf.write(filepath, arcname)

    # ── Helpers ────────────────────────────────────────────────────────────

    @staticmethod
    def _default_path(doc: BookDocument) -> str:
        safe_title = _sanitize_filename(doc.metadata.title or "output")
        return safe_title + ".epub"

    @staticmethod
    def _write_xml(path: str, element: ET.Element) -> None:
        """Write an ElementTree element as a pretty-printed XML file."""
        tree = ET.ElementTree(element)
        tree.write(path, encoding="utf-8", xml_declaration=True)

    @staticmethod
    def _mime_to_ext(mime: str) -> str:
        mapping = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
        return mapping.get(mime, ".png")


def _sanitize_filename(name: str) -> str:
    """Remove characters unsafe for filenames."""
    result = []
    for c in name:
        if c.isalnum() or c in " _-.":
            result.append(c)
        else:
            result.append("_")
    return "".join(result).strip()


def _sanitize_id(name: str) -> str:
    """Create a valid XML ID from a path."""
    safe = "".join(c if c.isalnum() else "_" for c in name)
    if safe and safe[0].isdigit():
        safe = "i_" + safe
    return safe


def _uuid() -> str:
    import uuid
    return str(uuid.uuid4())


def _guess_mime(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    mime_map = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
    }
    return mime_map.get(ext, "application/octet-stream")


def _add_dc(
    parent: ET.Element,
    ns: str,
    tag: str,
    text: str | None,
    attrs: dict | None = None,
) -> None:
    """Add a Dublin Core element to metadata."""
    elem = ET.SubElement(parent, "{" + ns + "}" + tag, attrs or {})
    if text:
        elem.text = text
