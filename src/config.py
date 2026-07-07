"""
config.py
=========

集中式配置管理。

- 使用 python-dotenv 读取 .env
- 所有路径使用 pathlib.Path
- 支持 YAML 配置文件覆盖
- 单例模式确保全局一致性
"""

from __future__ import annotations

import os
import logging
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Optional

import yaml
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# ── 加载 .env ──────────────────────────────────────────────────────────────────
# 默认在项目根目录查找 .env；若无则跳过
_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"
if _ENV_PATH.exists():
    load_dotenv(_ENV_PATH)
    logger.info("已加载 .env: %s", _ENV_PATH)


# ── 项目根目录 ─────────────────────────────────────────────────────────────────
def _get_project_root() -> Path:
    """向上查找 src/config.py 的上级目录作为项目根。"""
    return Path(__file__).resolve().parent.parent


@dataclass
class OCRConfig:
    """PaddleOCR / PP-StructureV3 配置。"""

    lang: str = "ch"
    use_gpu: bool = True
    gpu_id: int = 0
    # PP-StructureV3 参数
    layout_model_dir: Optional[str] = None
    table_model_dir: Optional[str] = None
    show_log: bool = False
    # 并行度
    num_workers: int = 4
    # 超时（秒）
    timeout: int = 300

    def __post_init__(self) -> None:
        self.lang = os.getenv("OCR_LANG", self.lang)
        self.use_gpu = _env_bool("OCR_USE_GPU", self.use_gpu)
        self.num_workers = int(os.getenv("OCR_NUM_WORKERS", str(self.num_workers)))


@dataclass
class PathConfig:
    """项目中所有路径配置。

    所有路径均相对于 PROJECT_ROOT，也可通过环境变量覆盖。
    """

    # ── 项目根 ──
    project_root: Path = field(default_factory=_get_project_root)

    # ── data ──
    data_raw: Path = field(default_factory=lambda: Path("data/raw"))
    data_pdf: Path = field(default_factory=lambda: Path("data/pdf"))
    data_ocr: Path = field(default_factory=lambda: Path("data/ocr"))
    data_markdown: Path = field(default_factory=lambda: Path("data/markdown"))
    data_json: Path = field(default_factory=lambda: Path("data/json"))
    data_images: Path = field(default_factory=lambda: Path("data/images"))
    data_cache: Path = field(default_factory=lambda: Path("data/cache"))

    # ── output ──
    output_markdown: Path = field(default_factory=lambda: Path("output/markdown"))
    output_json: Path = field(default_factory=lambda: Path("output/json"))
    output_images: Path = field(default_factory=lambda: Path("output/images"))
    output_website: Path = field(default_factory=lambda: Path("output/website"))
    output_search_index: Path = field(default_factory=lambda: Path("output/search_index"))

    # ── logs ──
    logs_dir: Path = field(default_factory=lambda: Path("logs"))

    # ── config ──
    config_dir: Path = field(default_factory=lambda: Path("config"))

    def __post_init__(self) -> None:
        """将所有相对路径转为绝对路径。"""
        root = _get_project_root()
        for name, value in vars(self).items():
            if isinstance(value, Path) and not value.is_absolute():
                object.__setattr__(self, name, (root / value).resolve())

    def mkdirs(self) -> None:
        """创建所有数据目录。"""
        dirs: list[Path] = [
            self.data_raw, self.data_pdf, self.data_markdown,
            self.data_json, self.data_images, self.data_cache,
            self.output_markdown, self.output_json, self.output_images,
            self.output_website, self.output_search_index,
            self.logs_dir, self.config_dir,
        ]
        for d in dirs:
            d.mkdir(parents=True, exist_ok=True)
        logger.info("所有目录已就绪 (共 %d 个)", len(dirs))


@dataclass
class DownloadConfig:
    """md_postprocess 下载配置。"""

    max_workers: int = 8
    chunk_size: int = 8192
    retry_times: int = 3
    retry_delay: float = 1.0       # 秒
    timeout: float = 30.0
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )

    def __post_init__(self) -> None:
        self.max_workers = int(os.getenv("DOWNLOAD_MAX_WORKERS", str(self.max_workers)))
        self.retry_times = int(os.getenv("DOWNLOAD_RETRY_TIMES", str(self.retry_times)))


