# EducationOCR - 架构文档

## 整体架构

```
┌─────────────────────────────────────────────────────────┐
│                      scripts/                            │
│  run_api_ocr.py  md_postprocess.py  build_dataset.py   │
│  check_result.py                                        │
├─────────────────────────────────────────────────────────┤
│                       src/                               │
│  api_ref.py      ── PaddleOCR API 参考实现               │
│  config.py       ── 集中配置                              │
│  utils.py        ── 工具函数                              │
│  parser.py       ── OCR JSON 解析器                       │
│  markdown.py     ── Markdown 生成器                       │
├─────────────────────────────────────────────────────────┤
│                       data/                              │
│  pdf/  ocr/  json/  markdown/  images/  cache/         │
├─────────────────────────────────────────────────────────┤
│                      output/                             │
│  website/  search_index/                                │
└─────────────────────────────────────────────────────────┘
```

## 数据流

```
PDF (data/pdf/)
  │
  ▼
PaddleOCR API (scripts/run_api_ocr.py)
  │  PDF 上传 → 异步轮询 → 下载结果
  ▼
data/ocr/<name>.md            ← 原始 MD (图片为远程URL)
data/json/<name>.json         ← OCR 结构化数据
  │
  ▼
md_postprocess (scripts/md_postprocess.py)
  │  下载远程图片 → 替换 src 为本地路径
  ▼
data/markdown/<name>.md                     ← 图片链接已本地化
data/images/_downloaded/<书名>/*.jpg        ← 每本书独立图片文件夹
  │
  ▼
build_dataset (scripts/build_dataset.py)
  │
  ▼
output/search_index/dataset.jsonl   ← JSONL/CSV 数据集
  │
  ▼
MkDocs/VitePress ──► output/website/       ← 待开发
RAG / AI 知识库                              ← 待开发
```

## 核心 API

`src/api_ref.py` — PaddleOCR 官方 API 参考实现：

```
POST /api/v2/ocr/jobs     → 上传 PDF
GET  /api/v2/ocr/jobs/{id} → 轮询进度 (pending → running → done)
GET  resultUrl.jsonUrl    → 下载 JSONL 结果
     → 解析 → 保存 MD + JSON
```

`scripts/run_api_ocr.py` — 封装为可批量运行的 CLI 工具。

## 核心模块

### src/api_ref.py
PaddleOCR OCR API 参考实现。PDF 提交 → 异步轮询 → 结果下载。

### src/config.py
单例 `Config`，集中管理所有路径和参数。环境变量 > YAML > 默认值。

### src/utils.py
文件 I/O、MD5、文件名清理、并发 map、文件锁、retry/timeit 装饰器。

### src/parser.py
`PPStructureParser`: PaddleOCR JSON → 结构化数据 (`DocumentResult` / `PageResult` / `TextBlock` / `TableBlock` / `ImageBlock`)。

### src/markdown.py
`MarkdownGenerator`: 结构化数据 → Markdown。支持表格 HTML/Markdown 双模式。

## 目录职责

| 目录 | 用途 |
|------|------|
| `data/pdf/` | 原始 PDF 文件 |
| `data/ocr/` | PaddleOCR API 原始输出 (MD) |
| `data/json/` | OCR JSON 结果 |
| `data/markdown/` | 后处理后的 Markdown (图片链接已本地化) |
| `data/images/_downloaded/` | 下载的图片 (按书名分文件夹) |
| `data/cache/` | SQLite URL 缓存 |
| `output/website/` | 静态网站 (待开发) |
| `output/search_index/` | 搜索索引 / 数据集 |
| `logs/` | 运行日志 |
