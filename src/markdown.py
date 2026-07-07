"""
markdown.py
===========

Markdown 生成器。

职责：
- 将 DocumentResult / PageResult 转换为 Markdown
- 保留阅读顺序
- 表格渲染为 Markdown 或保留 HTML
- 图片引用处理
- 支持自定义模板
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from src.parser import (
    DocumentResult,
    ImageBlock,
    PageResult,
    TableBlock,
    TextBlock,
)

logger = logging.getLogger(__name__)


class MarkdownGenerator:
    """将 OCR 结构结果渲染为 Markdown。

    用法::

        gen = MarkdownGenerator()
        md_content = gen.generate(doc_result)
        gen.save(md_content, output_path)
    """

    def __init__(
        self,
        *,
        image_base_path: str = "./images/",
        table_mode: str = "html",        # html | markdown
        page_separator: str = "\n\n---\n\n",
        add_page_header: bool = True,
        add_metadata_header: bool = True,
    ) -> None:
        """
        Args:
            image_base_path: 图片引用的相对路径前缀
            table_mode: 表格渲染模式 (html: 保留HTML, markdown: 转MD表格)
            page_separator: 页面分隔符
            add_page_header: 是否添加页码标题
            add_metadata_header: 是否添加元数据头
        """
        self.image_base_path = image_base_path
        self.table_mode = table_mode
        self.page_separator = page_separator
        self.add_page_header = add_page_header
        self.add_metadata_header = add_metadata_header

    # ── 主入口 ────────────────────────────────────────────────────────────

    def generate(self, doc: DocumentResult) -> str:
        """将整个文档渲染为 Markdown 字符串。

        Args:
            doc: 结构化文档结果

        Returns:
            Markdown 字符串
        """
        logger.info("生成 Markdown: %s, %d 页", doc.source_pdf.name, len(doc.pages))

        lines: list[str] = []

        # -- 元数据头 --
        if self.add_metadata_header:
            lines.append(self._render_metadata(doc))
            lines.append("")

        # -- 逐页渲染 --
        for i, page in enumerate(doc.pages):
            if i > 0:
                lines.append(self.page_separator)
            lines.append(self._render_page(page))

        result = "\n".join(lines)
        logger.info(
            "Markdown 生成完成: %d 字符, %d 页",
            len(result), len(doc.pages),
        )
        return result

    def generate_page(self, page: PageResult) -> str:
        """渲染单页为 Markdown。"""
        return self._render_page(page)

    # ── 渲染 ──────────────────────────────────────────────────────────────

    def _render_metadata(self, doc: DocumentResult) -> str:
        """渲染文档元数据头部。"""
        meta = doc.metadata
        lines = [
            "---",
            f"source: {doc.source_pdf.name}",
            f"pages: {len(doc.pages)}",
            f"text_blocks: {doc.total_text_blocks}",
            f"tables: {doc.total_tables}",
            f"images: {doc.total_images}",
        ]
        for k, v in meta.items():
            if v:
                lines.append(f"{k}: {v}")
        lines.append("---")
        return "\n".join(lines)

    def _render_page(self, page: PageResult) -> str:
        """渲染单页。"""
        lines: list[str] = []

        if self.add_page_header:
            lines.append(f"## 第 {page.page_number} 页")
            lines.append("")

        for block in page.all_blocks:
            rendered = self._render_block(block)
            if rendered:
                lines.append(rendered)
                lines.append("")

        return "\n".join(lines)

    def _render_block(self, block: TextBlock | TableBlock | ImageBlock) -> str:
        """渲染单个块。"""
        if isinstance(block, TextBlock):
            return self._render_text(block)
        elif isinstance(block, TableBlock):
            return self._render_table(block)
        elif isinstance(block, ImageBlock):
            return self._render_image(block)
        return ""

    def _render_text(self, block: TextBlock) -> str:
        """渲染文本块，根据类型选择 Markdown 样式。"""
        text = block.text

        mapping = {
            "title": f"### {text}",
            "header": f"**{text}**",
            "footer": f"*{text}*",
            "footnote": f"[^{text}]",
        }

        if block.type in mapping:
            return mapping[block.type]

        # 默认：普通段落
        return text

    def _render_table(self, block: TableBlock) -> str:
        """渲染表格。"""
        if self.table_mode == "markdown" and block.cells:
            return self._cells_to_markdown_table(block.cells)
        # 默认保留 HTML
        if block.html:
            return block.html
        return ""

    def _render_image(self, block: ImageBlock) -> str:
        """渲染图片引用。"""
        if not block.image_path:
            return ""
        img_src = f"{self.image_base_path}{Path(block.image_path).name}"
        alt = block.caption or "图片"
        return f'<img src="{img_src}" alt="{alt}" />'

    # ── 辅助 ──────────────────────────────────────────────────────────────

    @staticmethod
    def _cells_to_markdown_table(cells: list[list[str]]) -> str:
        """将二维单元格列表转为 Markdown 表格。"""
        if not cells:
            return ""

        max_cols = max(len(row) for row in cells)
        # 补齐每列
        padded: list[list[str]] = [
            row + [""] * (max_cols - len(row)) for row in cells
        ]

        lines: list[str] = []

        # 表头
        lines.append("| " + " | ".join(padded[0]) + " |")
        lines.append("| " + " | ".join(["---"] * max_cols) + " |")

        # 内容行
        for row in padded[1:]:
            lines.append("| " + " | ".join(row) + " |")

        return "\n".join(lines)

    # ── 保存 ──────────────────────────────────────────────────────────────

    def save(self, content: str, output_path: Path) -> None:
        """保存 Markdown 到文件。

        Args:
            content: Markdown 字符串
            output_path: 输出路径
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(content, encoding="utf-8")
        logger.info("Markdown 已保存: %s", output_path)


