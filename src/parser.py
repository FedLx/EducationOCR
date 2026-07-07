"""
parser.py
=========

OCR 结果解析器。

职责：
- 将 PaddleOCR PP-StructureV3 输出的 JSON 解析为结构化数据
- 提取文本块、表格、图片区域
- 生成标准化中间表示 (Intermediate Representation)
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)


# ── 数据结构 ────────────────────────────────────────────────────────────────────


@dataclass
class BBox:
    """边界框。"""

    x1: float
    y1: float
    x2: float
    y2: float

    @classmethod
    def from_list(cls, pts: list[float]) -> "BBox":
        """从 [x1, y1, x2, y2] 列表构造。"""
        if len(pts) >= 4:
            return cls(pts[0], pts[1], pts[2], pts[3])
        return cls(0, 0, 0, 0)

    @property
    def width(self) -> float:
        return self.x2 - self.x1

    @property
    def height(self) -> float:
        return self.y2 - self.y1

    @property
    def area(self) -> float:
        return self.width * self.height


@dataclass
class TextBlock:
    """文本块。"""

    text: str
    bbox: BBox
    confidence: float = 1.0
    font_size: Optional[float] = None
    type: str = "text"  # text, title, header, footer, footnote

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "text": self.text,
            "bbox": [self.bbox.x1, self.bbox.y1, self.bbox.x2, self.bbox.y2],
            "confidence": self.confidence,
            "font_size": self.font_size,
        }


@dataclass
class TableBlock:
    """表格块。"""

    html: str           # HTML 表格
    bbox: BBox
    cells: list[list[str]] = field(default_factory=list)
    confidence: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "table",
            "html": self.html,
            "cells": self.cells,
            "bbox": [self.bbox.x1, self.bbox.y1, self.bbox.x2, self.bbox.y2],
            "confidence": self.confidence,
        }


@dataclass
class ImageBlock:
    """图片区域。"""

    image_path: Optional[str] = None
    bbox: BBox = field(default_factory=lambda: BBox(0, 0, 0, 0))
    caption: str = ""
    confidence: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "image",
            "image_path": self.image_path,
            "caption": self.caption,
            "bbox": [self.bbox.x1, self.bbox.y1, self.bbox.x2, self.bbox.y2],
            "confidence": self.confidence,
        }


@dataclass
class PageResult:
    """单页 OCR 结果。"""

    page_number: int
    width: float = 0.0
    height: float = 0.0
    text_blocks: list[TextBlock] = field(default_factory=list)
    table_blocks: list[TableBlock] = field(default_factory=list)
    image_blocks: list[ImageBlock] = field(default_factory=list)
    raw_json: Optional[dict[str, Any]] = None

    @property
    def all_blocks(self) -> list[TextBlock | TableBlock | ImageBlock]:
        """按 y 坐标排序的所有块（从上到下阅读顺序）。"""
        combined: list[TextBlock | TableBlock | ImageBlock] = []
        combined.extend(self.text_blocks)
        combined.extend(self.table_blocks)
        combined.extend(self.image_blocks)
        combined.sort(key=lambda b: (b.bbox.y1, b.bbox.x1))
        return combined


@dataclass
class DocumentResult:
    """完整文档 OCR 结果。"""

    source_pdf: Path
    pages: list[PageResult] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def total_text_blocks(self) -> int:
        return sum(len(p.text_blocks) for p in self.pages)

    @property
    def total_tables(self) -> int:
        return sum(len(p.table_blocks) for p in self.pages)

    @property
    def total_images(self) -> int:
        return sum(len(p.image_blocks) for p in self.pages)


# ── 解析器 ──────────────────────────────────────────────────────────────────────


class PPStructureParser:
    """PP-StructureV3 JSON 解析器。

    将 PaddleOCR PP-StructureV3 输出的 JSON 转换为标准化的
    :class:`DocumentResult`。

    用法::

        parser = PPStructureParser()
        doc = parser.parse_json(json_path)
        for page in doc.pages:
            for block in page.text_blocks:
                print(block.text)
    """

    def __init__(self, *, min_confidence: float = 0.5) -> None:
        """
        Args:
            min_confidence: 最低置信度阈值，低于此值的块将被丢弃。
        """
        self.min_confidence = min_confidence

    # ── 主解析入口 ────────────────────────────────────────────────────────

    def parse_json(self, json_path: Path) -> DocumentResult:
        """解析单个 JSON 文件。

        Args:
            json_path: PP-StructureV3 输出的 JSON 文件路径

        Returns:
            解析后的 DocumentResult
        """
        logger.info("解析 JSON: %s", json_path)

        with open(json_path, "r", encoding="utf-8") as f:
            raw = json.load(f)

        return self.parse_dict(raw, source_pdf=Path(json_path.name).with_suffix(".pdf"))

    def parse_dict(
        self,
        raw: dict[str, Any],
        source_pdf: Optional[Path] = None,
    ) -> DocumentResult:
        """从 dict 解析（方便 pipeline 内部使用）。

        Args:
            raw: PP-StructureV3 输出的原始 dict
            source_pdf: 来源 PDF（用于追溯）

        Returns:
            DocumentResult
        """
        doc = DocumentResult(
            source_pdf=source_pdf or Path("unknown.pdf"),
        )

        # 提取全局 metadata
        doc.metadata = {
            "parser_version": raw.get("version", "unknown"),
            "engine": raw.get("engine", "PP-StructureV3"),
            "timestamp": raw.get("timestamp", ""),
        }

        # 解析 pages
        pages_raw = raw.get("pages", raw.get("result", []))
        if isinstance(pages_raw, dict):
            pages_raw = [pages_raw]

        for i, page_raw in enumerate(pages_raw):
            try:
                page = self._parse_page(page_raw, i + 1)
                doc.pages.append(page)
            except Exception as e:
                logger.warning("解析第 %d 页失败: %s", i + 1, e)

        logger.info(
            "解析完成: %d 页, %d 文本块, %d 表格, %d 图片",
            len(doc.pages),
            doc.total_text_blocks,
            doc.total_tables,
            doc.total_images,
        )
        return doc

    # ── 页面解析 ──────────────────────────────────────────────────────────

    def _parse_page(self, raw_page: dict[str, Any], page_num: int) -> PageResult:
        """解析单页。"""
        page = PageResult(
            page_number=page_num,
            width=raw_page.get("width", 0),
            height=raw_page.get("height", 0),
            raw_json=raw_page,
        )

        regions = raw_page.get("regions", raw_page.get("blocks", []))
        for region in regions:
            block = self._parse_region(region)
            if block is None:
                continue
            if isinstance(block, TextBlock):
                page.text_blocks.append(block)
            elif isinstance(block, TableBlock):
                page.table_blocks.append(block)
            elif isinstance(block, ImageBlock):
                page.image_blocks.append(block)

        return page

    # ── 区域解析 ──────────────────────────────────────────────────────────

    def _parse_region(
        self, region: dict[str, Any]
    ) -> Optional[TextBlock | TableBlock | ImageBlock]:
        """解析单个区域（文本/表格/图片）。"""
        region_type = region.get("type", "").lower()
        bbox_data = region.get("bbox", [])
        bbox = BBox.from_list(bbox_data)

        # -- confidence --
        confidence = region.get("confidence", 1.0)
        if confidence < self.min_confidence:
            logger.debug("跳过低置信度块 (%.2f)", confidence)
            return None

        # -- 图片 --
        if region_type in ("image", "figure", "picture", "img"):
            return ImageBlock(
                image_path=region.get("image_path"),
                bbox=bbox,
                caption=region.get("caption", ""),
                confidence=confidence,
            )

        # -- 表格 --
        if region_type in ("table", "table_cell"):
            cells: list[list[str]] = region.get("cells", [])
            html = region.get("html", "")
            if not html and cells:
                html = self._cells_to_html(cells)
            return TableBlock(
                html=html,
                bbox=bbox,
                cells=cells,
                confidence=confidence,
            )

        # -- 文本（默认）--
        text = region.get("text", region.get("content", ""))
        if text.strip():
            font_size = region.get("font_size")
            block_type = region.get("label", "text")
            return TextBlock(
                text=text.strip(),
                bbox=bbox,
                confidence=confidence,
                font_size=font_size,
                type=block_type,
            )

        return None

    # ── 辅助 ──────────────────────────────────────────────────────────────

    @staticmethod
    def _cells_to_html(cells: list[list[str]]) -> str:
        """将单元格列表转为简单 HTML 表格。"""
        if not cells:
            return ""
        rows_html: list[str] = []
        for row in cells:
            cells_html = "".join(
                f"<td>{cell}</td>" for cell in row
            )
            rows_html.append(f"<tr>{cells_html}</tr>")
        return f'<table border="1">{"".join(rows_html)}</table>'


def parse_json_file(json_path: Path, **kwargs: Any) -> DocumentResult:
    """便捷函数：直接解析 JSON 文件并返回 DocumentResult。"""
    parser = PPStructureParser(**kwargs)
    return parser.parse_json(json_path)
