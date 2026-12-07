"""人才库子包：本地档案 / 简历原件 / 备注的存储与视图装配。"""

from app.talent.roster import (
    build_rows,
    derive_employment_type,
    group_by_initial,
    initial_of,
    latest_scores,
    parse_gender,
    profile_from_payload,
)
from app.talent.store import TalentStore

__all__ = [
    "TalentStore",
    "build_rows",
    "derive_employment_type",
    "group_by_initial",
    "initial_of",
    "latest_scores",
    "parse_gender",
    "profile_from_payload",
]
