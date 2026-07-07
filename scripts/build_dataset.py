#!/usr/bin/env python
"""
build_dataset.py
================

构建数据集脚本。

功能：
- 将所有已处理的 Markdown / JSON 构建为结构化数据集
- 生成搜索索引
- 统计数据集信息
- 导出为 JSONL / CSV 格式
- 方便后续 AI / RAG 使用

用法::

    python scripts/build_dataset.py
    python scripts/build_dataset.py --format jsonl
    python scripts/build_dataset.py --format csv
    python scripts/build_dataset.py --output output/dataset/
    python scripts/build_dataset.py --split train,val,test
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from pathlib import Path
from typing import Any, Optional

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from src.config import Config
from src.utils import find_files, ensure_directory, fix_console_encoding

logger = logging.getLogger(__name__)


# ── 数据集条目 ──────────────────────────────────────────────────────────────────


def build_entry(md_path: Path, json_path: Optional[Path] = None) -> dict[str, Any]:
    """从 Markdown 文件和可选的 JSON 构建单条记录。

    Args:
        md_path: Markdown 文件路径
        json_path: 对应的 JSON 文件（可选）

    Returns:
        数据集条目 dict
    """
    entry: dict[str, Any] = {
        "id": md_path.stem,
        "source_file": md_path.name,
    }

    # Markdown 内容
    try:
        entry["content"] = md_path.read_text(encoding="utf-8")
        entry["content_length"] = len(entry["content"])
    except Exception as e:
        logger.warning("读取 Markdown 失败: %s, %s", md_path, e)
        entry["content"] = ""
        entry["content_length"] = 0

    # JSON 结构（如有）
    if json_path and json_path.exists():
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                structure = json.load(f)
            # 存储精简信息
            pages = structure.get("pages", [])
            entry["pages"] = len(pages)
            entry["tables"] = sum(
                len(p.get("table_blocks", [])) for p in pages
            )
            entry["images"] = sum(
                len(p.get("image_blocks", [])) for p in pages
            )
            entry["text_blocks"] = sum(
                len(p.get("text_blocks", [])) for p in pages
            )
        except Exception as e:
            logger.warning("读取 JSON 失败: %s, %s", json_path, e)

    return entry


# ── 数据集构建器 ───────────────────────────────────────────────────────────────


class DatasetBuilder:
    """数据集构建器。

    从 data/markdown/ 和 data/json/ 读取处理结果，
    构建可用于 RAG / AI 的结构化数据集。

    用法::

        builder = DatasetBuilder(cfg)
        builder.build()
    """

    def __init__(self, config: Optional[Config] = None) -> None:
        """
        Args:
            config: 全局配置
        """
        self.cfg = config or Config()
        self.entries: list[dict[str, Any]] = []

    # ── 构建 ──────────────────────────────────────────────────────────────

    def build(
        self,
        *,
        md_dir: Optional[Path] = None,
        json_dir: Optional[Path] = None,
    ) -> list[dict[str, Any]]:
        """构建数据集。

        Args:
            md_dir: Markdown 目录 (默认 data/ocr/)
            json_dir: JSON 目录 (默认 data/json/)

        Returns:
            数据集条目列表
        """
        md_dir = Path(md_dir or self.cfg.paths.data_ocr)
        json_dir = Path(json_dir or self.cfg.paths.data_json)

        md_files = find_files(md_dir, "*.md", recursive=True)
        logger.info("找到 %d 个 Markdown 文件", len(md_files))

        self.entries = []
        for md_file in md_files:
            json_file = json_dir / f"{md_file.stem}.json"
            entry = build_entry(md_file, json_file if json_file.exists() else None)
            self.entries.append(entry)

        logger.info("构建完成: %d 条记录", len(self.entries))
        return self.entries

    # ── 导出 ──────────────────────────────────────────────────────────────

    def export_jsonl(self, output_path: Path) -> Path:
        """导出为 JSONL 格式。

        Args:
            output_path: 输出文件路径

        Returns:
            输出路径
        """
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        with open(output_path, "w", encoding="utf-8") as f:
            for entry in self.entries:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

        logger.info("JSONL 已导出: %s (%d 行)", output_path, len(self.entries))
        return output_path

    def export_csv(self, output_path: Path) -> Path:
        """导出为 CSV 格式。

        Args:
            output_path: 输出文件路径

        Returns:
            输出路径
        """
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        if not self.entries:
            logger.warning("无数据可导出")
            return output_path

        # 收集所有字段
        fieldnames: list[str] = []
        for entry in self.entries:
            for key in entry:
                if key not in fieldnames and key != "content":
                    fieldnames.append(key)
        fieldnames.append("content")

        with open(output_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(self.entries)

        logger.info("CSV 已导出: %s (%d 行)", output_path, len(self.entries))
        return output_path

    def export_split(
        self,
        output_dir: Path,
        split_ratios: tuple[float, float, float] = (0.8, 0.1, 0.1),
        *,
        fmt: str = "jsonl",
    ) -> dict[str, Path]:
        """按比例分割并导出训练/验证/测试集。

        Args:
            output_dir: 输出目录
            split_ratios: (train, val, test) 比例
            fmt: 导出格式 (jsonl | csv)

        Returns:
            {"train": path, "val": path, "test": path}
        """
        output_dir = ensure_directory(output_dir)
        n = len(self.entries)
        train_n = int(n * split_ratios[0])
        val_n = int(n * split_ratios[1])

        train = self.entries[:train_n]
        val = self.entries[train_n : train_n + val_n]
        test = self.entries[train_n + val_n :]

        splits: dict[str, tuple[list[dict[str, Any]], Path]] = {
            "train": (train, output_dir / f"train.{fmt}"),
            "val": (val, output_dir / f"val.{fmt}"),
            "test": (test, output_dir / f"test.{fmt}"),
        }

        result: dict[str, Path] = {}
        for name, (data, path) in splits.items():
            builder = DatasetBuilder(self.cfg)
            builder.entries = data
            if fmt == "csv":
                builder.export_csv(path)
            else:
                builder.export_jsonl(path)
            result[name] = path

        logger.info(
            "数据集已分割: train=%d, val=%d, test=%d",
            len(train), len(val), len(test),
        )
        return result

    # ── 统计 ──────────────────────────────────────────────────────────────

    def stats(self) -> dict[str, Any]:
        """计算数据集统计信息。

        Returns:
            统计 dict
        """
        if not self.entries:
            return {"total": 0}

        total_chars = sum(e.get("content_length", 0) for e in self.entries)
        total_pages = sum(e.get("pages", 0) for e in self.entries)
        total_tables = sum(e.get("tables", 0) for e in self.entries)
        total_images = sum(e.get("images", 0) for e in self.entries)

        return {
            "total_entries": len(self.entries),
            "total_chars": total_chars,
            "avg_chars_per_entry": total_chars / len(self.entries) if self.entries else 0,
            "total_pages": total_pages,
            "total_tables": total_tables,
            "total_images": total_images,
        }

    def print_stats(self) -> None:
        """打印统计信息。"""
        s = self.stats()
        print("\n" + "=" * 50)
        print("  数据集统计")
        print("=" * 50)
        for k, v in s.items():
            if isinstance(v, float):
                print(f"  {k}: {v:.1f}")
            else:
                print(f"  {k}: {v}")
        print("=" * 50)


# ── CLI ─────────────────────────────────────────────────────────────────────────


def build_argument_parser() -> argparse.ArgumentParser:
    """构建参数解析器。"""
    parser = argparse.ArgumentParser(
        description="构建结构化数据集",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--format", "-f", choices=("jsonl", "csv"), default="jsonl",
                        help="导出格式")
    parser.add_argument("--output", "-o", type=Path, default=None,
                        help="输出目录")
    parser.add_argument("--md-dir", type=Path, default=None,
                        help="Markdown 目录")
    parser.add_argument("--json-dir", type=Path, default=None,
                        help="JSON 目录")
    parser.add_argument("--split", default=None,
                        help="训练/验证/测试分割比，如 0.8,0.1,0.1")
    parser.add_argument("--stats-only", action="store_true",
                        help="仅输出统计信息")
    return parser


def main() -> None:
    """主入口。"""
    fix_console_encoding()
    args = build_argument_parser().parse_args()
    cfg = Config()

    builder = DatasetBuilder(cfg)
    builder.build(md_dir=args.md_dir, json_dir=args.json_dir)

    # 统计
    builder.print_stats()

    if args.stats_only:
        return

    # 导出
    output_dir = Path(args.output or cfg.paths.output_search_index)
    output_dir = ensure_directory(output_dir)

    if args.split:
        parts = [float(x.strip()) for x in args.split.split(",")]
        if len(parts) != 3 or abs(sum(parts) - 1.0) > 0.01:
            logger.error("--split 格式错误，应为 0.8,0.1,0.1 (三数和为1)")
            sys.exit(1)
        builder.export_split(
            output_dir,
            split_ratios=(parts[0], parts[1], parts[2]),
            fmt=args.format,
        )
    else:
        if args.format == "csv":
            builder.export_csv(output_dir / "dataset.csv")
        else:
            builder.export_jsonl(output_dir / "dataset.jsonl")

    print("\n完成！")


if __name__ == "__main__":
    main()
