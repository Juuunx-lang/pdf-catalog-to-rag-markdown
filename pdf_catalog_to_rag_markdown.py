#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Convert product-catalog PDFs to product-oriented Markdown with a vision model.

Pipeline:
1. Render PDF pages to JPEG images with PyMuPDF.
2. Build overlapping page windows, e.g. 1-4, 3-6, 5-8.
3. Send each window to an OpenAI-compatible chat completions API.
4. Ask the vision model to output constrained Markdown only for the owned pages.
5. Merge window Markdown sections and lightly deduplicate repeated products/lines.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

import requests
from PIL import Image
from tqdm import tqdm

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover - handled at runtime
    fitz = None


DEFAULT_PROVIDER = "qwen"
DEFAULT_QWEN_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_QWEN_MODEL = "qwen3.6-plus"
DEFAULT_MIMO_BASE_URL = "https://api.xiaomimimo.com/v1"
DEFAULT_MIMO_TOKEN_PLAN_BASE_URL = "https://token-plan-cn.xiaomimimo.com/v1"
DEFAULT_MIMO_MODEL = "mimo-v2-omni"
DEFAULT_OUTPUT_DIR = "pdf_md"
DEFAULT_PDF_DIR = "pdf"
DEFAULT_WINDOW_SIZE = 4
DEFAULT_OVERLAP = 2
DEFAULT_DPI = 220
DEFAULT_MAX_SIDE = 2200
DEFAULT_JPEG_QUALITY = 88
DEFAULT_MAX_TOKENS = 64000
DEFAULT_TIMEOUT = 180
SUPPORTED_PROVIDERS = {"qwen", "mimo"}


def load_env_file(path: Path) -> None:
    """Load simple KEY=VALUE pairs from a .env file without overriding existing env vars."""
    if not path.exists():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key or key in os.environ:
            continue
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        os.environ[key] = value


def env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value in (None, ""):
        return default
    try:
        return int(value)
    except ValueError:
        print(f"[WARN] Invalid integer for {name}: {value!r}; using {default}")
        return default


def env_optional_int(name: str) -> int | None:
    value = os.getenv(name)
    if value in (None, ""):
        return None
    try:
        return int(value)
    except ValueError:
        print(f"[WARN] Invalid integer for {name}: {value!r}; ignoring it")
        return None


def env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value in (None, ""):
        return default
    try:
        return float(value)
    except ValueError:
        print(f"[WARN] Invalid float for {name}: {value!r}; using {default}")
        return default


@dataclass(frozen=True)
class PageImage:
    page_no: int
    path: Path


@dataclass(frozen=True)
class PageWindow:
    index: int
    start_page: int
    end_page: int
    owned_start: int
    owned_end: int

    @property
    def pages(self) -> list[int]:
        return list(range(self.start_page, self.end_page + 1))

    @property
    def owned_pages_text(self) -> str:
        if self.owned_start == self.owned_end:
            return f"第 {self.owned_start} 页"
        return f"第 {self.owned_start}-{self.owned_end} 页"

    @property
    def window_pages_text(self) -> str:
        if self.start_page == self.end_page:
            return f"第 {self.start_page} 页"
        return f"第 {self.start_page}-{self.end_page} 页"


