#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""初始化 Qdrant 集合与 payload 索引（幂等，可反复执行）。

集合与向量配置完全取自 app/config.py + app/ingest/vectors.py，不在脚本里重复声明：
- candidates_v1：skill_vec / capability_vec / experience_vec / summary_vec（1024 维，COSINE）
- jobs_v1      ：skill_vec / capability_vec / responsibility_vec / summary_vec
- chunks_v1    ：chunk_vec

用法：
    python scripts/init_qdrant.py
    python scripts/init_qdrant.py --url http://127.0.0.1:6333
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.ingest.qdrant_store import QdrantStore  # noqa: E402


def _vector_names(store: QdrantStore, collection: str) -> list[str]:
    try:
        info = store.client.get_collection(collection)
        vectors = info.config.params.vectors
        return sorted(vectors.keys()) if isinstance(vectors, dict) else ["(single)"]
    except Exception:  # noqa: BLE001 - 仅用于展示
        return ["(读取失败)"]


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="初始化 Qdrant 集合与索引")
    parser.add_argument("--url", default=None, help="覆盖 QDRANT_URL")
    args = parser.parse_args()

    settings = get_settings()
    if args.url:
        settings = settings.model_copy(update={"qdrant_url": args.url})

    store = QdrantStore.from_settings(settings)
    print(f"Qdrant: {settings.qdrant_url}")
    store.ensure_collections()
    store.ensure_payload_indexes()

    ok = True
    for name in (
        settings.qdrant_collection_candidates,
        settings.qdrant_collection_jobs,
        settings.qdrant_collection_chunks,
    ):
        try:
            count = store.count(name)
        except Exception as exc:  # noqa: BLE001
            print(f"  [FAIL] {name}: {exc}")
            ok = False
            continue
        print(f"  [OK] {name}  vectors={_vector_names(store, name)}  points={count}")

    store.close()
    print("结论：集合与索引就绪" if ok else "结论：存在集合不可用，请检查 Qdrant")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
