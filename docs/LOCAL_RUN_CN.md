# 本地运行指南

## 环境要求

- Python 3.10+。
- 可用的视觉模型 API。
- 你有权处理的 PDF 文件。

## 安装

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

在 `.env` 中填入模型 API key。

## dry-run

先做 dry-run，确认 PDF 能被正常渲染、窗口规划合理：

```powershell
python pdf_catalog_to_rag_markdown.py pdf\catalog.pdf --dry-run --max-pages 5 --output-dir pdf_md_test
```

## 正式转换

```powershell
python pdf_catalog_to_rag_markdown.py pdf\catalog.pdf --output-dir pdf_md
```

## 批量转换

```powershell
python pdf_catalog_to_rag_markdown.py --pdf-dir pdf --output-dir pdf_md
```

## 常见重跑方式

只重跑被截断的窗口：

```powershell
python pdf_catalog_to_rag_markdown.py pdf\catalog.pdf --output-dir pdf_md --rerun-finish-reason length
```

忽略窗口缓存，重新请求模型：

```powershell
python pdf_catalog_to_rag_markdown.py pdf\catalog.pdf --output-dir pdf_md --force-api
```