def slugify_stem(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return cleaned[:120] or "pdf"


def ensure_dependencies() -> None:
    if fitz is None:
        raise RuntimeError(
            "Missing dependency PyMuPDF. Install with: python -m pip install PyMuPDF"
        )


def normalize_provider(provider: str) -> str:
    normalized = provider.strip().lower()
    if normalized not in SUPPORTED_PROVIDERS:
        raise ValueError(f"Unsupported provider {provider!r}; choose from: {', '.join(sorted(SUPPORTED_PROVIDERS))}")
    return normalized


def provider_env_names(provider: str) -> tuple[str, ...]:
    if provider == "mimo":
        return ("MIMO_API_KEY", "XIAOMI_MIMO_API_KEY")
    return ("DASHSCOPE_API_KEY", "ALIYUN_BAILIAN_API_KEY", "QWEN_API_KEY")


def resolve_api_key(args: argparse.Namespace) -> str | None:
    if args.api_key:
        return args.api_key
    for env_name in provider_env_names(args.provider):
        value = os.getenv(env_name)
        if value:
            return value
    return None


def apply_provider_defaults(args: argparse.Namespace) -> None:
    args.provider = normalize_provider(args.provider)

    if args.model is None:
        if args.provider == "mimo":
            args.model = env_str("MIMO_MODEL", DEFAULT_MIMO_MODEL)
        else:
            args.model = env_str("QWEN_MODEL", DEFAULT_QWEN_MODEL)

    if args.base_url is None:
        if args.provider == "mimo":
            key_hint = args.api_key or os.getenv("MIMO_API_KEY") or os.getenv("XIAOMI_MIMO_API_KEY") or ""
            default_base_url = (
                DEFAULT_MIMO_TOKEN_PLAN_BASE_URL if key_hint.strip().startswith("tp-") else DEFAULT_MIMO_BASE_URL
            )
            args.base_url = env_str("MIMO_BASE_URL", default_base_url)
        else:
            args.base_url = env_str("QWEN_BASE_URL", DEFAULT_QWEN_BASE_URL)

    if args.max_tokens is None:
        if args.provider == "mimo":
            args.max_tokens = env_int("MIMO_MAX_TOKENS", 128000)
        else:
            args.max_tokens = env_int("QWEN_MAX_TOKENS", DEFAULT_MAX_TOKENS)

    if args.temperature is None:
        if args.provider == "mimo":
            args.temperature = env_float("MIMO_TEMPERATURE", 0.1)
        else:
            args.temperature = env_float("QWEN_TEMPERATURE", 0.1)

    if args.timeout is None:
        if args.provider == "mimo":
            args.timeout = env_int("MIMO_TIMEOUT", DEFAULT_TIMEOUT)
        else:
            args.timeout = env_int("QWEN_TIMEOUT", DEFAULT_TIMEOUT)

    if args.retries is None:
        if args.provider == "mimo":
            args.retries = env_int("MIMO_RETRIES", 2)
        else:
            args.retries = env_int("QWEN_RETRIES", 2)

    if args.sleep is None:
        if args.provider == "mimo":
            args.sleep = env_float("MIMO_SLEEP", 0.5)
        else:
            args.sleep = env_float("QWEN_SLEEP", 0.5)

    if args.workers is None:
        if args.provider == "mimo":
            args.workers = env_int("MIMO_WORKERS", 1)
        else:
            args.workers = env_int("QWEN_WORKERS", 1)


def iter_pdf_files(pdf_paths: Sequence[str], pdf_dir: Path, pattern: str) -> list[Path]:
    if pdf_paths:
        files = [Path(item).expanduser().resolve() for item in pdf_paths]
    else:
        files = sorted(pdf_dir.glob(pattern))
    return [path for path in files if path.is_file() and path.suffix.lower() == ".pdf"]


def render_pdf_pages(
    pdf_path: Path,
    pages_dir: Path,
    dpi: int,
    max_side: int,
    jpeg_quality: int,
    max_pages: int | None,
    start_page: int,
    end_page: int | None,
    force: bool,
) -> list[PageImage]:
    ensure_dependencies()
    pages_dir.mkdir(parents=True, exist_ok=True)
    rendered: list[PageImage] = []
    scale = dpi / 72.0

    with fitz.open(pdf_path) as doc:
        doc_pages = len(doc)
        first_page = max(1, start_page)
        last_page = doc_pages if end_page is None else min(doc_pages, end_page)
        if max_pages is not None:
            last_page = min(last_page, first_page + max_pages - 1)
        if first_page > doc_pages or last_page < first_page:
            return []

        page_range = range(first_page - 1, last_page)
        render_desc = f"Render {pdf_path.name} p{first_page}-{last_page}"
        for page_index in tqdm(page_range, desc=render_desc, unit="page"):
            page_no = page_index + 1
            image_path = pages_dir / f"page_{page_no:04d}.jpg"
            if image_path.exists() and not force:
                rendered.append(PageImage(page_no=page_no, path=image_path))
                continue

            page = doc.load_page(page_index)
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
            if max_side and max(image.size) > max_side:
                image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            image.save(image_path, "JPEG", quality=jpeg_quality, optimize=True)
            rendered.append(PageImage(page_no=page_no, path=image_path))

    return rendered


def build_page_windows(
    total_pages: int,
    window_size: int,
    overlap: int,
    first_page: int = 1,
) -> list[PageWindow]:
    if total_pages <= 0:
        return []
    if first_page <= 0:
        raise ValueError("first_page must be greater than 0")
    if window_size <= 0:
        raise ValueError("window_size must be greater than 0")
    if overlap < 0 or overlap >= window_size:
        raise ValueError("overlap must be >= 0 and smaller than window_size")

    stride = window_size - overlap
    last_page = first_page + total_pages - 1
    windows: list[PageWindow] = []
    start = first_page
    while start <= last_page:
        end = min(last_page, start + window_size - 1)
        is_last = end == last_page
        owned_end = end if is_last else min(last_page, start + stride - 1)
        windows.append(
            PageWindow(
                index=len(windows) + 1,
                start_page=start,
                end_page=end,
                owned_start=start,
                owned_end=owned_end,
            )
        )
        if is_last:
            break
        start += stride
    return windows


def encode_image_as_data_url(path: Path) -> str:
    mime = "image/jpeg"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def build_extraction_prompt(pdf_name: str, window: PageWindow) -> str:
    return f"""你会收到产品目录 PDF 中连续的 {len(window.pages)} 页图片。

PDF 文件名：{pdf_name}
当前窗口页码范围：{window.window_pages_text}
本窗口负责页：{window.owned_pages_text}

任务：
1. 识别具体产品型号，以及该型号对应的全部产品参数。
2. 必须按“具体型号”拆分产品，不要只按系列名输出。比如页面中有 TH521-35-20、TH521-35-20C、TH521-35-200，就分别输出 3 个产品。
3. 只输出“具体产品型号首次出现在本窗口负责页”的产品。判断归属时以型号首次出现页为准，不以系列标题首次出现页为准。
4. 如果具体型号首次出现在负责页内，但参数延续到当前窗口其他页，可以结合本窗口全部图片补全。
5. 如果某个具体型号首次出现在负责页之外，不要输出它；重叠页只用于理解上下文。
6. 如果页面只有系列名、完全没有具体型号，才允许用系列名作为标题；一旦看到具体型号，必须拆到型号级。
7. 不要输出目录、页眉、页脚、广告语、公司介绍、重复导航文字。
8. 不要编造没有看到的参数；不确定的内容直接省略。

输出格式必须严格使用 Markdown：

## 产品线名称 具体产品型号

- 参数名：参数值
- 参数名：参数值

## 产品线名称 具体产品型号

- 参数名：参数值

规则：
- 只输出 Markdown 正文，不要解释，不要代码块。
- 产品标题必须使用二级标题“## ”，标题必须同时包含产品线/产品名称和具体型号。
- 标题格式固定为“## 产品线名称 具体型号”，例如“## TH510系列半导体C-V特性分析仪 TH511”，不要只写“## TH511”。
- 参数统一使用无序列表“- 参数名：参数值”。
- 不要使用 LaTeX、HTML、缩进子列表或多级列表；所有参数都用一级“- 参数名：参数值”。
- 保留型号、量程、精度、尺寸、接口、带宽、通道数、电源、附件等关键参数。
- 图片或表格中出现多个具体型号时，必须把所有型号全部输出。
- 表格列代表不同型号时，每一列型号都是一个产品；表格行代表不同型号时，每一行型号都是一个产品。
- 系列共享参数要复制到每个具体型号下面；型号差异参数要按表格对应关系分别写到各自型号下面。
- 如果某个参数对多个型号相同，可以在每个型号下重复写，不能只写在系列标题下。
- 尽量逐行抽取参数，不要把多个表格行压缩成一句摘要；嵌套表格可用“参数组-子项：值”的格式。
- 图形扫描、列表扫描、比较器、存储调用、接口、标配附件等分组下的每个子项都要单独输出。
- 必须保留适用范围说明，例如“仅TH513”“仅TH511和TH512”“可选配”等；不能把只适用于某型号的功能写成所有型号通用。
- 附件没有标注适用范围时视为所有型号通用；有“仅某型号”时只写到对应型号下面。
- 不要因为内容较多而省略表格后半部分，优先完整保留参数名和值。
- 数字、单位、小数位、0 的个数必须按图片原文抄写，不能改写或四舍五入。
- 不要输出“推断”“可能”“根据正文”等解释性词语；如果表格明确跨列合并，直接把该值复制到对应型号。
- 如果本窗口没有符合条件的产品，输出空字符串。"""


def strip_markdown_noise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:markdown|md)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text).strip()
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    return text.strip()


