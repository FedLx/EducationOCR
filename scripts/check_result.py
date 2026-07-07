#!/usr/bin/env python
"""
check_result.py
===============

OCR 结果校验 / 质量检查脚本。

功能：
- 检查 JSON 结构完整性
- 检查 Markdown 格式
- 检查图片对应关系
- 完整性报告
- 缺失文件检测

用法::

    python scripts/check_result.py
    python scripts/check_result.py --check-images
    python scripts/check_result.py --verbose
    python scripts/check_result.py --report output/report.json
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from src.config import Config
from src.utils import find_files, fix_console_encoding

logger = logging.getLogger(__name__)


# ── 校验器 ──────────────────────────────────────────────────────────────────────


class ResultChecker:
    """OCR 结果校验器。

    用法::

        checker = ResultChecker(cfg)
        report = checker.check_all()
        checker.print_report(report)
    """

    def __init__(self, config: Config) -> None:
        """
        Args:
            config: 全局配置
        """
        self.cfg = config
        self.paths = config.paths

    # ── 全量检查 ──────────────────────────────────────────────────────────

    def check_all(self, *, check_images: bool = False) -> dict[str, Any]:
        """执行全量检查。

        Args:
            check_images: 是否检查图片完整性（耗时较长）

        Returns:
            检查报告 dict
        """
        report: dict[str, Any] = {
            "timestamp": "",
            "summary": {},
            "checks": {},
        }

        report["checks"]["json"] = self.check_json_files()
        report["checks"]["markdown"] = self.check_markdown_files()
        report["checks"]["mapping"] = self.check_pdf_json_md_mapping()
        if check_images:
            report["checks"]["images"] = self.check_images()

        # 汇总
        all_pass = all(
            c.get("status") == "ok"
            for c in report["checks"].values()
        )
        report["summary"] = {
            "overall": "pass" if all_pass else "issues_found",
            "checked_at": _now(),
        }

        return report

    # ── JSON 检查 ─────────────────────────────────────────────────────────

    def check_json_files(self) -> dict[str, Any]:
        """检查 JSON 文件完整性。

        兼容两种 PaddleOCR 输出格式:
        - PaddleOCR-VL:  顶层 list, 每页一个 dict (含 prunedResult/markdown 等)
        - PP-StructureV3: 顶层 dict, 含 "pages" 或 "result" 列表

        Returns:
            检查结果 dict
        """
        json_files = find_files(self.paths.data_json, "*.json")
        result: dict[str, Any] = {
            "status": "ok",
            "total": len(json_files),
            "valid": 0,
            "invalid": 0,
            "empty": 0,
            "format_vl": 0,       # PaddleOCR-VL 格式
            "format_v3": 0,       # PP-StructureV3 格式
            "max_pages": 0,
            "errors": [],
        }

        page_counts: list[int] = []

        for jf in json_files:
            try:
                data = json.loads(jf.read_text(encoding="utf-8"))
                if not data:
                    result["empty"] += 1
                    result["errors"].append(f"{jf.name}: 空 JSON")
                    continue

                # 格式 1: PaddleOCR-VL → 顶层是 list, 每个元素是一页
                if isinstance(data, list):
                    if len(data) > 0 and all(isinstance(item, dict) for item in data):
                        result["valid"] += 1
                        result["format_vl"] += 1
                        page_counts.append(len(data))
                    else:
                        result["empty"] += 1
                        result["errors"].append(f"{jf.name}: 列表为空或格式不符")
                    continue

                # 格式 2: PP-StructureV3 → 顶层是 dict, 含 "pages" 或 "result"
                if isinstance(data, dict):
                    pages = data.get("pages", data.get("result", []))
                    if isinstance(pages, list) and len(pages) > 0:
                        result["valid"] += 1
                        result["format_v3"] += 1
                        page_counts.append(len(pages))
                    elif isinstance(pages, dict) and pages:
                        result["valid"] += 1
                        result["format_v3"] += 1
                        page_counts.append(1)
                    else:
                        result["empty"] += 1
                        result["errors"].append(f"{jf.name}: 无有效页面数据")
                    continue

                # 未知格式
                result["invalid"] += 1
                result["errors"].append(f"{jf.name}: 未知 JSON 结构 (type={type(data).__name__})")

            except json.JSONDecodeError as e:
                result["invalid"] += 1
                result["errors"].append(f"{jf.name}: JSON 解析错误 - {e}")
            except Exception as e:
                result["invalid"] += 1
                result["errors"].append(f"{jf.name}: {e}")

        if page_counts:
            result["max_pages"] = max(page_counts)
            result["avg_pages"] = round(sum(page_counts) / len(page_counts), 1)

        if result["invalid"] > 0 or result["empty"] > 0:
            result["status"] = "issues_found"

        return result

    # ── Markdown 检查 ─────────────────────────────────────────────────────

    def check_markdown_files(self) -> dict[str, Any]:
        """检查 Markdown 文件完整性。

        Returns:
            检查结果 dict
        """
        md_files = find_files(self.paths.data_ocr, "*.md")
        data_md_files = find_files(self.paths.data_markdown, "*.md")
        output_md_files = find_files(self.paths.output_markdown, "*.md")

        all_md = list({f.name: f for f in md_files + data_md_files + output_md_files}.values())

        result: dict[str, Any] = {
            "status": "ok",
            "total": len(all_md),
            "valid": 0,
            "empty": 0,
            "no_frontmatter": 0,
            "errors": [],
        }

        for mf in all_md:
            try:
                content = mf.read_text(encoding="utf-8")
                if not content.strip():
                    result["empty"] += 1
                    result["errors"].append(f"{mf.name}: 空文件")
                    continue
                if not content.startswith("---"):
                    result["no_frontmatter"] += 1
                result["valid"] += 1
            except Exception as e:
                result["errors"].append(f"{mf.name}: {e}")

        if result["empty"] > 0:
            result["status"] = "issues_found"

        return result

    # ── 对应关系检查 ──────────────────────────────────────────────────────

    def check_pdf_json_md_mapping(self) -> dict[str, Any]:
        """检查 PDF / JSON / Markdown 三者对应关系。

        Returns:
            检查结果 dict
        """
        pdf_stems = {f.stem for f in find_files(self.paths.data_pdf, "*.pdf")}
        json_stems = {f.stem for f in find_files(self.paths.data_json, "*.json")}
        ocr_md_stems = {f.stem for f in find_files(self.paths.data_ocr, "*.md")}
        md_stems = {f.stem for f in find_files(self.paths.data_markdown, "*.md")}
        out_md_stems = {f.stem for f in find_files(self.paths.output_markdown, "*.md")}

        all_md_stems = ocr_md_stems | md_stems | out_md_stems

        result: dict[str, Any] = {
            "status": "ok",
            "total_pdf": len(pdf_stems),
            "total_json": len(json_stems),
            "total_md": len(all_md_stems),
            "pdf_no_json": sorted(pdf_stems - json_stems),
            "pdf_no_md": sorted(pdf_stems - all_md_stems),
            "json_no_md": sorted(json_stems - all_md_stems),
            "orphan_json": sorted(json_stems - pdf_stems),
            "orphan_md": sorted(all_md_stems - pdf_stems - json_stems),
        }

        if (result["pdf_no_json"] or result["pdf_no_md"] or
                result["orphan_json"] or result["orphan_md"]):
            result["status"] = "issues_found"

        return result

    # ── 图片检查 ──────────────────────────────────────────────────────────

    def check_images(self) -> dict[str, Any]:
        """检查图片完整性。

        Returns:
            检查结果 dict
        """
        img_files = find_files(self.paths.data_images, "*", recursive=True)
        img_extensions = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff"}

        result: dict[str, Any] = {
            "status": "ok",
            "total": len(img_files),
            "valid_images": 0,
            "corrupted": 0,
            "non_image_files": 0,
            "errors": [],
        }

        from PIL import Image

        for img_path in img_files:
            if img_path.suffix.lower() not in img_extensions:
                result["non_image_files"] += 1
                continue
            try:
                with Image.open(img_path) as img:
                    img.verify()
                result["valid_images"] += 1
            except Exception as e:
                result["corrupted"] += 1
                result["errors"].append(f"{img_path.name}: {e}")

        if result["corrupted"] > 0:
            result["status"] = "issues_found"

        return result

    # ── 报告 ──────────────────────────────────────────────────────────────

    def print_report(self, report: dict[str, Any]) -> None:
        """打印可读报告。"""
        print("\n" + "=" * 60)
        print("  OCR 结果校验报告")
        print("=" * 60)
        print(f"  总体: {report['summary']['overall']}")
        print()

        for check_name, check_result in report.get("checks", {}).items():
            status = check_result.get("status", "?")
            icon = "[OK]" if status == "ok" else "[FAIL]"
            print(f"  {icon} {check_name}: {status}")
            # 关键字段
            for k, v in check_result.items():
                if k in ("status", "errors"):
                    continue
                print(f"      {k}: {v}")
            # 错误详情
            errors = check_result.get("errors", [])
            if errors:
                print(f"      错误详情:")
                for err in errors[:20]:
                    print(f"        - {err}")
                if len(errors) > 20:
                    print(f"        ... 以及 {len(errors) - 20} 条")
            print()

        print("=" * 60)

    def save_report(self, report: dict[str, Any], output_path: Path) -> None:
        """保存报告为 JSON 文件。

        Args:
            report: 报告 dict
            output_path: 输出路径
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        logger.info("报告已保存: %s", output_path)


# ── 辅助 ────────────────────────────────────────────────────────────────────────


def _now() -> str:
    """当前时间字符串。"""
    from datetime import datetime
    return datetime.now().isoformat()


# ── CLI ─────────────────────────────────────────────────────────────────────────


def build_argument_parser() -> argparse.ArgumentParser:
    """构建参数解析器。"""
    parser = argparse.ArgumentParser(
        description="OCR 结果校验工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--check-images", action="store_true",
                        help="同时检查图片完整性（耗时较长）")
    parser.add_argument("--report", "-r", type=Path, default=None,
                        help="导出 JSON 报告路径")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="详细输出")
    return parser


def main() -> None:
    """主入口。"""
    fix_console_encoding()
    args = build_argument_parser().parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    cfg = Config()
    checker = ResultChecker(cfg)
    report = checker.check_all(check_images=args.check_images)

    checker.print_report(report)

    if args.report:
        checker.save_report(report, args.report)


if __name__ == "__main__":
    main()
