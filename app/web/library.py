"""人才库只读视图：直接 scroll Qdrant 的 `candidates_v1`。

为什么前端直连 Qdrant：
- 后端契约里没有「列出人才库」的接口，而 P5 约束禁止新增业务接口；
- 这里只做**只读 scroll**（`with_vector=false`），不写库、不改 schema、不改集合结构；
- 失败时页面降级为提示，不影响上传/召回/精判/审批这些主链路。

纯函数（`profiles_from_points` / `filter_profiles` / `aggregate_profiles`）不依赖
streamlit 与网络，pytest 可直接覆盖。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

import requests

from app.web.config import WebConfig

SCROLL_PAGE = 256
SCROLL_MAX_PAGES = 8  # 演示规模足够；避免大库时把前端拖死


@dataclass(frozen=True)
class Profile:
    """一份已入库简历（合并同一 doc_id 的多路向量点）。"""

    doc_id: str
    city: str
    years: float | None
    title: str
    skills: tuple[str, ...]
    degrees: tuple[str, ...]
    source_file: str
    indexed_at: str

    @property
    def code(self) -> str:
        """脱敏编号：只留后 4 位，够区分、不暴露原始 ID。"""
        tail = self.doc_id.replace("cand-", "")[-4:].upper() or "????"
        return f"C-{tail}"


def mask_id(doc_id: str) -> str:
    tail = (doc_id or "").replace("cand-", "")[-4:].upper() or "????"
    return f"C-{tail}"


def _as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def profiles_from_points(points: Iterable[dict[str, Any]]) -> list[Profile]:
    """把 scroll 回来的 points 去重成「一份简历一条」。

    同一 doc_id 会因 4–5 路命名向量产生多条点；优先保留 `vector_kind == "profile"`。
    """
    best: dict[str, dict[str, Any]] = {}
    for point in points:
        payload = point.get("payload") or point
        doc_id = payload.get("doc_id")
        if not doc_id:
            continue
        current = best.get(doc_id)
        if current is None or payload.get("vector_kind") == "profile":
            best[doc_id] = payload

    profiles: list[Profile] = []
    for doc_id, payload in best.items():
        basic = payload.get("basic") or {}
        profiles.append(
            Profile(
                doc_id=doc_id,
                city=(basic.get("city") or "—").strip() or "—",
                years=_as_float(basic.get("years_experience")),
                title=(payload.get("title") or "").strip(),
                skills=tuple(payload.get("skill_names") or ()),
                degrees=tuple(payload.get("education_degrees") or ()),
                source_file=payload.get("source_file") or "",
                indexed_at=(payload.get("indexed_at") or "")[:19].replace("T", " "),
            )
        )
    profiles.sort(key=lambda p: (p.indexed_at, p.doc_id), reverse=True)
    return profiles


def filter_profiles(
    profiles: Sequence[Profile],
    *,
    cities: Sequence[str] = (),
    skills: Sequence[str] = (),
    min_years: float | None = None,
    keyword: str = "",
) -> list[Profile]:
    kw = keyword.strip().lower()
    result = []
    for p in profiles:
        if cities and p.city not in cities:
            continue
        if skills and not set(skills) <= set(p.skills):
            continue
        if min_years is not None and (p.years is None or p.years < min_years):
            continue
        if kw and kw not in f"{p.title} {p.city} {' '.join(p.skills)} {p.code}".lower():
            continue
        result.append(p)
    return result


def _counter(values: Iterable[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        if not value:
            continue
        counts[value] = counts.get(value, 0) + 1
    return counts


def aggregate_profiles(profiles: Sequence[Profile]) -> dict[str, Any]:
    """人才库概览：总数、技能/城市分布、年限分档、平均年限。"""
    years = [p.years for p in profiles if p.years is not None]
    buckets = {"<3 年": 0, "3–5 年": 0, "6–10 年": 0, "10 年以上": 0}
    for value in years:
        if value < 3:
            buckets["<3 年"] += 1
        elif value <= 5:
            buckets["3–5 年"] += 1
        elif value <= 10:
            buckets["6–10 年"] += 1
        else:
            buckets["10 年以上"] += 1
    skill_counts = _counter(skill for p in profiles for skill in p.skills)
    city_counts = _counter(p.city for p in profiles)
    return {
        "total": len(profiles),
        "avg_years": round(sum(years) / len(years), 1) if years else None,
        "skills": dict(sorted(skill_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
        "cities": dict(sorted(city_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
        "years_buckets": buckets,
    }


def profile_rows(profiles: Sequence[Profile], max_skills: int = 5) -> list[dict[str, Any]]:
    """表格行（已脱敏：不展示姓名与完整 ID）。"""
    return [
        {
            "候选人编号": p.code,
            "岗位意向": p.title or "—",
            "城市": p.city,
            "工作年限": "—" if p.years is None else f"{p.years:.0f} 年",
            "技能标签": "、".join(p.skills[:max_skills]) or "—",
            "入库时间": p.indexed_at or "—",
        }
        for p in profiles
    ]


@dataclass
class TalentLibrary:
    """只读人才库客户端（HTTP scroll，无写入能力）。"""

    config: WebConfig = field(default_factory=WebConfig.from_env)
    session: requests.Session = field(default_factory=requests.Session)
    collection: str = "candidates_v1"

    def _url(self, path: str) -> str:
        return f"{self.config.qdrant_url.rstrip('/')}{path}"

    def scroll_points(self, *, timeout: float = 8.0) -> list[dict[str, Any]]:
        url = self._url(f"/collections/{self.collection}/points/scroll")
        points: list[dict[str, Any]] = []
        offset: Any = None
        for _ in range(SCROLL_MAX_PAGES):
            body: dict[str, Any] = {"limit": SCROLL_PAGE, "with_payload": True, "with_vector": False}
            if offset is not None:
                body["offset"] = offset
            try:
                resp = self.session.post(url, json=body, timeout=timeout)
            except requests.RequestException as exc:  # 网络层失败交给页面兜底
                raise TalentLibraryError(f"Qdrant 连不上：{self.config.qdrant_url}") from exc
            if resp.status_code >= 400:
                raise TalentLibraryError(f"Qdrant 返回 HTTP {resp.status_code}（集合 {self.collection}）")
            payload = resp.json().get("result") or {}
            points.extend(payload.get("points") or [])
            offset = payload.get("next_page_offset")
            if offset is None:
                break
        return points

    def profiles(self, *, timeout: float = 8.0) -> list[Profile]:
        return profiles_from_points(self.scroll_points(timeout=timeout))


class TalentLibraryError(RuntimeError):
    """人才库读取失败（只读视图，失败时页面降级）。"""
