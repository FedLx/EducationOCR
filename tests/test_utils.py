"""
test_utils.py
=============

utils.py 单元测试。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

# 将项目根加入 path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.utils import (
    safe_filename,
    stem_from_path,
    md5_str,
    FileLock,
    ensure_directory,
    find_files,
    read_text,
    write_text,
)


class TestSafeFilename:
    """safe_filename 测试。"""

    def test_normal_name(self) -> None:
        assert safe_filename("hello.txt") == "hello.txt"

    def test_special_chars(self) -> None:
        result = safe_filename('file<1>.txt')
        assert "<" not in result
        assert ">" not in result

    def test_long_name(self) -> None:
        result = safe_filename("a" * 300)
        assert len(result) <= 200


class TestStemFromPath:
    """stem_from_path 测试。"""

    def test_normal(self) -> None:
        assert stem_from_path(Path("foo/bar.pdf")) == "bar"

    def test_multiple_dots(self) -> None:
        assert stem_from_path(Path("foo.tar.gz")) == "foo.tar"


class TestMD5:
    """MD5 测试。"""

    def test_md5_str(self) -> None:
        h1 = md5_str("hello")
        h2 = md5_str("hello")
        h3 = md5_str("world")
        assert len(h1) == 32
        assert h1 == h2
        assert h1 != h3


class TestFileIO:
    """文件 I/O 测试。"""

    def test_read_write_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "test.txt"
            write_text(p, "你好, world")
            assert read_text(p) == "你好, world"

    def test_parent_created(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "sub" / "deep" / "test.txt"
            write_text(p, "nested")
            assert p.exists()


class TestFileLock:
    """FileLock 测试。"""

    def test_acquire_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            lock_path = Path(tmpdir) / "test.lock"
            lock = FileLock(lock_path)
            assert lock.acquire()
            lock.release()
            assert not lock_path.exists()

    def test_double_acquire(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            lock_path = Path(tmpdir) / "test.lock"
            lock1 = FileLock(lock_path)
            lock2 = FileLock(lock_path)
            assert lock1.acquire()
            assert not lock2.acquire()
            lock1.release()
            assert lock2.acquire()
            lock2.release()


class TestFindFiles:
    """find_files 测试。"""

    def test_find(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            (Path(tmpdir) / "a.txt").touch()
            (Path(tmpdir) / "b.txt").touch()
            (Path(tmpdir) / "sub").mkdir()
            (Path(tmpdir) / "sub" / "c.txt").touch()

            results = find_files(Path(tmpdir), "*.txt")
            assert len(results) == 3

            results2 = find_files(Path(tmpdir), "*.txt", recursive=False)
            assert len(results2) == 2

    def test_missing_dir(self) -> None:
        results = find_files(Path("/nonexistent_xyz"), "*.txt")
        assert results == []