def make_messages(pdf_name: str, page_images: Sequence[PageImage], window: PageWindow) -> list[dict]:
    content: list[dict] = []
    for page in page_images:
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": encode_image_as_data_url(page.path)},
            }
        )
        content.append({"type": "text", "text": f"上面这张图片是第 {page.page_no} 页。"})
    content.append({"type": "text", "text": build_extraction_prompt(pdf_name, window)})
    return [
        {
            "role": "system",
            "content": (
                "你是严谨的产品目录信息抽取助手。你只根据图片内容输出受约束的 Markdown，"
                "不得编造、不得解释、不得输出代码块。"
            ),
        },
        {"role": "user", "content": content},
    ]


class OpenAICompatibleVisionClient:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        timeout: int,
        max_tokens: int,
        temperature: float,
        high_resolution: bool,
        provider: str,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.high_resolution = high_resolution
        self.provider = provider

    def extract_markdown(self, messages: list[dict], retries: int) -> tuple[str, dict]:
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if self.provider == "mimo":
            payload["max_completion_tokens"] = self.max_tokens
        else:
            payload["max_tokens"] = self.max_tokens
        if self.high_resolution and self.provider == "qwen":
            payload["vl_high_resolution_images"] = True

        headers = {"Content-Type": "application/json"}
        if self.provider == "mimo":
            headers["api-key"] = self.api_key
        else:
            headers["Authorization"] = f"Bearer {self.api_key}"

        last_error: Exception | None = None
        for attempt in range(retries + 1):
            try:
                response = requests.post(url, headers=headers, json=payload, timeout=self.timeout)
                if response.status_code >= 400:
                    message = response.text[:1200]
                    if response.status_code in {400, 401, 403, 404, 422}:
                        raise PermissionError(f"HTTP {response.status_code}: {message}")
                    raise RuntimeError(f"HTTP {response.status_code}: {message}")
                data = response.json()
                content = data["choices"][0]["message"]["content"]
                return strip_markdown_noise(content), data
            except Exception as exc:  # noqa: BLE001 - CLI should retry and print clear errors
                last_error = exc
                if isinstance(exc, PermissionError):
                    break
                if attempt >= retries:
                    break
                wait_seconds = min(30, 2**attempt)
                print(f"[WARN] API call failed, retrying in {wait_seconds}s: {exc}")
                time.sleep(wait_seconds)
        raise RuntimeError(f"{self.provider} API call failed after {retries + 1} attempts: {last_error}")


