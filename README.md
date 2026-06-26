# PDF Catalog to RAG Markdown

[中文文档](./README_CN.md)

PDF Catalog to RAG Markdown converts visual product catalogs, manuals, and technical datasheets into product-oriented Markdown that is suitable for RAG knowledge bases such as Dify datasets.

The project uses a vision model rather than plain PDF text extraction. It renders pages to images, groups pages into overlapping windows, asks an OpenAI-compatible vision model to extract product-level records, and merges the window outputs into clean Markdown.

The repository is source-first and ships with mock examples only. Runtime inputs, rendered pages, generated Markdown, and provider credentials are intentionally supplied by the user at run time.

## Why This Exists

Many technical catalogs are difficult for normal PDF parsers:

- tables span multiple pages,
- model names are arranged as columns,
- parameters use merged cells,
- product images and table captions carry meaning,
- OCR loses the relationship between a model and its parameter column,
- dumping raw PDF text into a knowledge base produces poor retrieval quality.

This project treats PDF conversion as a structured extraction pipeline rather than a file-format conversion task. The goal is not simply “PDF to text”; the goal is “catalog to product records that a RAG system can retrieve accurately.”

## Highlights

- Render PDF pages to JPEG images with PyMuPDF.
- Use configurable page windows, default `4 pages / 2-page overlap`.
- Assign each window an owned page range to avoid duplicate output.
- Send page images to an OpenAI-compatible vision model.
- Force model-level Markdown headings and parameter bullet lists.
- Cache rendered pages, raw window outputs, and usage logs.
- Merge duplicate product sections and repeated parameter lines.
- Support Qwen/DashScope compatible mode and MiMo-compatible endpoints.
- Support dry-run mode for layout/window planning without model calls.

## Repository Layout

```text
pdf-catalog-to-rag-markdown/
├── pdf_catalog_to_rag_markdown.py   # Main CLI pipeline
├── examples/
│   └── sample_output.md             # Mock Markdown output
├── docs/
│   ├── ARCHITECTURE.md
│   ├── LOCAL_RUN.md
│   └── RAG_WORKFLOW.md
├── .env.example
├── requirements.txt
└── README.md
```

## Pipeline

```mermaid
flowchart LR
    A[PDF] --> B[Render pages with PyMuPDF]
    B --> C[Build overlapping windows]
    C --> D[Vision model extraction]
    D --> E[Raw window Markdown]
    E --> F[Merge and deduplicate]
    F --> G[Product Markdown]
    G --> H[Dify / RAG dataset]
```

## Window Strategy

Default settings:

```text
PDF_WINDOW_SIZE=4
PDF_OVERLAP=2
```

This creates windows such as:

| Window | Model sees | Window owns |
| --- | --- | --- |
| 1 | pages 1-4 | pages 1-2 |
| 2 | pages 3-6 | pages 3-4 |
| 3 | pages 5-8 | pages 5-6 |

The model can use overlapping pages as context, but it should only output products whose first concrete model appears on the owned pages. This reduces duplicates while still preserving cross-page table context.

## Output Shape

The final Markdown is designed for knowledge-base retrieval:

```markdown
## Product line Model-123

- Brand: Example
- Model: Model-123
- Category: Power Supply
- Voltage: 0-30 V
- Current: 0-5 A
```

Each concrete model should become its own section. Series-level text is useful only when no concrete model exists.

## Quick Start

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Set an API key in `.env`:

```dotenv
PDF_VISION_PROVIDER=qwen
DASHSCOPE_API_KEY=
```

Put PDFs into a local `pdf/` directory and run:

```powershell
python pdf_catalog_to_rag_markdown.py --pdf-dir pdf --output-dir pdf_md
```

Process a single PDF:

```powershell
python pdf_catalog_to_rag_markdown.py pdf\catalog.pdf --output-dir pdf_md
```

Dry run without API calls:

```powershell
python pdf_catalog_to_rag_markdown.py pdf\catalog.pdf --dry-run --max-pages 5 --output-dir pdf_md_test
```

## Output Directory

```text
pdf_md/
├── catalog.md
├── _pages/catalog/page_0001.jpg
├── _windows/catalog/window_0001_p0001-0004.md
└── _logs/catalog/summary.json
```

`_pages`, `_windows`, and `_logs` are intentionally ignored by Git.

## Documentation

- [Architecture](./docs/ARCHITECTURE.md)
- [Local Run Guide](./docs/LOCAL_RUN.md)
- [RAG Workflow](./docs/RAG_WORKFLOW.md)
- [Chinese README](./README_CN.md)

## License

MIT. See [LICENSE](./LICENSE).

