# EducationOCR

<div align="center">

**中小学教材/试卷/教辅 PDF → Markdown / JSON / 图片 OCR 工程**

[![Python](https://img.shields.io/badge/Python-3.12%2B-blue)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE)

</div>

---

## 📖 项目简介

EducationOCR 是一套工程化的 OCR 流水线，用于将海量（几万份）中小学教材、试卷、教辅 PDF 自动转换为结构化数据。

### 核心能力

- **PaddleOCR API 调用**：PDF 一步到位 → Markdown + JSON
- **Markdown 后处理**：自动下载远程图片，MD5 去重，URL 缓存，断点续传，按书名分文件夹
- **数据集构建**：导出 JSONL/CSV，支持 train/val/test 分割
- **质量检查**：完整性校验，PDF/JSON/MD 对应关系检查

### 后续扩展

- ✅ 结构化数据集导出
- ⬜ MkDocs / VitePress 静态网站生成
- ⬜ 向量搜索索引 (ChromaDB / FAISS)
- ⬜ RAG 知识库问答
- ⬜ 多模态 AI 支持

---

## 🏗️ 项目结构

```
EducationOCR/
├── README.md                    # 本文件
├── requirements.txt             # Python 依赖
├── .gitignore                   # Git 忽略规则
│
├── config/                      # 配置文件
│   └── settings.yaml            # YAML 配置 (可被环境变量覆盖)
│
├── src/                         # 核心源码
│   ├── __init__.py              # 包初始化
│   ├── api_ref.py               # PaddleOCR API 参考实现
│   ├── config.py                # 集中配置管理 (单例)
│   ├── parser.py                # OCR JSON 解析器
│   ├── markdown.py              # Markdown 生成器
│   └── utils.py                 # 通用工具函数
│
├── scripts/                     # 可执行脚本
│   ├── run_api_ocr.py           # PaddleOCR API 调用
│   ├── md_postprocess.py        # Markdown 后处理 (图片下载)
│   ├── build_dataset.py         # 构建数据集
│   └── check_result.py          # 结果校验
│
├── tests/                       # 单元测试
│   ├── __init__.py
│   ├── test_utils.py
│   ├── test_parser.py
│   └── test_markdown.py
│
├── data/                        # 数据目录
│   ├── pdf/                     # 原始 PDF
│   ├── ocr/                     # PaddleOCR 原始输出 (MD + JSON)
│   ├── images/                  # 转换后的图片
│   │   └── _downloaded/         # 后处理下载的图片 (按书名分文件夹)
│   ├── json/                    # OCR JSON 结果
│   ├── markdown/                # 后处理后的 Markdown (图片链接已本地化)
│   ├── raw/                     # 原始数据
│   └── cache/                   # 缓存 (SQLite 等)
│
├── output/                      # 最终输出
│   ├── markdown/                # 最终 Markdown
│   ├── json/                    # 结构化 JSON
│   ├── images/                  # 图片
│   ├── website/                 # 静态网站
│   └── search_index/            # 搜索索引 / 数据集
│
├── logs/                        # 运行日志
│
└── docs/                        # 文档
    ├── architecture.md          # 架构设计
    └── development.md           # 开发指南
```

---

## 🚀 快速开始

### 1. 环境要求

- **Python**: 3.12+
- **系统**: Windows / Linux / macOS
- **GPU** (可选): CUDA 11.8+ (用于 PaddleOCR 加速)

### 2. 安装

```bash
# 克隆项目
git clone <repo-url> EducationOCR
cd EducationOCR

# 创建虚拟环境
python -m venv .venv

# 激活虚拟环境
# Windows:
.venv\Scripts\activate
# Linux/Mac:
source .venv/bin/activate

# 激活环境
conda activate D:\EducationOCR\.conda

# 安装依赖
pip install -r requirements.txt

# (可选) 安装 PaddleOCR
# GPU 版本:
pip install paddlepaddle-gpu paddleocr
# CPU 版本:
pip install paddlepaddle paddleocr
```

### 3. 配置

```bash
# 复制环境变量模板
cp .env.example .env

# 编辑 .env 填入本地配置 (可选，有默认值)
# 或直接编辑 config/settings.yaml
```

### 4. 运行

```bash
# 步骤 1: PaddleOCR API → MD + JSON
set PADDLEOCR_TOKEN=your_token
python scripts/run_api_ocr.py -i data/pdf -t your_token -m PaddleOCR-VL-1.6 --no-skip

# 步骤 2: Markdown 后处理 (下载远程图片 → 本地链接)
python scripts/md_postprocess.py --dir data/ocr --output data/markdown

# 步骤 3: 构建数据集
python scripts/build_dataset.py --format jsonl

# 步骤 4: 质量检查
python scripts/check_result.py
```

### 5. 测试

```bash
pytest tests/ -v
```

---

## ⚙️ 配置说明

### 配置优先级

```
环境变量 (.env) > config/settings.yaml > Python 代码默认值
```

### 主要配置项

| 配置项 | 说明 | 默认值 |
|--------|------|--------|
| `ocr.lang` | OCR 识别语言 | `ch` |
| `ocr.use_gpu` | 是否使用 GPU | `true` |
| `pipeline.pdf_dpi` | PDF 转图片 DPI | `300` |
| `pipeline.batch_size` | 批处理大小 | `10` |
| `pipeline.skip_existing` | 跳过已处理文件 | `true` |
| `download.max_workers` | 下载线程数 | `8` |
| `download.retry_times` | 下载重试次数 | `3` |

完整配置见 [config/settings.yaml](config/settings.yaml)。

---

## 📊 数据流程

```
PDF (data/pdf/)
  │
  ▼
PaddleOCR API (run_api_ocr.py)
  │  PDF 上传 → 异步轮询 → 下载结果
  ▼
data/ocr/<name>.md                       ← 原始 MD (图片为远程URL)
data/json/<name>.json
  │
  ▼
md_postprocess (下载图片 + 本地化链接)
  ▼
data/markdown/<name>.md                  ← 图片链接已本地化
data/images/_downloaded/<书名>/*.jpg     ← 每本书独立文件夹
  │
  ▼
build_dataset → output/search_index/     ← JSONL/CSV 数据集
  │
  ▼
MkDocs/VitePress / RAG 知识库            ← 待开发
```

---

## 🧪 开发规范

### 代码风格

- **Python 3.12+** 语法，`from __future__ import annotations` 在文件头
- **所有路径** 使用 `pathlib.Path`
- **所有函数** 必须有完整类型注解
- **所有公开类/函数** 必须有 docstring (Google 风格)
- **使用 `logging`**，**禁止** `print()`
- **TODO** 标记未完成的工作
- **配置集中** 在 `config.py`

### 测试

```bash
# 运行所有测试
pytest tests/ -v

# 带覆盖率报告
pytest tests/ -v --cov=src --cov-report=html

# 单个测试文件
pytest tests/test_utils.py -v
```

### 添加新功能

1. 在 `src/` 下创建新模块
2. 实现功能类/函数
3. 在 `scripts/` 下添加 CLI 脚本
4. 在 `tests/` 下添加测试
5. 更新文档

---

## 🗺️ Roadmap

### v0.1.0 (当前)
- [x] PaddleOCR API 集成 (PDF→MD一步到位)
- [x] Markdown 后处理器 (图片下载/去重/缓存/按书名分文件夹)
- [x] 数据集构建器 (JSONL/CSV，支持分割)
- [x] 结果校验工具
- [x] 配置管理系统
- [x] 单元测试

### v0.2.0 (计划中)
- [ ] 公式 (LaTeX) 识别支持
- [ ] 表格识别增强
- [ ] 批量 PDF 处理优化

### v0.3.0
- [ ] MkDocs 网站自动生成
- [ ] 全文搜索索引 (Whoosh / Elasticsearch)
- [ ] 向量数据库集成 (ChromaDB / FAISS)

### v1.0.0
- [ ] RAG 知识库问答系统
- [ ] Web UI 管理面板
- [ ] API 服务 (FastAPI)
- [ ] Docker 部署
- [ ] 分布式处理支持

---

## 📝 License

MIT

---

## 🤝 贡献

欢迎提交 Issue 和 Pull Request。

开发前请阅读 [开发指南](docs/development.md)。