def normalize_heading(text: str) -> str:
    text = re.sub(r"^#+\s*", "", text).strip()
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[：:，,。.;；、/\\|()\[\]（）【】{}<>《》\-_]+", "", text)
    return text.lower()


def normalize_line(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text).strip()
    text = re.sub(r"\s+", " ", text)
    return text.lower()


def extract_section_field(lines: Sequence[str], labels: Sequence[str]) -> str | None:
    label_pattern = "|".join(re.escape(label) for label in labels)
    pattern = re.compile(rf"^\s*[-*]?\s*(?:{label_pattern})\s*[：:]\s*(.+?)\s*$")
    for line in lines:
        match = pattern.match(line.strip())
        if not match:
            continue
        value = re.sub(r"\s+", " ", match.group(1)).strip(" ;；。")
        return value or None
    return None


def compose_product_heading(heading: str, lines: Sequence[str]) -> str:
    title = re.sub(r"^#+\s*", "", heading).strip()
    product_name = extract_section_field(lines, ["产品名称", "产品线", "产品系列", "系列名称"])
    product_model = extract_section_field(lines, ["产品型号", "型号"])

    if not product_name or not product_model:
        return heading

    normalized_name = normalize_heading(product_name)
    normalized_model = normalize_heading(product_model)
    normalized_title = normalize_heading(title)

    if normalized_name and normalized_model:
        if normalized_model in normalized_name:
            composed_title = product_name
        else:
            composed_title = f"{product_name} {product_model}"
        if normalized_title != normalize_heading(composed_title):
            return f"## {composed_title}"

    return heading


