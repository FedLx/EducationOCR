#!/usr/bin/env python
"""
md_postprocess.py
=================

Markdown 后处理脚本。

功能：
- 扫描整个 Markdown 目录
- 解析 HTML `<img>` 标签
- 下载图片到 images/ 目录
- 修改 src 为本地路径
- 支持断点续传
- 支持重复图片跳过（MD5 去重）
- 支持 URL 缓存
- 支持失败重试（指数退避）
- 支持多线程下载
- 支持 tqdm 进度条
- 完整的日志记录

用法::

    python scripts/md_postprocess.py
    python scripts/md_postprocess.py --dir data/markdown --workers 16
    python scripts/md_postprocess.py --no-skip --timeout 60
    python scripts/md_postprocess.py --dry-run
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import re
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from src.config import Config
from src.utils import find_files, ensure_directory, safe_filename, fix_console_encoding

logger = logging.getLogger(__name__)

# ── 正则：匹配 <img ... src="..." ... /> ────────────────────────────────────────
IMG_TAG_RE = re.compile(
    r'<img\s+[^>]*?src\s*=\s*["\']([^"\']+)["\'][^>]*/?>',
    re.IGNORECASE,
)
SRC_ATTR_RE = re.compile(r'src\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)


class URLCache:
    """基于 SQLite 的 URL 缓存。

    存储 URL -> 本地文件名的映射关系。
    避免重复下载相同 URL。

    Schema:
        url_cache(url TEXT PRIMARY KEY, local_name TEXT, md5 TEXT, downloaded_at TEXT)
    """

    def __init__(self, db_path: Path) -> None:
        """
        Args:
            db_path: SQLite 数据库路径
        """
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        """初始化数据库表。"""
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS url_cache (
                    url TEXT PRIMARY KEY,
                    local_name TEXT NOT NULL,
                    md5 TEXT,
                    downloaded_at TEXT DEFAULT (datetime('now'))
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS processed_files (
                    md_path TEXT PRIMARY KEY,
                    processed_at TEXT DEFAULT (datetime('now')),
                    images_found INTEGER DEFAULT 0,
                    images_downloaded INTEGER DEFAULT 0
                )
            """)
            conn.commit()
        logger.debug("URL 缓存数据库已就绪: %s", self.db_path)

    def lookup(self, url: str) -> Optional[dict[str, str]]:
        """查询 URL 是否已缓存。"""
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM url_cache WHERE url = ?", (url,)
            ).fetchone()
            return dict(row) if row else None

    def store(self, url: str, local_name: str, md5_hash: str = "") -> None:
        """缓存 URL -> local_name 映射。"""
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO url_cache (url, local_name, md5, downloaded_at) "
                "VALUES (?, ?, ?, datetime('now'))",
                (url, local_name, md5_hash),
            )
            conn.commit()

    def is_file_processed(self, md_path: str) -> bool:
        """检查 Markdown 文件是否已处理。"""
        with sqlite3.connect(str(self.db_path)) as conn:
            row = conn.execute(
                "SELECT 1 FROM processed_files WHERE md_path = ?", (md_path,)
            ).fetchone()
            return row is not None

    def mark_processed(
        self, md_path: str, images_found: int = 0, images_downloaded: int = 0
    ) -> None:
        """标记 Markdown 文件已处理。"""
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO processed_files "
                "(md_path, processed_at, images_found, images_downloaded) "
                "VALUES (?, datetime('now'), ?, ?)",
                (md_path, images_found, images_downloaded),
            )
            conn.commit()


