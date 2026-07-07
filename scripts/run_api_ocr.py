#!/usr/bin/env python
"""
run_api_ocr.py
==============

调用 PaddleOCR API，将 PDF 一步转为 Markdown + JSON。

用法::

    # 单文件
    python scripts/run_api_ocr.py --input data/pdf/数学书.pdf

    # 批量处理目录下所有 PDF
    python scripts/run_api_ocr.py --input data/pdf

    # 指定 Token
    python scripts/run_api_ocr.py --input foo.pdf --token YOUR_TOKEN

    # 用环境变量 (推荐)
    set PADDLEOCR_TOKEN=YOUR_TOKEN
    python scripts/run_api_ocr.py --input data/pdf

输出::

    data/ocr/<pdf_name>.md       ← 每页合并的 Markdown
    data/json/<pdf_name>.json    ← API 原始 JSON 结果
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Optional

import requests

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from src.config import Config
from src.utils import find_files, fix_console_encoding, write_json

logger = logging.getLogger(__name__)

# ── API 常量 ───────────────────────────────────────────────────────────────────
JOB_URL = "https://paddleocr.aistudio-app.com/api/v2/ocr/jobs"
DEFAULT_MODEL = "PaddleOCR-VL-1.6"
POLL_INTERVAL = 5  # 秒


class PaddleOCRClient:
    """PaddleOCR API 客户端。

    用法::

        client = PaddleOCRClient(token="xxx")
        result = client.process(Path("book.pdf"), output_dir=Path("data/ocr"))
        # result["md_path"]  → Markdown 文件路径
        # result["json_path"] → JSON 文件路径
    """

    def __init__(
        self,
        token: str,
        *,
        model: str = DEFAULT_MODEL,
        timeout: int = 600,
    ) -> None:
        """
        Args:
            token: API Token (从 PaddleOCR 平台获取)
            model: 模型名称
            timeout: 单个 Job 最大等待秒数
        """
        self.token = token
        self.model = model
        self.timeout = timeout
        self.headers = {"Authorization": f"bearer {token}"}
        self._session = requests.Session()
        self._session.headers.update(self.headers)

    # ── 主流程 ────────────────────────────────────────────────────────────

    def process(
        self,
        pdf_path: Path,
        *,
        output_md: Optional[Path] = None,
        output_json: Optional[Path] = None,
        output_dir: Optional[Path] = None,
    ) -> dict[str, Any]:
        """处理单个 PDF 文件。

        Args:
            pdf_path: PDF 文件路径
            output_md:  输出 Markdown 路径 (优先级最高)
            output_json: 输出 JSON 路径
            output_dir:  输出目录 (自动以 pdf 名命名)

        Returns:
            {"md_path": Path, "json_path": Path, "pages": int, "job_id": str}
        """
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF 不存在: {pdf_path}")

        # 确定输出路径
        stem = pdf_path.stem
        output_dir = Path(output_dir or Path("data/ocr"))
        md_path = output_md or (output_dir / f"{stem}.md")
        json_path = output_json or (Path("data/json") / f"{stem}.json")

        logger.info("提交 PDF: %s", pdf_path)
        logger.info("模型: %s", self.model)

        # 1. 提交 Job
        job_id = self._submit_job(pdf_path)

        # 2. 轮询等待
        jsonl_url = self._poll_job(job_id)

        # 3. 下载结果
        result = self._download_result(jsonl_url, md_path, json_path)

        logger.info("完成: %s → %s (%d 页)", pdf_path.name, md_path, result["pages"])
        return result

    # ── 1. 提交 ──────────────────────────────────────────────────────────

    def _submit_job(self, pdf_path: Path) -> str:
        """提交 OCR Job，返回 jobId。"""
        optional_payload = {
            "useDocOrientationClassify": False,
            "useDocUnwarping": False,
            "useChartRecognition": False,
        }

        data = {
            "model": self.model,
            "optionalPayload": json.dumps(optional_payload),
        }

        with open(pdf_path, "rb") as f:
            files = {"file": f}
            resp = self._session.post(JOB_URL, data=data, files=files)

        if resp.status_code != 200:
            logger.error("提交失败: %s %s", resp.status_code, resp.text[:200])
            raise RuntimeError(f"API 提交失败: {resp.status_code}")

        job_id: str = resp.json()["data"]["jobId"]
        logger.info("Job 已提交: %s", job_id)
        return job_id

    # ── 2. 轮询 ──────────────────────────────────────────────────────────

    def _poll_job(self, job_id: str) -> str:
        """轮询直到 Job 完成，返回 jsonl_url。"""
        start = time.time()
        last_progress = ""

        while True:
            elapsed = time.time() - start
            if elapsed > self.timeout:
                raise TimeoutError(f"Job {job_id} 超时 ({self.timeout}s)")

            resp = self._session.get(f"{JOB_URL}/{job_id}")
            if resp.status_code != 200:
                raise RuntimeError(f"轮询失败: {resp.status_code}")

            state: str = resp.json()["data"]["state"]

            if state == "done":
                extracted = resp.json()["data"]["extractProgress"]["extractedPages"]
                jsonl_url: str = resp.json()["data"]["resultUrl"]["jsonUrl"]
                logger.info("Job 完成: %s, %d 页, 耗时 %.0fs", job_id, extracted, elapsed)
                return jsonl_url

            elif state == "failed":
                error_msg = resp.json()["data"].get("errorMsg", "未知错误")
                raise RuntimeError(f"Job {job_id} 失败: {error_msg}")

            elif state == "running":
                try:
                    total = resp.json()["data"]["extractProgress"]["totalPages"]
                    extracted = resp.json()["data"]["extractProgress"]["extractedPages"]
                    msg = f"进度: {extracted}/{total} 页"
                except KeyError:
                    msg = "running..."
                if msg != last_progress:
                    logger.info(msg)
                    last_progress = msg

            else:
                logger.debug("状态: %s", state)

            time.sleep(POLL_INTERVAL)

    # ── 3. 下载结果 ──────────────────────────────────────────────────────

    def _download_result(
        self, jsonl_url: str, md_path: Path, json_path: Path
    ) -> dict[str, Any]:
        """下载 JSONL 结果，保存 Markdown + 图片 + JSON。

        API 返回的 markdown 中图片为相对路径 (imgs/xxx.jpg)，
        同时 images dict 提供每张图片的下载 URL。
        图片保存到 data/images/<书名>/，src 替换为对应相对路径。
        跳过 layout_det_res_ 开头的布局检测图片。

        Args:
            jsonl_url: JSONL 下载地址 (Baidu BOS 签名 URL)
            md_path:  输出 MD 路径
            json_path: 输出 JSON 路径

        Returns:
            {"md_path": Path, "json_path": Path, "pages": int, "images": int}
        """
        resp = requests.get(jsonl_url, timeout=60)
        if resp.status_code != 200:
            logger.error("下载结果失败 (%s): %s", resp.status_code, resp.text[:500])
        resp.raise_for_status()

        lines = [line.strip() for line in resp.text.strip().split("\n") if line.strip()]

        book_stem = md_path.stem
        image_dir = md_path.parent.parent / "images" / book_stem  # data/images/<书名>/

        all_pages: list[dict[str, Any]] = []
        md_parts: list[str] = []
        page_num = 0
        seen_urls: set[str] = set()
        # 图片原始路径 → 新本地文件名 映射 (用于替换 MD 中的 src)
        src_replacements: dict[str, str] = {}
        total_images = 0

        def _should_skip(img_path: str) -> bool:
            """过滤 layout_det_res_ 开头的布局检测图片。"""
            name = Path(img_path).name
            return name.startswith("layout_det_res_")

        for line in lines:
            page_data = json.loads(line)
            result = page_data.get("result", page_data)
            all_pages.append(page_data)

            layout_results = result.get("layoutParsingResults", [])
            for res in layout_results:
                md_text = res["markdown"]["text"]

                # ── 下载图片 + 记录 src 映射 ──
                for img_rel_path, img_url in res["markdown"]["images"].items():
                    if _should_skip(img_rel_path):
                        continue
                    if img_url in seen_urls:
                        continue
                    seen_urls.add(img_url)

                    # 本地文件名: 取原始路径最后一段 (去掉 imgs/ 前缀)
                    local_name = Path(img_rel_path).name
                    dest = image_dir / local_name

                    try:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        img_resp = requests.get(img_url, timeout=30)
                        if img_resp.status_code == 200:
                            dest.write_bytes(img_resp.content)
                            total_images += 1
                            # 记录: 原始 src → 新的相对路径
                            new_src = f"../images/{book_stem}/{local_name}"
                            src_replacements[img_rel_path] = new_src
                            logger.debug("图片: %s → %s", img_rel_path, new_src)
                        else:
                            logger.warning("图片下载失败 (%s): %s", img_resp.status_code, img_rel_path)
                    except Exception as e:
                        logger.warning("图片下载异常: %s, %s", img_rel_path, e)

                # ── 替换 MD 中的图片路径 ──
                for old_path, new_path in src_replacements.items():
                    md_text = md_text.replace(f'src="{old_path}"', f'src="{new_path}"')
                    # 也处理单引号的情况
                    md_text = md_text.replace(f"src='{old_path}'", f"src='{new_path}'")

                if md_text.strip():
                    if md_parts:
                        md_parts.append("\n\n---\n\n")
                    md_parts.append(f"<!-- 第 {page_num + 1} 页 -->\n\n")
                    md_parts.append(md_text)

                page_num += 1

        # 保存 Markdown (图片 src 已替换)
        md_path.parent.mkdir(parents=True, exist_ok=True)
        full_md = "".join(md_parts)
        md_path.write_text(full_md, encoding="utf-8")
        logger.info("Markdown 已保存: %s (%d 字符)", md_path, len(full_md))

        # 保存原始 JSON (不改动，保留 API 原始结构)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        write_json(json_path, all_pages)
        logger.info("JSON 已保存: %s (%d 页), 图片: %d 张 → %s",
                     json_path, len(all_pages), total_images, image_dir)

        return {
            "md_path": md_path,
            "json_path": json_path,
            "pages": len(all_pages),
            "images": total_images,
        }


# ── CLI ─────────────────────────────────────────────────────────────────────────


def build_argument_parser() -> argparse.ArgumentParser:
    """构建参数解析器。"""
    parser = argparse.ArgumentParser(
        description="PaddleOCR API - PDF 一步转 Markdown + JSON",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
    # 单文件
    python scripts/run_api_ocr.py -i data/pdf/book.pdf

    # 批量处理目录
    python scripts/run_api_ocr.py -i data/pdf

    # 环境变量设置 Token
    set PADDLEOCR_TOKEN=xxx
    python scripts/run_api_ocr.py -i data/pdf

输出:
    data/ocr/<name>.md      合并的 Markdown
    data/json/<name>.json   API 原始 JSON
        """,
    )
    parser.add_argument("--input", "-i", type=Path, required=True,
                        help="PDF 文件路径 或 包含 PDF 的目录")
    parser.add_argument("--token", "-t", default=None,
                        help="PaddleOCR API Token (或设置环境变量 PADDLEOCR_TOKEN)")
    parser.add_argument("--model", "-m", default=DEFAULT_MODEL,
                        help=f"模型名称 (默认 {DEFAULT_MODEL})")
    parser.add_argument("--timeout", type=int, default=1200,
                        help="单个文件最大等待秒数 (默认 1200)")
    parser.add_argument("--output-md-dir", type=Path, default=Path("data/ocr"),
                        help="MD 输出目录 (默认 data/ocr)")
    parser.add_argument("--output-json-dir", type=Path, default=Path("data/json"),
                        help="JSON 输出目录 (默认 data/json)")
    parser.add_argument("--skip-existing", action="store_true", default=True,
                        help="跳过已存在的输出文件 (默认)")
    parser.add_argument("--no-skip", action="store_false", dest="skip_existing",
                        help="强制重新处理")
    return parser


