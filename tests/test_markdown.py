"""
test_markdown.py
================

markdown.py 单元测试。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.markdown import MarkdownGenerator
from src.parser import (
    DocumentResult,
    PageResult,
    TextBlock,
    TableBlock,
    ImageBlock,
    BBox,
)


class TestMarkdownGenerator:
    """MarkdownGenerator 测试。"""

    def test_generate_empty(self) -> None:
        gen = MarkdownGenerator()
        doc = DocumentResult(source_pdf=Path("empty.pdf"))
        result = gen.generate(doc)
        assert "empty.pdf" in result

    def test_generate_text(self) -> None:
        gen = MarkdownGenerator()
        doc = DocumentResult(source_pdf=Path("doc.pdf"))
        page = PageResult(page_number=1)
        page.text_blocks.append(TextBlock(text="普通文本", bbox=BBox(0, 0, 10, 10)))
        doc.pages.append(page)

        result = gen.generate(doc)
        assert "普通文本" in result
        assert "第 1 页" in result

    def test_generate_title(self) -> None:
        gen = MarkdownGenerator()
        doc = DocumentResult(source_pdf=Path("doc.pdf"))
        page = PageResult(page_number=1)
        page.text_blocks.append(TextBlock(text="标题", bbox=BBox(0, 0, 10, 10), type="title"))
        doc.pages.append(page)

        result = gen.generate(doc)
        assert "### 标题" in result

    def test_generate_table_html(self) -> None:
        gen = MarkdownGenerator(table_mode="html")
        doc = DocumentResult(source_pdf=Path("doc.pdf"))
        page = PageResult(page_number=1)
        page.table_blocks.append(
            TableBlock(html="<table><tr><td>X</td></tr></table>", bbox=BBox(0, 0, 10, 10))
        )
        doc.pages.append(page)

        result = gen.generate(doc)
        assert "<table>" in result

    def test_generate_table_markdown(self) -> None:
        gen = MarkdownGenerator(table_mode="markdown")
        doc = DocumentResult(source_pdf=Path("doc.pdf"))
        page = PageResult(page_number=1)
        page.table_blocks.append(
            TableBlock(
                html="",
                bbox=BBox(0, 0, 10, 10),
                cells=[["A", "B"], ["1", "2"]],
            )
        )
        doc.pages.append(page)

        result = gen.generate(doc)
        assert "| A | B |" in result
        assert "| --- | --- |" in result

    def test_generate_image(self) -> None:
        gen = MarkdownGenerator(image_base_path="./img/")
        doc = DocumentResult(source_pdf=Path("doc.pdf"))
        page = PageResult(page_number=1)
        page.image_blocks.append(
            ImageBlock(
                image_path="photo.png",
                bbox=BBox(0, 0, 10, 10),
                caption="图1",
            )
        )
        doc.pages.append(page)

        result = gen.generate(doc)
        assert '<img src="./img/photo.png" alt="图1"' in result

    def test_no_page_header(self) -> None:
        gen = MarkdownGenerator(add_page_header=False)
        doc = DocumentResult(source_pdf=Path("doc.pdf"))
        page = PageResult(page_number=1)
        page.text_blocks.append(TextBlock(text="text", bbox=BBox(0, 0, 10, 10)))
        doc.pages.append(page)
        result = gen.generate(doc)
        assert "第 1 页" not in result

    def test_cells_to_markdown(self) -> None:
        cells = [["Name", "Age"], ["Alice", "30"]]
        md_table = MarkdownGenerator._cells_to_markdown_table(cells)
        assert "| Name | Age |" in md_table
        assert "| --- | --- |" in md_table
        assert "| Alice | 30 |" in md_table
