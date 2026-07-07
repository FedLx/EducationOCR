"""
test_parser.py
==============

parser.py 单元测试。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.parser import (
    PPStructureParser,
    DocumentResult,
    PageResult,
    TextBlock,
    TableBlock,
    ImageBlock,
    BBox,
)


class TestBBox:
    """BBox 测试。"""

    def test_from_list(self) -> None:
        bbox = BBox.from_list([10, 20, 100, 200])
        assert bbox.x1 == 10
        assert bbox.y1 == 20
        assert bbox.x2 == 100
        assert bbox.y2 == 200
        assert bbox.width == 90
        assert bbox.height == 180
        assert bbox.area == 90 * 180

    def test_from_short_list(self) -> None:
        bbox = BBox.from_list([10])
        assert bbox.x1 == 0  # default


class TestPPStructureParser:
    """PPStructureParser 测试。"""

    def test_parse_dict_empty(self) -> None:
        parser = PPStructureParser()
        doc = parser.parse_dict({"pages": []})
        assert isinstance(doc, DocumentResult)
        assert len(doc.pages) == 0

    def test_parse_dict_with_text(self) -> None:
        parser = PPStructureParser()
        raw = {
            "pages": [
                {
                    "width": 800,
                    "height": 600,
                    "regions": [
                        {
                            "type": "text",
                            "text": "第一章 引言",
                            "bbox": [10, 20, 200, 40],
                            "confidence": 0.95,
                            "label": "title",
                        }
                    ],
                }
            ]
        }
        doc = parser.parse_dict(raw)
        assert len(doc.pages) == 1
        assert len(doc.pages[0].text_blocks) == 1
        assert doc.pages[0].text_blocks[0].text == "第一章 引言"
        assert doc.pages[0].text_blocks[0].type == "title"

    def test_parse_dict_with_table(self) -> None:
        parser = PPStructureParser()
        raw = {
            "pages": [
                {
                    "regions": [
                        {
                            "type": "table",
                            "html": "<table><tr><td>A</td></tr></table>",
                            "bbox": [0, 0, 100, 50],
                            "cells": [["A"]],
                            "confidence": 0.9,
                        }
                    ]
                }
            ]
        }
        doc = parser.parse_dict(raw)
        assert len(doc.pages[0].table_blocks) == 1
        assert "<table>" in doc.pages[0].table_blocks[0].html

    def test_low_confidence_filtered(self) -> None:
        parser = PPStructureParser(min_confidence=0.8)
        raw = {
            "pages": [
                {
                    "regions": [
                        {
                            "type": "text",
                            "text": "low conf",
                            "bbox": [0, 0, 10, 10],
                            "confidence": 0.3,
                        }
                    ]
                }
            ]
        }
        doc = parser.parse_dict(raw)
        assert len(doc.pages[0].text_blocks) == 0

    def test_reading_order(self) -> None:
        """验证块按 y, x 坐标排序。"""
        page = PageResult(page_number=1)
        page.text_blocks = [
            TextBlock(text="B", bbox=BBox(10, 100, 50, 120)),
            TextBlock(text="A", bbox=BBox(10, 10, 50, 30)),
        ]
        sorted_blocks = page.all_blocks
        assert sorted_blocks[0].text == "A"  # type: ignore[union-attr]
        assert sorted_blocks[1].text == "B"  # type: ignore[union-attr]

    def test_document_totals(self) -> None:
        doc = DocumentResult(source_pdf=Path("test.pdf"))
        page = PageResult(page_number=1)
        page.text_blocks.append(TextBlock(text="t", bbox=BBox(0, 0, 10, 10)))
        page.table_blocks.append(TableBlock(html="<table></table>", bbox=BBox(0, 10, 10, 20)))
        page.image_blocks.append(ImageBlock(bbox=BBox(0, 20, 10, 30)))
        doc.pages.append(page)

        assert doc.total_text_blocks == 1
        assert doc.total_tables == 1
        assert doc.total_images == 1
