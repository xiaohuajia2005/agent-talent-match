"""文本切分（ADR-0003 §2.2）：字符近似切分 + 固定重叠，块 ID 可直接作为证据 chunk_id。"""

from __future__ import annotations

from dataclasses import dataclass

from app.config import get_settings


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    index: int
    text: str
    start_offset: int
    end_offset: int

    @property
    def length(self) -> int:
        return self.end_offset - self.start_offset


def chunk_document(
    doc_id: str,
    text: str,
    *,
    max_chars: int | None = None,
    overlap_chars: int | None = None,
    min_chars: int = 1,
) -> list[Chunk]:
    """按字符窗口切分，块之间保留重叠。

    - 偏移量对齐原文（text[start:end] == chunk.text），供证据回查使用；
    - 纯空白块直接丢弃，避免污染向量库。
    """
    settings = get_settings()
    max_chars = max_chars if max_chars is not None else settings.chunk_max_chars
    overlap_chars = overlap_chars if overlap_chars is not None else settings.chunk_overlap_chars

    if max_chars <= 0:
        raise ValueError("max_chars 必须为正数")
    if overlap_chars < 0:
        raise ValueError("overlap_chars 不能为负数")
    if overlap_chars >= max_chars:
        raise ValueError("overlap_chars 必须小于 max_chars，否则切分不会前进")

    body = text or ""
    if not body.strip():
        return []

    step = max_chars - overlap_chars
    chunks: list[Chunk] = []
    start = 0
    index = 0

    while start < len(body):
        end = min(start + max_chars, len(body))
        piece = body[start:end]
        if len(piece.strip()) >= min_chars:
            chunks.append(
                Chunk(
                    chunk_id=f"{doc_id}-c{index}",
                    doc_id=doc_id,
                    index=index,
                    text=piece,
                    start_offset=start,
                    end_offset=end,
                )
            )
            index += 1
        if end >= len(body):
            break
        start += step

    return chunks
