"""
utils.py
========

通用工具函数集合。

- 文件 I/O（读写 JSON / Markdown / 文本）
- 文件名校验与安全处理
- 计时器与日志装饰器
- 并发工具
- 文件锁（简单实现）
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")
F = TypeVar("F", bound=Callable[..., Any])

# ── 文件 I/O ────────────────────────────────────────────────────────────────────


def read_text(filepath: Path, encoding: str = "utf-8") -> str:
    """安全读取文本文件。"""
    try:
        return filepath.read_text(encoding=encoding)
    except Exception as e:
        logger.error("读取文件失败: %s, 错误: %s", filepath, e)
        raise


def write_text(filepath: Path, content: str, encoding: str = "utf-8") -> None:
    """安全写入文本文件，自动创建父目录。"""
    filepath.parent.mkdir(parents=True, exist_ok=True)
    try:
        filepath.write_text(content, encoding=encoding)
        logger.debug("写入文件: %s", filepath)
    except Exception as e:
        logger.error("写入文件失败: %s, 错误: %s", filepath, e)
        raise


def read_json(filepath: Path) -> dict[str, Any]:
    """读取 JSON 文件。"""
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error("读取 JSON 失败: %s, 错误: %s", filepath, e)
        raise


def write_json(filepath: Path, data: dict[str, Any], indent: int = 2) -> None:
    """写入 JSON 文件，自动创建父目录。"""
    filepath.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=indent)
        logger.debug("写入 JSON: %s", filepath)
    except Exception as e:
        logger.error("写入 JSON 失败: %s, 错误: %s", filepath, e)
        raise


def read_markdown(filepath: Path) -> str:
    """读取 Markdown 文件。"""
    return read_text(filepath, encoding="utf-8")


def write_markdown(filepath: Path, content: str) -> None:
    """写入 Markdown 文件。"""
    write_text(filepath, content, encoding="utf-8")


# ── 文件名处理 ─────────────────────────────────────────────────────────────────


def safe_filename(name: str) -> str:
    """清理文件名，移除不安全字符。"""
    # 移除路径分隔符和特殊字符
    name = re.sub(r'[<>:"/\\|?*]', "_", name)
    # 压缩连续空白
    name = re.sub(r"\s+", " ", name).strip()
    # 限制长度
    if len(name) > 200:
        name = name[:200]
    return name


def stem_from_path(filepath: Path) -> str:
    """获取文件主名 (不含后缀)。"""
    return filepath.stem


def md5_file(filepath: Path, chunk_size: int = 8192) -> str:
    """计算文件 MD5 哈希。"""
    h = hashlib.md5()
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def md5_str(s: str) -> str:
    """计算字符串 MD5。"""
    return hashlib.md5(s.encode("utf-8")).hexdigest()


# ── 时间与装饰器 ───────────────────────────────────────────────────────────────


def timeit(func: F) -> F:
    """装饰器：记录函数执行时间。"""

    @wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        start = time.perf_counter()
        result = func(*args, **kwargs)
        elapsed = time.perf_counter() - start
        logger.info("%s 耗时 %.2fs", func.__qualname__, elapsed)
        return result

    return wrapper  # type: ignore[return-value]


def retry(
    max_times: int = 3,
    delay: float = 1.0,
    exceptions: tuple[type[Exception], ...] = (Exception,),
) -> Callable[[F], F]:
    """装饰器：失败重试。"""

    def decorator(func: F) -> F:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            last_exc: Optional[Exception] = None
            for attempt in range(1, max_times + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as e:
                    last_exc = e
                    logger.warning(
                        "%s 失败 (第 %d/%d 次): %s",
                        func.__qualname__, attempt, max_times, e,
                    )
                    if attempt < max_times:
                        time.sleep(delay * attempt)
            raise RuntimeError(f"{func.__qualname__} 重试耗尽") from last_exc

        return wrapper  # type: ignore[return-value]

    return decorator


# ── 并发工具 ───────────────────────────────────────────────────────────────────


def parallel_map(
    func: Callable[[T], Any],
    items: Iterable[T],
    max_workers: int = 8,
    *,
    desc: str = "Processing",
    show_progress: bool = False,
) -> list[Any]:
    """并发 map，可选 tqdm 进度条。

    Args:
        func: 处理函数
        items: 可迭代对象
        max_workers: 线程池大小
        desc: 进度条描述
        show_progress: 是否显示进度条

    Returns:
        结果列表（与输入顺序一致）
    """
    items_list = list(items)
    if not items_list:
        return []

    results: list[Any] = [None] * len(items_list)

    if show_progress:
        try:
            from tqdm import tqdm

            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                future_to_idx = {
                    executor.submit(func, item): idx
                    for idx, item in enumerate(items_list)
                }
                for future in tqdm(
                    as_completed(future_to_idx),
                    total=len(future_to_idx),
                    desc=desc,
                ):
                    idx = future_to_idx[future]
                    try:
                        results[idx] = future.result()
                    except Exception as e:
                        logger.error("任务 %d 失败: %s", idx, e)
                        results[idx] = e
            return results
        except ImportError:
            logger.debug("tqdm 未安装，降级为无进度条模式")

    # 无进度条模式
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_idx = {
            executor.submit(func, item): idx for idx, item in enumerate(items_list)
        }
        for future in as_completed(future_to_idx):
            idx = future_to_idx[future]
            try:
                results[idx] = future.result()
            except Exception as e:
                logger.error("任务 %d 失败: %s", idx, e)
                results[idx] = e

    return results


# ── 文件锁 (简单实现) ──────────────────────────────────────────────────────────


class FileLock:
    """简单的文件锁，通过 .lock 文件存在性实现。

    用法::

        lock = FileLock(Path("data/cache/myfile.lock"))
        if lock.acquire():
            try:
                # 临界区
                pass
            finally:
                lock.release()
    """

    def __init__(self, lock_path: Path) -> None:
        self.lock_path = lock_path
        self._locked = False

    def acquire(self) -> bool:
        """尝试获取锁。返回 True 表示获取成功。"""
        try:
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            # 使用 os.open 的排他创建 + 写入 PID
            import os as _os
            fd = _os.open(
                str(self.lock_path),
                _os.O_CREAT | _os.O_EXCL | _os.O_WRONLY,
            )
            with _os.fdopen(fd, "w") as f:
                f.write(str(_os.getpid()))
            self._locked = True
            return True
        except FileExistsError:
            # 锁已被占用，检查是否过期
            if self._is_stale():
                self.release()
                return self.acquire()
            return False

    def release(self) -> None:
        """释放锁。"""
        try:
            self.lock_path.unlink(missing_ok=True)
        except Exception:
            pass
        self._locked = False

    def _is_stale(self, timeout_seconds: int = 3600) -> bool:
        """检查锁是否过期（超过 timeout_seconds）。"""
        try:
            mtime = self.lock_path.stat().st_mtime
            return time.time() - mtime > timeout_seconds
        except FileNotFoundError:
            return True

    def __enter__(self) -> "FileLock":
        self.acquire()
        return self

    def __exit__(self, *args: Any) -> None:
        self.release()


# ── 其他 ────────────────────────────────────────────────────────────────────────


def fix_console_encoding() -> None:
    """修复 Windows 控制台 GBK 编码导致的乱码问题。

    将 stdout/stderr 重配置为 UTF-8。
    在脚本 main() 最开始调用即可。
    """
    import sys
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:
            pass


def ensure_directory(path: Path) -> Path:
    """确保目录存在并返回自身。"""
    path.mkdir(parents=True, exist_ok=True)
    return path


def find_files(
    directory: Path,
    pattern: str = "*",
    recursive: bool = True,
) -> list[Path]:
    """在目录中查找文件。

    Args:
        directory: 目标目录
        pattern: glob 模式（如 *.pdf, *.md）
        recursive: 是否递归

    Returns:
        文件路径列表
    """
    if not directory.exists():
        logger.warning("目录不存在: %s", directory)
        return []
    if recursive:
        return sorted(directory.rglob(pattern))
    return sorted(directory.glob(pattern))


def file_size_mb(filepath: Path) -> float:
    """返回文件大小 (MB)。"""
    return filepath.stat().st_size / (1024 * 1024)
