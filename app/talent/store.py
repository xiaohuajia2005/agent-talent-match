"""人才库本地存储：人才档案、简历原件、人工备注。

设计约束（与既有架构对齐）：
1. 只新增表 / 新增列，不改动 `match_reports` 既有结构与召回/精判/打分链路；
2. 简历原件两种形态共存（P7 引入对象存储）：
   - 云端：`storage_backend='s3'`，存 `object_key` + `public_url`，`content` 为空 BLOB（真的不落地）；
   - 本地降级：`storage_backend='local'`，`content` 存 PDF 字节（未配 S3_* 或上云失败时）；
   读取方按 `object_key` 是否为空判断，不靠猜；
3. 人工备注一人一条（后写覆盖），带更新时间，便于审批留痕。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS talent_profile (
    candidate_id     TEXT PRIMARY KEY,
    name             TEXT NOT NULL DEFAULT '',
    gender           TEXT NOT NULL DEFAULT '',
    employment_type  TEXT NOT NULL DEFAULT '',
    target_title     TEXT NOT NULL DEFAULT '',
    city             TEXT NOT NULL DEFAULT '',
    years_experience REAL,
    education        TEXT NOT NULL DEFAULT '',
    skills           TEXT NOT NULL DEFAULT '[]',
    source_file      TEXT NOT NULL DEFAULT '',
    updated_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resume_files (
    candidate_id TEXT PRIMARY KEY,
    filename     TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size_bytes   INTEGER NOT NULL,
    sha256       TEXT NOT NULL,
    content      BLOB NOT NULL,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS candidate_notes (
    candidate_id TEXT PRIMARY KEY,
    note         TEXT NOT NULL DEFAULT '',
    updated_at   TEXT NOT NULL
);
"""

