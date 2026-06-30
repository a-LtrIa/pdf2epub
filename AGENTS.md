# pdf2epub — Agent Guide

## 项目定位

将 PDF 电子书转换为 EPUB 格式。核心思路是 **PDF → MinerU → Markdown → 中间表示 (BookDocument) → EPUB**。
转换引擎使用 [MinerU](https://github.com/opendatalab/MinerU)（opendatalab/magic-pdf）做 PDF 结构提取。

## 架构概览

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

### 模块依赖关系

```
Converter (深模块)
  ├── PdfBackendProtocol ← seam（PDF 提取层）
  │     └── MinerUBackend（唯一适配器）
  └── EpubBuilder（EPUB 生成，无外部 seam）

StructureDetector — 被 Backend 消费，解析 Markdown → BookDocument
BookDocument — 被 Backend 产生、被 EpubBuilder 消费
```

关键约束：**MinerU 不依赖 EPUB，EPUB 不依赖 MinerU**。两者只依赖 `document.py` 中的 BookDocument。

## 模块职责

### `document.py` — BookDocument

系统的核心中间表示。捕捉电子书的所有语义：

- `BookDocument` — 顶层容器，含 metadata + chapters + warnings
- `Chapter` — 可嵌套的结构单元（章→节→小节）
- `Block` — 段落级内容块（段落、标题、图片、表格、代码、数学、引用、脚注）
- `InlineRun` — 行内格式单元（粗体、斜体、代码、链接、脚注引用）

**这个模块没有外部依赖**，可以独立测试。

### `backends/protocol.py` — PdfBackendProtocol

PDF 提取层的 seam。目前只有一个适配器（MinerU），但 seam 存在的原因是让测试可以注入 fake backend，不需要装 MinerU 的依赖。

Interface:
```python
class PdfBackendProtocol(Protocol):
    def extract(self, pdf_path: str, work_dir: str | None = None) -> BookDocument: ...
```

### `backends/mineru.py` — MinerUBackend

调用 `magic-pdf` CLI 作为子进程，收集每页 Markdown 输出和图片，然后交给 StructureDetector 解析成 BookDocument。

关键行为：
- 调用 `magic-pdf pdf-command --pdf <path> -o <dir>`
- 自动探测 MinerU 的输出目录结构（支持多种版本布局）
- 按页码排序 Markdown 文件
- 收集 `images/` 目录下的图片

### `structure.py` — StructureDetector

解析 MinerU 输出的 Markdown 成 BookDocument。包含：

- **块级解析**：标题（#）、段落、代码块（```）、数学块（$$）、表格、引用、图片、水平线
- **行内解析**：粗体（**）、斜体（*）、行内代码（`）、链接（[text](url)）、行内数学（$...$）
- **层级构建**：H1 → 顶层章、H2 → 节、H3+ → 子节，无标题时全部归入一个章节

### `epub/builder.py` — EpubBuilder

将 BookDocument 转换成合法的 EPUB 文件。核心职责：

- 创建 EPUB 目录结构（META-INF、OEBPS/text、OEBPS/styles、OEBPS/images）
- 写入 `mimetype`（必须第一个放进 ZIP，不压缩）
- 写入 `META-INF/container.xml`
- 为每章生成 XHTML 文件（含内联格式、表格、代码、图片）
- 生成 `content.opf`（OPF 3.0 标准的 metadata + manifest + spine）
- 生成 `toc.ncx`（导航目录）
- 写入 CSS 样式表
- 打包成 `.epub`（ZIP）

### `converter.py` — Converter（深模块）

**接口最小化**：一个 `convert()` 方法，背后是完整的 PDF→EPUB 流程。

```python
class Converter:
    def convert(self, pdf_path: str, options: ConvertOptions | None = None) -> ConvertResult:
        # Step 1: backends/mineru.py — PdfBackendProtocol.extract()
        # Step 2: 应用用户元数据覆盖
        # Step 3: epub/builder.py — EpubBuilder.build()
```

`ConvertOptions` 包含 `output_dir`、`output_filename`、`title`、`author`、`language`。
`ConvertResult` 包含 `epub_path`、`title`、`chapter_count`、`pages_processed`、`warnings`。

## 测试策略

**全部测试通过 Converter 接口走。** 使用 FakeBackend 注入预设的 BookDocument，避免对 MinerU 的依赖。

```python
# test 用法
converter = Converter(pdf_backend=FakeBackend(document=my_test_doc))
result = converter.convert(pdf_path, ConvertOptions(...))
```

测试覆盖：
- **Converter**：正常流程、文件不存在、后端失败、空文档、默认值
- **StructureDetector**：所有块类型、嵌套层级、边界情况（空内容、无标题）
- **EpubBuilder**：ZIP 结构、OPF 元数据、NCX 导航、空文档、自定义路径

运行测试：
```bash
python -m unittest discover -s tests -v
```

## 如何使用

```bash
# CLI
python -m pdf2epub test/book.pdf -o ./output

# 图片型 PDF（使用 OCR，精度高但较慢）
python -m pdf2epub book.pdf --method auto --render-dpi 120

# 文本型 PDF（最快，无 OCR 开销）
python -m pdf2epub book.pdf --method txt

# 快速模式（降低精度换取速度）
python -m pdf2epub book.pdf --model-mode lite --render-dpi 72

# 详细输出 + 严格验证
python -m pdf2epub book.pdf --verbose --validated

# Python API
from pdf2epub import Converter, ConvertOptions
from pdf2epub.backends.mineru import MinerUBackend

backend = MinerUBackend(
    parse_method="auto",
    render_dpi=120,
    model_mode="full",
)
converter = Converter(pdf_backend=backend)
result = converter.convert("book.pdf", ConvertOptions(output_dir="./output"))
print(f"EPUB: {result.epub_path}")
```

前置条件：
```bash
pip install magic-pdf[full]      # MinerU 后端
```

## CLI 选项

| 选项 | 默认值 | 说明 |
|------|--------|------|
| `--method` | `auto` | 解析方式：`auto`、`txt`、`ocr`。图片型 PDF 需用 `auto` |
| `--render-dpi` | `120` | PDF 渲染 DPI (72-200)。越低越快 |
| `--model-mode` | `full` | 模型模式：`full`（高精度）或 `lite`（快速） |
| `--validated` | off | 严格验证，结构错误时中止 |
| `--verbose` | off | 显示详细进度

## 扩展指南

### 添加新的 PDF 后端

1. 创建 `pdf2epub/backends/your_backend.py`
2. 实现 `PdfBackendProtocol`（主要是 `extract()` 方法返回 BookDocument）
3. 在 `Converter` 中注入：`Converter(pdf_backend=YourBackend())`

### 添加新的 EPUB 输出格式变体

所有 EPUB 生成逻辑在 `epub/builder.py` 中。修改 `_write_xhtml_chapter`、`_write_css` 等方法即可。

### 增加新的 Block 类型

1. 在 `document.py` 的 `BlockType` 枚举中新增类型
2. 在 `Block` dataclass 中增加对应字段
3. 在 `structure.py` 的 `_parse_blocks` 中增加解析逻辑
4. 在 `epub/builder.py` 的 `_render_block` 中增加渲染逻辑
5. 在测试中增加对应用例

## 设计原则

1. **深模块**：Converter 接口只暴露 `convert()`，隐藏所有实现细节
2. **Seam 前置**：PdfBackendProtocol 让测试不需要真实依赖
3. **接口即测试面**：所有测试都走 Converter 接口，不刺穿到内部实现
4. **删除测试**：删除 Converter 模块——如果复杂度分散到调用者，说明模块太浅
5. **中间表示隔离**：BookDocument 是系统内没有外部依赖的纯数据层
