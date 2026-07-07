# EducationOCR - 开发指南

## 环境搭建

```bash
python3.12 -m venv .venv
source .venv/bin/activate       # Linux/Mac
# .venv\Scripts\activate        # Windows

pip install -r requirements.txt
```

## 标准工作流

```
1. PDF → PaddleOCR API → data/ocr/<name>.md + data/json/<name>.json
2. md_postprocess → 下载图片 + 本地化链接 → data/markdown/
3. build_dataset → 导出数据集
4. check_result → 质量校验
```

## 代码规范

- **Python 3.12+**，`from __future__ import annotations` 在文件头
- **所有路径** 用 `pathlib.Path`
- **所有函数** 有完整类型注解
- **所有公开类/函数** 有 docstring (Google 风格)
- **使用 `logging`**，**禁止 `print()`**
- **配置集中** 在 `config.py`

### 导入顺序
1. 标准库 (`from __future__ import annotations` 在最前)
2. 第三方库
3. 项目内 (`from src.xxx import ...`)

## 运行测试

```bash
pytest tests/ -v
pytest tests/ -v --cov=src --cov-report=html
```

## 配置优先级

1. 环境变量 (最高)
2. `config/settings.yaml`
3. Python 代码默认值

## 常用命令

```bash
# PaddleOCR API (推荐)
python scripts/run_api_ocr.py -i data/pdf -t $PADDLEOCR_TOKEN

# Markdown 后处理
python scripts/md_postprocess.py --dir data/ocr --output data/markdown

# 数据集
python scripts/build_dataset.py --format jsonl --split 0.8,0.1,0.1

# 质量检查
python scripts/check_result.py
```