class ImageDownloader:
    """图片下载器。

    特性：
    - 多线程下载
    - 失败重试（指数退避）
    - MD5 去重
    - URL 缓存 (SQLite)
    - tqdm 进度条
    """

    def __init__(
        self,
        output_dir: Path,
        cache: URLCache,
        *,
        max_workers: int = 8,
        retry_times: int = 3,
        retry_delay: float = 1.0,
        timeout: float = 30.0,
        user_agent: Optional[str] = None,
        skip_existing: bool = True,
    ) -> None:
        """
        Args:
            output_dir: 图片下载目录（默认，可按书切换）
            cache: URL 缓存实例
            max_workers: 下载线程数
            retry_times: 重试次数
            retry_delay: 基础重试延迟（秒）
            timeout: HTTP 请求超时（秒）
            user_agent: 自定义 User-Agent
            skip_existing: 是否跳过已存在的文件
        """
        self.output_dir = ensure_directory(output_dir)
        self.cache = cache
        self.max_workers = max_workers
        self.retry_times = retry_times
        self.retry_delay = retry_delay
        self.timeout = timeout
        self.user_agent = user_agent or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
        self.skip_existing = skip_existing

        # 统计
        self.stats: dict[str, int] = {
            "downloaded": 0,
            "cached": 0,
            "skipped": 0,
            "failed": 0,
        }

    def set_output_dir(self, output_dir: Path) -> None:
        """切换下载目录（用于按书名分文件夹）。"""
        self.output_dir = ensure_directory(output_dir)

    # ── 下载单张图片 ──────────────────────────────────────────────────────

    def download(self, url: str) -> Optional[Path]:
        """下载单张图片。

        Args:
            url: 图片 URL

        Returns:
            本地文件路径，或 None（失败时）
        """
        # -- 检查缓存 --
        cached = self.cache.lookup(url)
        local_name = cached["local_name"] if cached else None

        if cached and local_name:
            local_path = self.output_dir / local_name
            if local_path.exists():
                logger.debug("缓存命中: %s -> %s", url, local_name)
                self.stats["cached"] += 1
                return local_path

        # -- 生成本地文件名 --
        if not local_name:
            local_name = self._url_to_filename(url)
            local_path = self.output_dir / local_name

            # 跳过已存在文件
            if self.skip_existing and local_path.exists():
                logger.debug("文件已存在: %s", local_name)
                self.stats["skipped"] += 1
                self.cache.store(url, local_name)
                return local_path

        # -- 下载 --
        local_path = self.output_dir / local_name
        for attempt in range(1, self.retry_times + 1):
            try:
                self._do_download(url, local_path)
                md5_hash = self._md5_file(local_path)
                self.cache.store(url, local_name, md5_hash)
                self.stats["downloaded"] += 1
                return local_path
            except Exception as e:
                logger.warning(
                    "下载失败 (第 %d/%d 次): %s, 错误: %s",
                    attempt, self.retry_times, url, e,
                )
                if attempt < self.retry_times:
                    time.sleep(self.retry_delay * (2 ** (attempt - 1)))
                else:
                    self.stats["failed"] += 1
                    logger.error("下载耗尽重试: %s", url)
        return None

    def _do_download(self, url: str, local_path: Path) -> None:
        """执行 HTTP 下载并保存文件。"""
        headers = {"User-Agent": self.user_agent}
        resp = requests.get(
            url, headers=headers, timeout=self.timeout, stream=True,
        )
        resp.raise_for_status()

        # 写入临时文件，完成后 rename（原子化）
        tmp_path = local_path.with_suffix(local_path.suffix + ".tmp")
        with open(tmp_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                f.write(chunk)
        tmp_path.replace(local_path)

    # ── 批量下载 ──────────────────────────────────────────────────────────

    def download_batch(
        self, urls: list[str], *, show_progress: bool = True
    ) -> dict[str, Optional[Path]]:
        """批量下载图片（多线程）。

        Args:
            urls: 图片 URL 列表（去重）
            show_progress: 是否显示进度条

        Returns:
            {url: local_path | None} 映射
        """
        unique_urls = list(dict.fromkeys(urls))  # 去重保序
        results: dict[str, Optional[Path]] = {}

        if not unique_urls:
            return results

        if show_progress:
            try:
                from tqdm import tqdm

                with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                    future_to_url = {
                        executor.submit(self.download, url): url
                        for url in unique_urls
                    }
                    for future in tqdm(
                        as_completed(future_to_url),
                        total=len(future_to_url),
                        desc="下载图片",
                    ):
                        url = future_to_url[future]
                        try:
                            results[url] = future.result()
                        except Exception as e:
                            logger.error("批量下载异常: %s, %s", url, e)
                            results[url] = None
                return results
            except ImportError:
                logger.debug("tqdm 未安装")

        # 无进度条降级
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            future_to_url = {
                executor.submit(self.download, url): url
                for url in unique_urls
            }
            for future in as_completed(future_to_url):
                url = future_to_url[future]
                try:
                    results[url] = future.result()
                except Exception as e:
                    logger.error("批量下载异常: %s, %s", url, e)
                    results[url] = None

        return results

    # ── 辅助 ──────────────────────────────────────────────────────────────

    @staticmethod
    def _url_to_filename(url: str) -> str:
        """从 URL 生成本地文件名。"""
        parsed = urlparse(url)
        # 取路径最后一部分
        name = Path(parsed.path).name or "image"
        # 增加 URL hash 避免重复
        url_hash = hashlib.md5(url.encode()).hexdigest()[:8]
        if "." in name:
            stem, ext = name.rsplit(".", 1)
            return safe_filename(f"{stem}_{url_hash}.{ext}")
        return safe_filename(f"{name}_{url_hash}.png")

    @staticmethod
    def _md5_file(filepath: Path) -> str:
        """计算文件 MD5。"""
        h = hashlib.md5()
        with open(filepath, "rb") as f:
            while True:
                chunk = f.read(8192)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()

    def reset_stats(self) -> None:
        """重置统计。"""
        for k in self.stats:
            self.stats[k] = 0


class MarkdownPostProcessor:
    """Markdown 后处理器。

    流程:
        1. 扫描 Markdown 目录
        2. 每本书提取所有 <img> 标签的 src
        3. 下载图片到 data/images/_downloaded/<书名>/ 目录
        4. 替换 src 为本地相对路径
        5. 保存处理后的 Markdown 到 output/markdown/

    图片目录结构::

        data/images/_downloaded/
        ├── 代数式和整式/
        │   ├── img_box_0_12_721_731_a1b2c3d4.jpg
        │   └── img_box_1_34_567_890_e5f6g7h8.jpg
        └── 另一本书/
            └── ...

    用法::

        processor = MarkdownPostProcessor(cfg)
        processor.process_all()
    """

    def __init__(self, config: Optional[Config] = None) -> None:
        """
        Args:
            config: 全局配置，None 则使用单例
        """
        self.cfg = config or Config()

        # 初始化缓存（所有书共享一个 SQLite 缓存）
        self.cache = URLCache(self.cfg.paths.data_cache / "url_cache.db")

        # 图片下载根目录
        self.images_root = self.cfg.paths.data_images / "_downloaded"

        # 初始化下载器（output_dir 在每本书处理时动态切换）
        self.downloader = ImageDownloader(
            output_dir=self.images_root,  # 默认目录，处理时会切换
            cache=self.cache,
            max_workers=self.cfg.download.max_workers,
            retry_times=self.cfg.download.retry_times,
            retry_delay=self.cfg.download.retry_delay,
            timeout=self.cfg.download.timeout,
            user_agent=self.cfg.download.user_agent,
        )

        # 统计
        self.stats: dict[str, int] = {
            "files_total": 0,
            "files_processed": 0,
            "files_skipped": 0,
            "images_found": 0,
            "images_downloaded": 0,
        }

    # ── 主入口 ────────────────────────────────────────────────────────────

    def process_all(
        self,
        *,
        input_dir: Optional[Path] = None,
        output_dir: Optional[Path] = None,
        skip_processed: bool = True,
    ) -> dict[str, int]:
        """处理整个 Markdown 目录。

        Args:
            input_dir: Markdown 输入目录 (默认 data/markdown/)
            output_dir: 处理后输出目录 (默认 output/markdown/)
            skip_processed: 是否跳过已处理的文件（断点续传）

        Returns:
            处理统计
        """
        input_dir = Path(input_dir or self.cfg.paths.data_markdown)
        output_dir = Path(output_dir or self.cfg.paths.output_markdown)
        output_dir.mkdir(parents=True, exist_ok=True)

        md_files = find_files(input_dir, "*.md", recursive=True)
        self.stats["files_total"] = len(md_files)

        if not md_files:
            logger.warning("未找到 Markdown 文件: %s", input_dir)
            return self.stats

        logger.info("开始处理 %d 个 Markdown 文件", len(md_files))

        for md_file in md_files:
            try:
                self._process_file(md_file, input_dir, output_dir, skip_processed)
            except Exception as e:
                logger.error("处理文件失败: %s, 错误: %s", md_file, e)

        # 输出统计
        logger.info("=" * 50)
        logger.info("Markdown 后处理完成:")
        logger.info("  文件总计: %d", self.stats["files_total"])
        logger.info("  已处理:   %d", self.stats["files_processed"])
        logger.info("  已跳过:   %d", self.stats["files_skipped"])
        logger.info("  找到图片: %d", self.stats["images_found"])
        logger.info("  下载成功: %d", self.downloader.stats["downloaded"])
        logger.info("  缓存命中: %d", self.downloader.stats["cached"])
        logger.info("  已存在:   %d", self.downloader.stats["skipped"])
        logger.info("  下载失败: %d", self.downloader.stats["failed"])
        logger.info("=" * 50)

        return self.stats

    # ── 单文件处理 ────────────────────────────────────────────────────────

    def _process_file(
        self,
        md_file: Path,
        input_dir: Path,
        output_dir: Path,
        skip_processed: bool,
    ) -> None:
        """处理单个 Markdown 文件。

        每本书的图片下载到独立子文件夹:
        data/images/_downloaded/<book_stem>/xxx.jpg

        Args:
            md_file: Markdown 文件路径
            input_dir: 输入根目录
            output_dir: 输出根目录
            skip_processed: 是否跳过已处理
        """
        # 书名 = MD 文件名（不含 .md 后缀）
        book_name = md_file.stem

        # 计算相对路径保持目录结构
        try:
            rel_path = md_file.relative_to(input_dir)
        except ValueError:
            rel_path = md_file.relative_to(md_file.parent.parent)

        out_path = output_dir / rel_path

        # 断点续传检查（key 包含书名，不同书不互相影响）
        cache_key = str(md_file.resolve())
        if skip_processed and self.cache.is_file_processed(cache_key):
            logger.debug("跳过已处理: %s", md_file.name)
            self.stats["files_skipped"] += 1
            return

        # 读取内容
        content = md_file.read_text(encoding="utf-8")

        # 提取图片 URL
        img_urls = self._extract_image_urls(content)
        self.stats["images_found"] += len(img_urls)

        if not img_urls:
            # 无图片，直接复制
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(content, encoding="utf-8")
            self.cache.mark_processed(cache_key, 0, 0)
            self.stats["files_processed"] += 1
            return

        # ── 切换到此书专属的图片目录 ──
        book_image_dir = self.images_root / book_name
        self.downloader.set_output_dir(book_image_dir)
        logger.info("图片输出目录: %s", book_image_dir)

        # 下载图片
        download_results = self.downloader.download_batch(img_urls)

        # 替换 src 为本地路径（相对于 output/markdown/ 到 data/images/_downloaded/<书>/）
        new_content = self._replace_image_urls(
            content, download_results, out_path, book_image_dir,
        )

        # 保存
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(new_content, encoding="utf-8")

        # 标记已处理
        downloaded_count = sum(1 for v in download_results.values() if v is not None)
        self.cache.mark_processed(cache_key, len(img_urls), downloaded_count)
        self.stats["files_processed"] += 1
        logger.info("完成: %s -> %s (图片 %d/%d)",
                     md_file.name, out_path, downloaded_count, len(img_urls))

    # ── 图片提取与替换 ────────────────────────────────────────────────────

    def _extract_image_urls(self, content: str) -> list[str]:
        """从 Markdown 内容提取所有 <img> src URL。

        Args:
            content: Markdown 文本

        Returns:
            URL 列表
        """
        urls: list[str] = []
        soup = BeautifulSoup(content, "html.parser")
        for img in soup.find_all("img"):
            src = img.get("src", "")
            if src and src.startswith(("http://", "https://")):
                urls.append(src)
        return urls

    def _replace_image_urls(
        self,
        content: str,
        download_map: dict[str, Optional[Path]],
        out_md_path: Path,
        book_image_dir: Path,
    ) -> str:
        """替换 <img> src 为本地路径。

        使用 os.path.relpath() 计算从输出 MD 到图片目录的正确相对路径。
        例如: data/markdown/<书>.md → ../images/_downloaded/<书>/xxx.jpg

        Args:
            content: 原始 Markdown
            download_map: {url: local_path | None}
            out_md_path: 输出的 Markdown 路径（用于计算相对路径）
            book_image_dir: 该书的图片目录

        Returns:
            替换后的 Markdown
        """
        out_dir = out_md_path.parent.resolve()

        def _replace_match(match: re.Match[str]) -> str:
            url = match.group(1)
            local_path = download_map.get(url)
            if local_path is not None:
                # os.path.relpath 能正确计算任意两个路径之间的相对路径
                # （不同于 pathlib.relative_to，后者要求 target 是 self 的前缀）
                rel = os.path.relpath(str(local_path.resolve()), str(out_dir))
                rel_path = Path(rel)
                new_src = rel_path.as_posix()
                return match.group(0).replace(url, new_src)
            return match.group(0)

        # 使用 regex 替换（保留非 HTTP URL 不动）
        return re.sub(
            r'src\s*=\s*["\'](https?://[^"\']+)["\']',
            _replace_match,
            content,
            flags=re.IGNORECASE,
        )

    # ── 辅助 ──────────────────────────────────────────────────────────────

    def get_stats(self) -> dict[str, int]:
        """获取完整统计。"""
        return {
            **self.stats,
            **self.downloader.stats,
        }

    def reset_stats(self) -> None:
        """重置所有统计。"""
        for k in self.stats:
            self.stats[k] = 0
        self.downloader.reset_stats()


# ── CLI ─────────────────────────────────────────────────────────────────────────


def build_argument_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。"""
    parser = argparse.ArgumentParser(
        description="Markdown 后处理 - 下载 <img> 标签中的图片",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
    python scripts/md_postprocess.py
    python scripts/md_postprocess.py --dir data/markdown --workers 16
    python scripts/md_postprocess.py --no-skip --timeout 60
    python scripts/md_postprocess.py --dry-run
        """,
    )
    parser.add_argument("--dir", type=Path, default=None, help="Markdown 输入目录")
    parser.add_argument("--output", "-o", type=Path, default=None, help="输出目录")
    parser.add_argument("--workers", "-w", type=int, default=8, help="下载线程数")
    parser.add_argument("--timeout", type=float, default=30.0, help="HTTP 超时（秒）")
    parser.add_argument("--retry", type=int, default=3, help="重试次数")
    parser.add_argument("--no-skip", action="store_true", help="不跳过已处理文件")
    parser.add_argument("--dry-run", action="store_true", help="仅扫描不下载")
    parser.add_argument("--verbose", "-v", action="store_true", help="详细日志")
    return parser


def main() -> None:
    """主入口。"""
    fix_console_encoding()
    args = build_argument_parser().parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    cfg = Config()

    # 命令行覆盖
    cfg.download.max_workers = args.workers
    cfg.download.retry_times = args.retry
    if args.timeout:
        cfg.download.timeout = args.timeout

    processor = MarkdownPostProcessor(cfg)

    if args.dry_run:
        input_dir = Path(args.dir or cfg.paths.data_markdown)
        files = find_files(input_dir, "*.md", recursive=True)
        print(f"找到 {len(files)} 个 Markdown 文件")
        total_imgs = 0
        for f in files:
            content = f.read_text(encoding="utf-8")
            imgs = processor._extract_image_urls(content)
            if imgs:
                print(f"  {f.name}: {len(imgs)} 张图片")
                total_imgs += len(imgs)
        print(f"\n总计: {total_imgs} 张图片待下载")
        return

    processor.process_all(
        input_dir=args.dir,
        output_dir=args.output,
        skip_processed=not args.no_skip,
    )


if __name__ == "__main__":
    main()
