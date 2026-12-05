#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成真实链路验证用的样例数据（幂等，可反复重建）。

产出 samples/live/：
- job-backend-0001.json          结构化岗位（Python 后端 + 向量检索）
- resume-strong.pdf              强匹配：杭州 / 6 年 Python / Qdrant / LangGraph / 本科
- resume-medium.pdf              中等：上海 / 3 年 Python / Milvus / 无 LangGraph
- resume-weak.pdf                弱匹配：北京（会被 hard filter 城市条件过滤）

注意：tests/utils/pdf_factory.py 生成的是 latin-1 文本层，**中文写进 PDF 会变成 ?**，
所以简历正文用英文（真实解析链路 pypdf 抽取文本正常，LLM 结构化不受影响）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.utils.pdf_factory import make_pdf  # noqa: E402

OUT_DIR = ROOT / "samples" / "live"

JOB = {
    "schema_version": "1.0",
    "job_id": "job-live-0001",
    "basic": {
        "title": "高级后端工程师（AI 应用方向）",
        "company": "杭州知衡数据科技有限公司",
        "city": "杭州",
        "seniority": "SENIOR",
        "employment_type": "FULL_TIME",
        "salary_range": {"min": 25, "max": 40, "currency": "CNY", "period": "MONTH"},
    },
    "requirements": [
        {
            "requirement_id": "req-001",
            "text": "3 年以上 Python 后端开发经验，能独立负责服务端模块设计。",
            "category": "EXPERIENCE",
            "type": "MUST_HAVE",
            "min_years": 3,
            "weight": 0.35,
        },
        {
            "requirement_id": "req-002",
            "text": "熟悉向量数据库（Qdrant / Milvus 等），理解多路召回与融合策略。",
            "category": "SKILL",
            "type": "MUST_HAVE",
            "min_years": 1,
            "weight": 0.25,
        },
        {
            "requirement_id": "req-003",
            "text": "有 LLM 应用开发经验，熟悉 LangGraph 等编排框架者优先。",
            "category": "SKILL",
            "type": "NICE_TO_HAVE",
            "weight": 0.15,
        },
        {
            "requirement_id": "req-004",
            "text": "本科及以上学历，计算机相关专业。",
            "category": "EDUCATION",
            "type": "MUST_HAVE",
            "weight": 0.15,
        },
        {
            "requirement_id": "req-005",
            "text": "具备良好的跨团队沟通能力与文档沉淀习惯。",
            "category": "OTHER",
            "type": "NICE_TO_HAVE",
            "weight": 0.10,
        },
    ],
    "responsibilities": [
        "负责简历解析与匹配服务的设计、开发与性能优化",
        "维护多路命名向量的召回链路，保证召回率与延迟指标",
        "对接 LLM 结构化输出与证据链校验，控制报告幻觉率",
        "参与向量检索与 Agent 编排的技术方案评审",
    ],
    "hard_filters": {
        "cities": ["杭州", "上海", "合肥"],
        "min_years": 3,
        "degrees": ["BACHELOR", "MASTER", "DOCTOR"],
        "must_have_skills": ["Python"],
        "pushdown_targets": {
            "cities": "payload.basic.city",
            "min_years": "payload.basic.years_experience",
            "degrees": "payload.education_degrees",
            "must_have_skills": "payload.skill_names",
        },
    },
    "claims": [],
    "meta": {
        "source": "samples/live/job-backend-0001.json",
        "parser_version": "samples-1.0",
        "parsed_at": "2026-12-05T06:00:00+00:00",
        "language": "zh",
    },
}

STRONG = """Zhang Wei
Senior Backend Engineer, Hangzhou, China
Email: zhang.wei@example.com | Phone: 138-0000-0001

SUMMARY
6 years of Python backend development for recruitment and search products.
Owns service module design end to end, from API contract to production rollout.

EXPERIENCE
Hangzhou Zhizhi Data Technology Co., Ltd.  2021 - now
Senior Backend Engineer
- Built a resume parsing and matching service with FastAPI and async workers.
- Maintained a multi-vector recall pipeline on Qdrant (named vectors, RRF fusion).
- Integrated LLM structured outputs and evidence verification, cut hallucination rate.
- Led technical reviews for vector search and Agent orchestration.

Yunqi Software Co., Ltd.  2019 - 2021
Backend Engineer
- Delivered Python microservices, PostgreSQL and Redis, 99.9% availability.

SKILLS
Python, FastAPI, Qdrant, Milvus, LangGraph, Docker, PostgreSQL, Redis

EDUCATION
BACHELOR of Computer Science, Zhejiang University of Technology, 2019

OTHERS
Writes design docs for every service; comfortable with cross-team communication.
"""

MEDIUM = """Li Na
Backend Engineer, Shanghai, China
Email: li.na@example.com | Phone: 138-0000-0002

SUMMARY
3 years of Python backend development on e-commerce order systems.

EXPERIENCE
Shanghai Yunshu Network Co., Ltd.  2022 - now
Backend Engineer
- Built order and inventory services with Python and MySQL.
- Operated a Milvus cluster for product similarity search.
- Wrote API documentation and coordinated with frontend teams.

SKILLS
Python, Flask, Milvus, MySQL, Redis, Linux

EDUCATION
BACHELOR of Software Engineering, Shanghai University, 2022
"""

WEAK = """Wang Qiang
Java Developer, Beijing, China
Email: wang.qiang@example.com | Phone: 138-0000-0003

SUMMARY
7 years of Java development on banking middleware; no production Python service.

EXPERIENCE
Beijing Hexin Technology Co., Ltd.  2018 - now
Java Developer
- Maintained Spring Boot services for payment settlement.
- Tuned Oracle SQL performance for batch jobs.

SKILLS
Java, Spring Boot, Oracle, Shell

EDUCATION
BACHELOR of Information Management, Beijing Union University, 2017
"""


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    job_path = OUT_DIR / "job-backend-0001.json"
    job_path.write_text(json.dumps(JOB, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[OK] {job_path}")

    for name, text in (
        ("resume-strong.pdf", STRONG),
        ("resume-medium.pdf", MEDIUM),
        ("resume-weak.pdf", WEAK),
    ):
        path = OUT_DIR / name
        path.write_bytes(make_pdf(text))
        print(f"[OK] {path} ({path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
