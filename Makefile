# agent-talent-match · 常用任务入口
# 说明：Windows 默认没有 make；Linux/macOS/Git Bash 可直接用，Windows 用 scripts/demo.ps1 与 .venv\Scripts\python.exe 跑等价命令。

PY ?= .venv/Scripts/python.exe
API ?= http://127.0.0.1:8000

.PHONY: help install api web demo demo-ps1 test lint contracts eval live-metrics compose-check report

help:
	@echo "make install        # 安装依赖（pip -r requirements-dev.txt）"
	@echo "make api            # 起 FastAPI（127.0.0.1:8000）"
	@echo "make web            # 起 Streamlit（8502）"
	@echo "make demo           # 最小链路演示（bash，需 Qdrant + API）"
	@echo "make demo-ps1       # 同上，PowerShell 版"
	@echo "make test           # 全量 pytest（期望 275 passed / 4 skipped）"
	@echo "make lint           # 语法门禁（compileall；仓库未配置独立 linter）"
	@echo "make contracts      # 契约校验（期望 0 ERROR / 0 WARN）"
	@echo "make eval           # 召回评测 --live（需 RUN_EVALUATION=1）"
	@echo "make live-metrics   # 证据/精判指标快照"
	@echo "make compose-check  # 校验 docker-compose.yml 可解析"
	@echo "make report         # 重建功能演示报告 HTML"

install:
	$(PY) -m pip install -r requirements-dev.txt

api:
	$(PY) -m uvicorn app.main:app --host 127.0.0.1 --port 8000

web:
	powershell -ExecutionPolicy Bypass -File ./run_web.ps1 -NoBrowser

demo:
	API=$(API) bash scripts/demo.sh

demo-ps1:
	powershell -ExecutionPolicy Bypass -File ./scripts/demo.ps1

test:
	$(PY) -m pytest -q

lint:
	$(PY) -m compileall -q app scripts tests

contracts:
	$(PY) scripts/validate_contracts.py

eval:
	RUN_EVALUATION=1 $(PY) scripts/run_evaluation.py --live --k 10 --out eval/reports

live-metrics:
	$(PY) scripts/live_metrics.py --out eval/reports

compose-check:
	$(PY) -c "import yaml,pathlib;d=yaml.safe_load(pathlib.Path('docker-compose.yml').read_text(encoding='utf-8'));print('services:',','.join(d['services']))"

report:
	$(PY) docs/demo/build_report.py