def split_product_sections(markdown: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    preamble: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    current_heading: str | None = None
    current_lines: list[str] = []

    for raw_line in strip_markdown_noise(markdown).splitlines():
        line = raw_line.rstrip()
        heading_match = re.match(r"^(#{1,2})\s+(.+?)\s*$", line)
        if heading_match:
            if current_heading is not None:
                sections.append((current_heading, current_lines))
            elif current_lines:
                preamble.extend(current_lines)
            current_heading = "## " + heading_match.group(2).strip()
            current_lines = []
            continue
        current_lines.append(line)

    if current_heading is not None:
        sections.append((current_heading, current_lines))
    elif current_lines:
        preamble.extend(current_lines)

    return preamble, sections


def merge_markdown_windows(markdown_parts: Iterable[str]) -> str:
    preamble_seen: set[str] = set()
    product_order: list[str] = []
    product_headings: dict[str, str] = {}
    product_lines: dict[str, list[str]] = {}
    line_seen: dict[str, set[str]] = {}
    fallback_blocks: list[str] = []

    for markdown in markdown_parts:
        cleaned = strip_markdown_noise(markdown)
        if not cleaned:
            continue
        preamble, sections = split_product_sections(cleaned)
        for line in preamble:
            key = normalize_line(line)
            if key and key not in preamble_seen:
                preamble_seen.add(key)
                fallback_blocks.append(line)

        for heading, lines in sections:
            heading = compose_product_heading(heading, lines)
            product_key = normalize_heading(heading)
            if not product_key:
                continue
            if product_key not in product_headings:
                product_headings[product_key] = heading
                product_lines[product_key] = []
                line_seen[product_key] = set()
                product_order.append(product_key)

            trimmed_lines = list(lines)
            while trimmed_lines and not normalize_line(trimmed_lines[0]):
                trimmed_lines.pop(0)
            while trimmed_lines and not normalize_line(trimmed_lines[-1]):
                trimmed_lines.pop()

            for line in trimmed_lines:
                key = normalize_line(line)
                if not key:
                    if product_lines[product_key] and product_lines[product_key][-1] != "":
                        product_lines[product_key].append("")
                    continue
                if key in line_seen[product_key]:
                    continue
                line_seen[product_key].add(key)
                product_lines[product_key].append(line)

    output: list[str] = []
    if fallback_blocks:
        output.extend(fallback_blocks)
        output.append("")

    for product_key in product_order:
        if output and output[-1] != "":
            output.append("")
        output.append(product_headings[product_key])
        output.append("")
        lines = product_lines[product_key]
        while lines and lines[0] == "":
            lines = lines[1:]
        while lines and lines[-1] == "":
            lines = lines[:-1]
        output.extend(lines)
        output.append("")

    return "\n".join(output).strip() + ("\n" if output else "")


def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def add_usage_totals(totals: dict, usage: dict) -> None:
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = usage.get(key)
        if isinstance(value, int):
            totals[key] = totals.get(key, 0) + value
    prompt_details = usage.get("prompt_tokens_details") or {}
    completion_details = usage.get("completion_tokens_details") or {}
    for key, value in prompt_details.items():
        if isinstance(value, int):
            totals[f"prompt_{key}"] = totals.get(f"prompt_{key}", 0) + value
    for key, value in completion_details.items():
        if isinstance(value, int):
            totals[f"completion_{key}"] = totals.get(f"completion_{key}", 0) + value


def read_cached_window(path: Path) -> str | None:
    if path.exists():
        return path.read_text(encoding="utf-8")
    return None


def read_json_if_exists(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def process_pdf(
    pdf_path: Path,
    args: argparse.Namespace,
    client: OpenAICompatibleVisionClient | None,
) -> Path:
    process_started_at = time.perf_counter()
    output_dir = Path(args.output_dir)
    stem = slugify_stem(pdf_path.stem)
    pages_dir = output_dir / "_pages" / stem
    windows_dir = output_dir / "_windows" / stem
    logs_dir = output_dir / "_logs" / stem
    final_path = output_dir / f"{stem}.md"

    page_images = render_pdf_pages(
        pdf_path=pdf_path,
        pages_dir=pages_dir,
        dpi=args.dpi,
        max_side=args.max_side,
        jpeg_quality=args.jpeg_quality,
        max_pages=args.max_pages,
        start_page=args.start_page,
        end_page=args.end_page,
        force=args.force_render,
    )
    if not page_images:
        raise RuntimeError(f"No pages rendered from {pdf_path.name}; check --start-page/--end-page")
    page_by_no = {page.page_no: page for page in page_images}
    windows = build_page_windows(
        len(page_images),
        args.window_size,
        args.overlap,
        first_page=page_images[0].page_no,
    )
    if args.max_windows is not None:
        windows = windows[: args.max_windows]

    save_json(
        logs_dir / "manifest.json",
        {
            "pdf": str(pdf_path),
            "provider": args.provider,
            "total_rendered_pages": len(page_images),
            "start_page": page_images[0].page_no,
            "end_page": page_images[-1].page_no,
            "window_size": args.window_size,
            "overlap": args.overlap,
            "windows": [asdict(window) for window in windows],
        },
    )

    if args.dry_run:
        print(f"[DRY-RUN] {pdf_path.name}: rendered {len(page_images)} pages, built {len(windows)} windows")
        return final_path

    extraction_started_at = time.perf_counter()
    markdown_by_window: dict[int, str] = {}
    window_records: list[dict] = []
    usage_totals: dict = {}

    def extract_window(window: PageWindow) -> tuple[int, str, dict]:
        window_name = f"window_{window.index:04d}_p{window.start_page:04d}-{window.end_page:04d}.md"
        raw_md_path = windows_dir / window_name
        selected_pages = [page_by_no[page_no] for page_no in window.pages]
        messages = make_messages(pdf_path.name, selected_pages, window)
        if client is None:
            raise RuntimeError("API client is not configured")
        window_started_at = time.perf_counter()
        markdown, response_data = client.extract_markdown(messages, retries=args.retries)
        window_elapsed = time.perf_counter() - window_started_at
        usage = response_data.get("usage", {})

        windows_dir.mkdir(parents=True, exist_ok=True)
        raw_md_path.write_text(markdown.strip() + ("\n" if markdown.strip() else ""), encoding="utf-8")
        save_json(
            logs_dir / f"window_{window.index:04d}.json",
            {
                "window": asdict(window),
                "pages": [str(page.path) for page in selected_pages],
                "provider": args.provider,
                "model": args.model,
                "elapsed_seconds": round(window_elapsed, 3),
                "usage": usage,
                "finish_reason": response_data.get("choices", [{}])[0].get("finish_reason"),
            },
        )
        return (
            window.index,
            markdown,
            {
                "window": asdict(window),
                "cached": False,
                "elapsed_seconds": round(window_elapsed, 3),
                "output_chars": len(markdown),
                "usage": usage,
            },
        )

    progress = tqdm(total=len(windows), desc=f"Extract {pdf_path.name}", unit="window")
    futures = {}
    try:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as executor:
            for window in windows:
                window_name = f"window_{window.index:04d}_p{window.start_page:04d}-{window.end_page:04d}.md"
                raw_md_path = windows_dir / window_name
                log_path = logs_dir / f"window_{window.index:04d}.json"
                cached_log = read_json_if_exists(log_path)
                cached = None if args.force_api else read_cached_window(raw_md_path)
                if (
                    cached is not None
                    and args.rerun_finish_reason
                    and cached_log
                    and cached_log.get("finish_reason") == args.rerun_finish_reason
                ):
                    cached = None
                if cached is not None:
                    cached_usage = cached_log.get("usage", {}) if cached_log else {}
                    add_usage_totals(usage_totals, cached_usage)
                    markdown_by_window[window.index] = cached
                    window_records.append(
                        {
                            "window": asdict(window),
                            "cached": True,
                            "elapsed_seconds": 0.0,
                            "output_chars": len(cached),
                            "finish_reason": cached_log.get("finish_reason") if cached_log else None,
                            "usage": cached_usage,
                        }
                    )
                    progress.update(1)
                    continue

                futures[executor.submit(extract_window, window)] = window
                if args.sleep > 0 and args.workers > 1:
                    time.sleep(args.sleep)

            for future in as_completed(futures):
                window_index, markdown, record = future.result()
                markdown_by_window[window_index] = markdown
                window_records.append(record)
                add_usage_totals(usage_totals, record.get("usage", {}))
                progress.update(1)
                if args.sleep > 0 and args.workers <= 1:
                    time.sleep(args.sleep)
    finally:
        progress.close()

    window_records.sort(key=lambda item: item["window"]["index"])
    markdown_parts = [markdown_by_window.get(window.index, "") for window in windows]
    final_markdown = merge_markdown_windows(markdown_parts)
    output_dir.mkdir(parents=True, exist_ok=True)
    final_path.write_text(final_markdown, encoding="utf-8")
    total_elapsed = time.perf_counter() - process_started_at
    extraction_elapsed = time.perf_counter() - extraction_started_at
    api_windows = [record for record in window_records if not record.get("cached")]
    api_elapsed_values = [record["elapsed_seconds"] for record in api_windows]
    save_json(
        logs_dir / "summary.json",
        {
            "pdf": str(pdf_path),
            "output": str(final_path),
            "provider": args.provider,
            "model": args.model,
            "total_pages": len(page_images),
            "window_count": len(windows),
            "api_window_count": len(api_windows),
            "cached_window_count": len(windows) - len(api_windows),
            "total_elapsed_seconds": round(total_elapsed, 3),
            "extraction_elapsed_seconds": round(extraction_elapsed, 3),
            "average_api_window_seconds": round(sum(api_elapsed_values) / len(api_elapsed_values), 3)
            if api_elapsed_values
            else 0.0,
            "usage_totals": usage_totals,
            "window_records": window_records,
        },
    )
    print(f"[OK] Wrote {final_path}")
    return final_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Render PDFs to images and ask a vision model to extract product Markdown."
    )
    parser.add_argument("pdfs", nargs="*", help="PDF files to process. Defaults to --pdf-dir/*.pdf")
    parser.add_argument(
        "--provider",
        default=env_str("PDF_VISION_PROVIDER", DEFAULT_PROVIDER),
        choices=sorted(SUPPORTED_PROVIDERS),
        help="Vision model provider: qwen or mimo",
    )
    parser.add_argument("--pdf-dir", default=env_str("PDF_INPUT_DIR", DEFAULT_PDF_DIR), help="Directory used when no PDF file is specified")
    parser.add_argument("--pattern", default=env_str("PDF_PATTERN", "*.pdf"), help="PDF glob pattern inside --pdf-dir")
    parser.add_argument("--output-dir", default=env_str("PDF_MD_OUTPUT_DIR", DEFAULT_OUTPUT_DIR), help="Output directory for Markdown and caches")
    parser.add_argument("--model", default=None, help="Vision model name. Defaults by provider")
    parser.add_argument("--base-url", default=None, help="OpenAI-compatible API base URL. Defaults by provider")
    parser.add_argument("--api-key", default=None, help="API key. Defaults by provider env vars")
    parser.add_argument("--window-size", type=int, default=env_int("PDF_WINDOW_SIZE", DEFAULT_WINDOW_SIZE), help="Pages sent per request")
    parser.add_argument("--overlap", type=int, default=env_int("PDF_OVERLAP", DEFAULT_OVERLAP), help="Overlapped pages between requests")
    parser.add_argument("--dpi", type=int, default=env_int("PDF_RENDER_DPI", DEFAULT_DPI), help="PDF render DPI")
    parser.add_argument("--max-side", type=int, default=env_int("PDF_IMAGE_MAX_SIDE", DEFAULT_MAX_SIDE), help="Downscale images to this max side")
    parser.add_argument("--jpeg-quality", type=int, default=env_int("PDF_JPEG_QUALITY", DEFAULT_JPEG_QUALITY), help="Rendered JPEG quality")
    parser.add_argument("--start-page", type=int, default=env_int("PDF_START_PAGE", 1), help="First PDF page to render/process")
    parser.add_argument("--end-page", type=int, default=env_optional_int("PDF_END_PAGE"), help="Last PDF page to render/process")
    parser.add_argument("--max-pages", type=int, default=None, help="Only render/process N pages from --start-page")
    parser.add_argument("--max-windows", type=int, default=None, help="Only process the first N windows")
    parser.add_argument("--max-tokens", type=int, default=None, help="Max output tokens per window. Defaults by provider")
    parser.add_argument("--temperature", type=float, default=None, help="Model temperature. Defaults by provider")
    parser.add_argument("--timeout", type=int, default=None, help="HTTP timeout in seconds. Defaults by provider")
    parser.add_argument("--retries", type=int, default=None, help="API retry count after the first attempt. Defaults by provider")
    parser.add_argument("--sleep", type=float, default=None, help="Sleep seconds between API calls. Defaults by provider")
    parser.add_argument("--workers", type=int, default=None, help="Parallel API window workers. Defaults by provider")
    parser.add_argument("--rerun-finish-reason", default=None, help="Rerun cached windows whose prior finish_reason matches this value, e.g. length")
    parser.add_argument("--force-render", action="store_true", help="Render page images again even if cached")
    parser.add_argument("--force-api", action="store_true", help="Call the API again even if window Markdown exists")
    parser.add_argument("--no-high-resolution", action="store_true", help="Do not set vl_high_resolution_images")
    parser.add_argument("--dry-run", action="store_true", help="Render pages and write manifests without API calls")
    parser.add_argument("--continue-on-error", action="store_true", help="Continue processing later PDFs if one PDF fails")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    load_env_file(Path(".env"))
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        apply_provider_defaults(args)
        ensure_dependencies()
        pdf_dir = Path(args.pdf_dir)
        pdf_files = iter_pdf_files(args.pdfs, pdf_dir, args.pattern)
        if not pdf_files:
            print(f"[ERROR] No PDF files found. Check --pdf-dir {pdf_dir} or pass files explicitly.")
            return 2

        client = None
        if not args.dry_run:
            api_key = resolve_api_key(args)
            if not api_key:
                key_name = "MIMO_API_KEY" if args.provider == "mimo" else "DASHSCOPE_API_KEY"
                print(
                    f"[ERROR] Missing API key. Set {key_name} or pass --api-key.\n"
                    f"Example: $env:{key_name}='sk-xxx'; python pdf_catalog_to_rag_markdown.py pdf\\同惠.pdf"
                )
                return 2
            client = OpenAICompatibleVisionClient(
                api_key=api_key,
                base_url=args.base_url,
                model=args.model,
                timeout=args.timeout,
                max_tokens=args.max_tokens,
                temperature=args.temperature,
                high_resolution=not args.no_high_resolution,
                provider=args.provider,
            )

        failures: list[tuple[Path, str]] = []
        for pdf_path in pdf_files:
            try:
                process_pdf(pdf_path=pdf_path, args=args, client=client)
            except Exception as exc:
                if not args.continue_on_error:
                    raise
                failures.append((pdf_path, str(exc)))
                print(f"[ERROR] {pdf_path.name}: {exc}")
                print("[WARN] Continuing with next PDF because --continue-on-error is set.")
        if failures:
            print("[ERROR] Some PDFs failed:")
            for failed_pdf, reason in failures:
                print(f"  - {failed_pdf.name}: {reason}")
            return 1
        return 0
    except KeyboardInterrupt:
        print("\n[WARN] Interrupted.")
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI top-level error reporting
        print(f"[ERROR] {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