def main() -> None:
    """主入口。"""
    fix_console_encoding()
    args = build_argument_parser().parse_args()

    # ── Token ──
    token = args.token or os.getenv("PADDLEOCR_TOKEN")
    if not token:
        logger.error("请设置 PADDLEOCR_TOKEN 环境变量或使用 --token 参数")
        logger.info("获取 Token: https://paddleocr.aistudio-app.com")
        sys.exit(1)

    # ── 收集 PDF 文件 ──
    input_path: Path = args.input
    if input_path.is_dir():
        pdf_files = find_files(input_path, "*.pdf", recursive=False)
    elif input_path.is_file():
        pdf_files = [input_path]
    else:
        logger.error("输入路径不存在: %s", input_path)
        sys.exit(1)

    if not pdf_files:
        logger.warning("未找到 PDF 文件")
        return

    logger.info("待处理: %d 个 PDF 文件", len(pdf_files))

    # ── 初始化配置 (确保目录存在) ──
    cfg = Config()

    # ── 初始化客户端 ──
    client = PaddleOCRClient(token=token, model=args.model, timeout=args.timeout)

    # ── 逐个处理 ──
    success, skipped, failed = 0, 0, 0
    for pdf in pdf_files:
        stem = pdf.stem
        md_path = args.output_md_dir / f"{stem}.md"
        json_path = args.output_json_dir / f"{stem}.json"

        if args.skip_existing and md_path.exists() and json_path.exists():
            logger.info("跳过已存在: %s", pdf.name)
            skipped += 1
            continue

        try:
            client.process(
                pdf,
                output_md=md_path,
                output_json=json_path,
            )
            success += 1
        except Exception as e:
            logger.error("处理失败: %s, 错误: %s", pdf.name, e)
            failed += 1
            continue

    # ── 统计 ──
    print("\n" + "=" * 50)
    print(f"  处理完成")
    print(f"  成功: {success}  跳过: {skipped}  失败: {failed}")
    print("=" * 50)


if __name__ == "__main__":
    main()