class BatchMarkdownGenerator:
    """批量 Markdown 生成器。

    对 data/json/ 目录中的所有 JSON 文件进行批量转换。

    用法::

        batch_gen = BatchMarkdownGenerator()
        results = batch_gen.run()
    """

    def __init__(
        self,
        json_dir: Path,
        output_dir: Path,
        *,
        glob_pattern: str = "*.json",
        skip_existing: bool = True,
        **generator_kwargs: Any,
    ) -> None:
        """
        Args:
            json_dir: JSON 文件目录
            output_dir: 输出 Markdown 目录
            glob_pattern: JSON 文件匹配模式
            skip_existing: 是否跳过已存在的 Markdown 文件
            **generator_kwargs: 传递给 MarkdownGenerator 的参数
        """
        self.json_dir = Path(json_dir)
        self.output_dir = Path(output_dir)
        self.glob_pattern = glob_pattern
        self.skip_existing = skip_existing
        self.generator = MarkdownGenerator(**generator_kwargs)

    def run(self) -> list[Path]:
        """批量执行转换。

        Returns:
            成功生成的 Markdown 文件路径列表
        """
        from src.parser import PPStructureParser
        from src.utils import find_files

        json_files = find_files(self.json_dir, self.glob_pattern)
        logger.info("找到 %d 个 JSON 文件待转换", len(json_files))

        parser = PPStructureParser()
        output_paths: list[Path] = []

        for jf in json_files:
            md_path = self.output_dir / f"{jf.stem}.md"

            if self.skip_existing and md_path.exists():
                logger.debug("跳过已存在: %s", md_path)
                output_paths.append(md_path)
                continue

            try:
                doc = parser.parse_json(jf)
                md_content = self.generator.generate(doc)
                self.generator.save(md_content, md_path)
                output_paths.append(md_path)
            except Exception as e:
                logger.error("转换失败: %s -> %s", jf, e)

        logger.info("批量转换完成: %d/%d 成功", len(output_paths), len(json_files))
        return output_paths
