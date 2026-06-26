# Architecture

## Modules

| Module | Responsibility |
| --- | --- |
| `render_pdf_pages()` | Render PDF pages to JPEG files with PyMuPDF. |
| `build_page_windows()` | Build overlapping windows and owned page ranges. |
| `make_messages()` | Convert page images and extraction prompt into chat-completion messages. |
| `OpenAICompatibleVisionClient` | Call Qwen/MiMo/OpenAI-compatible vision endpoints. |
| `merge_markdown_windows()` | Merge product sections and deduplicate repeated lines. |
| `process_pdf()` | Orchestrate one PDF from rendering to final Markdown. |

## Cache Layers

The pipeline caches:

- rendered page images under `_pages`,
- raw model output under `_windows`,
- manifests and usage summaries under `_logs`.

This lets you rerun only failed windows or inspect a single bad extraction without reprocessing the whole PDF.

## Provider Abstraction

The client uses an OpenAI-compatible `/chat/completions` interface. Provider-specific differences are limited to API key header names and max-token field names.