# 老库升级：只 ADD COLUMN，不重建表（表里可能已经有真实简历 BLOB）
_MIGRATIONS = (
    ("storage_backend", "TEXT NOT NULL DEFAULT 'local'"),
    ("object_key", "TEXT NOT NULL DEFAULT ''"),
    ("public_url", "TEXT NOT NULL DEFAULT ''"),
    ("storage_updated_at", "TEXT NOT NULL DEFAULT ''"),
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TalentStore:
    """人才档案 / 简历原件 / 人工备注三张表的读写门面。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            self._ensure_columns(conn)

    @staticmethod
    def _ensure_columns(conn: sqlite3.Connection) -> None:
        """给 P7 之前建的库补列；重复执行安全（PRAGMA 里已有就跳过）。"""
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(resume_files)")}
        for name, ddl in _MIGRATIONS:
            if name not in existing:
                conn.execute(f"ALTER TABLE resume_files ADD COLUMN {name} {ddl}")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    # ---------- 人才档案 ----------
    def upsert_profile(self, profile: dict[str, Any]) -> None:
        candidate_id = str(profile.get("candidate_id") or "").strip()
        if not candidate_id:
            raise ValueError("candidate_id 不能为空")
        skills = profile.get("skills") or []
        values = {
            "candidate_id": candidate_id,
            "name": (profile.get("name") or "").strip(),
            "gender": (profile.get("gender") or "").strip(),
            "employment_type": (profile.get("employment_type") or "").strip(),
            "target_title": (profile.get("target_title") or "").strip(),
            "city": (profile.get("city") or "").strip(),
            "years_experience": profile.get("years_experience"),
            "education": (profile.get("education") or "").strip(),
            "skills": json.dumps(list(skills)[:32], ensure_ascii=False),
            "source_file": (profile.get("source_file") or "").strip(),
            "updated_at": _now(),
        }
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO talent_profile (candidate_id, name, gender, employment_type, target_title,
                                            city, years_experience, education, skills, source_file, updated_at)
                VALUES (:candidate_id, :name, :gender, :employment_type, :target_title,
                        :city, :years_experience, :education, :skills, :source_file, :updated_at)
                ON CONFLICT(candidate_id) DO UPDATE SET
                    name=excluded.name, gender=excluded.gender,
                    employment_type=excluded.employment_type, target_title=excluded.target_title,
                    city=excluded.city, years_experience=excluded.years_experience,
                    education=excluded.education, skills=excluded.skills,
                    source_file=excluded.source_file, updated_at=excluded.updated_at
                """,
                values,
            )

    def list_profiles(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM talent_profile").fetchall()
        return [self._profile_row(row) for row in rows]

    def get_profile(self, candidate_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM talent_profile WHERE candidate_id = ?", (candidate_id,)
            ).fetchone()
        return self._profile_row(row) if row else None

    @staticmethod
    def _profile_row(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        try:
            data["skills"] = json.loads(data.get("skills") or "[]")
        except json.JSONDecodeError:
            data["skills"] = []
        return data

    # ---------- 简历原件 ----------
    def save_resume(
        self,
        candidate_id: str,
        content: bytes,
        *,
        filename: str,
        content_type: str = "application/pdf",
    ) -> dict[str, Any]:
        """本地形态（降级 / 未配对象存储时用）：PDF 字节直接进 sqlite。"""
        if not candidate_id:
            raise ValueError("candidate_id 不能为空")
        digest = hashlib.sha256(content).hexdigest()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO resume_files (candidate_id, filename, content_type, size_bytes,
                                          sha256, content, created_at, storage_backend,
                                          object_key, public_url, storage_updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'local', '', '', ?)
                ON CONFLICT(candidate_id) DO UPDATE SET
                    filename=excluded.filename, content_type=excluded.content_type,
                    size_bytes=excluded.size_bytes, sha256=excluded.sha256,
                    content=excluded.content, created_at=excluded.created_at,
                    storage_backend='local', object_key='', public_url='',
                    storage_updated_at=excluded.storage_updated_at
                """,
                (candidate_id, filename, content_type, len(content), digest, content, _now(), _now()),
            )
        return {
            "candidate_id": candidate_id,
            "filename": filename,
            "size_bytes": len(content),
            "sha256": digest,
            "storage_backend": "local",
            "object_key": "",
            "public_url": "",
        }

    def save_resume_ref(
        self,
        candidate_id: str,
        *,
        filename: str,
        content_type: str = "application/pdf",
        size_bytes: int,
        sha256: str,
        object_key: str,
        public_url: str = "",
        storage_backend: str = "s3",
    ) -> dict[str, Any]:
        """云端形态：只记 object_key / URL，`content` 存空 BLOB（真正把字节从库里剥掉）。"""
        if not candidate_id:
            raise ValueError("candidate_id 不能为空")
        if not object_key:
            raise ValueError("object_key 不能为空")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO resume_files (candidate_id, filename, content_type, size_bytes,
                                          sha256, content, created_at, storage_backend,
                                          object_key, public_url, storage_updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(candidate_id) DO UPDATE SET
                    filename=excluded.filename, content_type=excluded.content_type,
                    size_bytes=excluded.size_bytes, sha256=excluded.sha256,
                    content=excluded.content, created_at=excluded.created_at,
                    storage_backend=excluded.storage_backend, object_key=excluded.object_key,
                    public_url=excluded.public_url, storage_updated_at=excluded.storage_updated_at
                """,
                (
                    candidate_id,
                    filename,
                    content_type,
                    int(size_bytes),
                    sha256,
                    b"",
                    _now(),
                    storage_backend,
                    object_key,
                    public_url,
                    _now(),
                ),
            )
        return {
            "candidate_id": candidate_id,
            "filename": filename,
            "size_bytes": int(size_bytes),
            "sha256": sha256,
            "storage_backend": storage_backend,
            "object_key": object_key,
            "public_url": public_url,
        }

    def get_resume(self, candidate_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT candidate_id, filename, content_type, size_bytes, sha256, content, created_at, "
                "storage_backend, object_key, public_url FROM resume_files WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["content"] = data.get("content") or b""
        data["storage_backend"] = data.get("storage_backend") or "local"
        data["object_key"] = data.get("object_key") or ""
        data["public_url"] = data.get("public_url") or ""
        return data

    def resume_meta(self, candidate_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT candidate_id, filename, content_type, size_bytes, sha256, created_at, "
                "storage_backend, object_key, public_url FROM resume_files WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        return dict(row) if row else None

    # ---------- 迁移用（scripts/migrate_files_to_r2.py） ----------
    def local_resume_rows(self, *, limit: int | None = None) -> list[dict[str, Any]]:
        """还没上云、且库里确实有字节的行。"""
        sql = (
            "SELECT candidate_id, filename, content_type, size_bytes, sha256, content "
            "FROM resume_files WHERE (object_key IS NULL OR object_key = '') AND length(content) > 0 "
            "ORDER BY created_at"
        )
        params: tuple[Any, ...] = ()
        if limit:
            sql += " LIMIT ?"
            params = (int(limit),)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def update_resume_storage(
        self,
        candidate_id: str,
        *,
        object_key: str,
        public_url: str = "",
        storage_backend: str = "s3",
        drop_content: bool = True,
    ) -> None:
        """迁移脚本回写：默认把本地 BLOB 清空（真正剥离），传 drop_content=False 保留副本。"""
        content_sql = "content = X'', " if drop_content else ""
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE resume_files SET {content_sql}storage_backend = ?, object_key = ?, "
                "public_url = ?, storage_updated_at = ? WHERE candidate_id = ?",
                (storage_backend, object_key, public_url, _now(), candidate_id),
            )

    # ---------- 人工备注 ----------
    def set_note(self, candidate_id: str, note: str) -> dict[str, Any]:
        payload = {"candidate_id": candidate_id, "note": note or "", "updated_at": _now()}
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO candidate_notes (candidate_id, note, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(candidate_id) DO UPDATE SET note=excluded.note, updated_at=excluded.updated_at
                """,
                (candidate_id, payload["note"], payload["updated_at"]),
            )
        return payload

    def get_note(self, candidate_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT candidate_id, note, updated_at FROM candidate_notes WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        return dict(row) if row else None

    def notes(self) -> dict[str, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT candidate_id, note, updated_at FROM candidate_notes").fetchall()
        return {row["candidate_id"]: dict(row) for row in rows}
