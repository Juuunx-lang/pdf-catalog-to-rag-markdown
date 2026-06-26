# PDF Catalog to RAG Markdown 中文手册

PDF Catalog to RAG Markdown 是一个把产品目录 PDF、说明书、规格书转换成适合 RAG 知识库使用的 Markdown 的工具。它不是普通的 PDF 转文本，而是面向“产品型号 + 参数”的结构化抽取管线。

这个项目使用视觉大模型。流程是：把 PDF 页面渲染成图片，按重叠窗口分组，把图片发给 OpenAI-compatible 视觉模型，让模型输出产品级 Markdown，最后合并去重，得到可以导入 Dify 等知识库的 Markdown。

这个仓库以源码和示例为主，运行时输入、渲染图片、生成 Markdown 和模型服务配置都由使用者在本地提供。

## 为什么需要这个项目

很多产品资料 PDF 对普通解析器很不友好：

- 参数表跨页。
- 型号在表格列里。
- 合并单元格表达多个型号共用参数。
- 图片、标题和表格位置共同表达含义。
- OCR 只能拿到文字，丢失列和型号的对应关系。
- 直接把 PDF 文本丢进知识库，召回质量很差。

所以这个项目的目标不是“把 PDF 变成一堆文字”，而是“把产品目录变成可检索、可问答、按型号组织的知识库 Markdown”。

## 核心能力

- 使用 PyMuPDF 渲染 PDF 页面。
- 默认按 `4 页窗口 / 2 页重叠` 处理上下文。
- 每个窗口有“负责页”，减少重复输出。
- 调用 OpenAI-compatible 视觉模型。
- 要求输出具体型号级 Markdown。
- 缓存页面图片、窗口 Markdown 和调用日志。
- 合并重复标题和重复参数行。
- 支持 Qwen/DashScope 兼容模式和 MiMo 兼容接口。
- 支持 dry-run，只看渲染和窗口规划，不调用模型。

## 项目结构

```text
pdf-catalog-to-rag-markdown/
├── pdf_catalog_to_rag_markdown.py   # 主转换脚本
├── examples/
│   └── sample_output.md             # mock 输出示例
├── docs/
│   ├── ARCHITECTURE.md              # 架构说明
│   ├── LOCAL_RUN.md                 # 本地运行
│   └── RAG_WORKFLOW.md              # RAG 入库工作流
├── .env.example
├── requirements.txt
└── README_CN.md
```

## 窗口策略

默认：

```text
PDF_WINDOW_SIZE=4
PDF_OVERLAP=2
```

示例：

| 窗口 | 模型看到 | 窗口负责输出 |
| --- | --- | --- |
| 1 | 第 1-4 页 | 第 1-2 页 |
| 2 | 第 3-6 页 | 第 3-4 页 |
| 3 | 第 5-8 页 | 第 5-6 页 |

模型可以参考整个窗口，但只输出“具体型号首次出现在负责页”的产品。这样既能看见跨页上下文，又能减少重复产品。

## 输出格式

推荐输出：

```markdown
## 产品线名称 Model-123

- 品牌：Example
- 型号：Model-123
- 品类：Power Supply
- 电压：0-30 V
- 电流：0-5 A
```

一个具体型号就是一个二级标题。系列共享参数需要复制到每个具体型号下面，方便 RAG 检索。

## 快速开始

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

在 `.env` 填 API key：

```dotenv
PDF_VISION_PROVIDER=qwen
DASHSCOPE_API_KEY=
```

把 PDF 放到本地 `pdf/` 目录：

```powershell
python pdf_catalog_to_rag_markdown.py --pdf-dir pdf --output-dir pdf_md
```

处理单个 PDF：

```powershell
python pdf_catalog_to_rag_markdown.py pdf\catalog.pdf --output-dir pdf_md
```

dry-run：

```powershell
python pdf_catalog_to_rag_markdown.py pdf\catalog.pdf --dry-run --max-pages 5 --output-dir pdf_md_test
```

## 输出目录

```text
pdf_md/
├── catalog.md
├── _pages/catalog/page_0001.jpg
├── _windows/catalog/window_0001_p0001-0004.md
└── _logs/catalog/summary.json
```

这些运行产物默认不进 Git。

## 文档索引

英文：

- [README.md](./README.md)
- [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)
- [docs/LOCAL_RUN.md](./docs/LOCAL_RUN.md)
- [docs/RAG_WORKFLOW.md](./docs/RAG_WORKFLOW.md)

中文：

- [README_CN.md](./README_CN.md)