@dataclass
class PipelineConfig:
    """OCR Pipeline 总体配置。"""

    # 输入 PDF 通配符
    pdf_glob: str = "*.pdf"
    # 中间格式
    intermediate_format: str = "json"   # json | markdown
    # 是否跳过已处理文件
    skip_existing: bool = True
    # 批处理大小
    batch_size: int = 10
    # 失败重试次数
    max_retries: int = 2
    # dpi for pdf2image
    pdf_dpi: int = 300

    def __post_init__(self) -> None:
        self.pdf_dpi = int(os.getenv("PDF_DPI", str(self.pdf_dpi)))
        self.batch_size = int(os.getenv("BATCH_SIZE", str(self.batch_size)))


class Config:
    """全局配置单例。

    用法::

        from src.config import Config
        cfg = Config()
        print(cfg.paths.output_markdown)
    """

    _instance: Optional["Config"] = None

    def __new__(cls, *, config_yaml: Optional[Path] = None) -> "Config":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, *, config_yaml: Optional[Path] = None) -> None:
        if self._initialized:
            return
        self._initialized = True

        self.paths = PathConfig()
        self.ocr = OCRConfig()
        self.download = DownloadConfig()
        self.pipeline = PipelineConfig()

        # 尝试加载 YAML 配置覆盖
        yaml_path = config_yaml or (self.paths.config_dir / "settings.yaml")
        if yaml_path.exists():
            self._load_yaml(yaml_path)

        # 确保目录存在
        self.paths.mkdirs()

        self._setup_logging()
        logger.info("Config 初始化完成")

    # ── YAML 加载 ──────────────────────────────────────────────────────────
    def _load_yaml(self, yaml_path: Path) -> None:
        """从 YAML 文件加载配置并覆盖默认值。"""
        try:
            with open(yaml_path, "r", encoding="utf-8") as f:
                data: dict[str, Any] = yaml.safe_load(f) or {}

            if "ocr" in data:
                for k, v in data["ocr"].items():
                    if hasattr(self.ocr, k):
                        setattr(self.ocr, k, v)
            if "download" in data:
                for k, v in data["download"].items():
                    if hasattr(self.download, k):
                        setattr(self.download, k, v)
            if "pipeline" in data:
                for k, v in data["pipeline"].items():
                    if hasattr(self.pipeline, k):
                        setattr(self.pipeline, k, v)
            logger.info("YAML 配置已加载: %s", yaml_path)
        except Exception as e:
            logger.warning("YAML 配置加载失败: %s", e)

    # ── 日志 ───────────────────────────────────────────────────────────────
    def _setup_logging(self) -> None:
        """配置全局 logging。"""
        log_format = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
        log_datefmt = "%Y-%m-%d %H:%M:%S"

        handlers: list[logging.Handler] = [
            logging.StreamHandler(),  # 终端
            logging.FileHandler(
                self.paths.logs_dir / "education_ocr.log",
                encoding="utf-8",
            ),
        ]

        logging.basicConfig(
            level=logging.INFO,
            format=log_format,
            datefmt=log_datefmt,
            handlers=handlers,
        )

        # 降低第三方库日志级别
        for lib in ["PIL", "matplotlib", "urllib3", "requests"]:
            logging.getLogger(lib).setLevel(logging.WARNING)

    # ── helpers ────────────────────────────────────────────────────────────
    def reload(self) -> None:
        """重新加载配置（开发调试用）。"""
        self._initialized = False
        Config._instance = None
        Config().__init__()


# ── 工具函数 ────────────────────────────────────────────────────────────────────
def _env_bool(key: str, default: bool) -> bool:
    """从环境变量解析布尔值。"""
    val = os.getenv(key)
    if val is None:
        return default
    return val.lower() in ("1", "true", "yes", "on")
