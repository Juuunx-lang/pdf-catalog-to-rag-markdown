# Local Run Guide

## Requirements

- Python 3.10+.
- A vision-capable OpenAI-compatible model endpoint.
- PDFs you are allowed to process.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

## Dry Run

```powershell
python pdf_catalog_to_rag_markdown.py pdf\catalog.pdf --dry-run --max-pages 5 --output-dir pdf_md_test
```

Use dry-run first to confirm page rendering and window planning.

## Full Run

```powershell
python pdf_catalog_to_rag_markdown.py pdf\catalog.pdf --output-dir pdf_md
```

## Rerun Failed or Truncated Windows

```powershell
python pdf_catalog_to_rag_markdown.py pdf\catalog.pdf --output-dir pdf_md --rerun-finish-reason length
```

## Ignore Cache

```powershell
python pdf_catalog_to_rag_markdown.py pdf\catalog.pdf --output-dir pdf_md --force-api
```
