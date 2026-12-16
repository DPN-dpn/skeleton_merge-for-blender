"""Pure-Python data models and metadata serialization for Skeleton Merge."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


META_VERSION = 1
META_PREFIX = "; SKELETON_MERGE_META = "


def sanitize_identifier(name: str, fallback: str = "Part") -> str:
    """Return a 3DMigoto-safe alphanumeric/underscore identifier."""
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", (name or "").strip()).strip("_")
    if not cleaned:
        cleaned = fallback
    if cleaned[0].isdigit():
        cleaned = f"P_{cleaned}"
    return cleaned


@dataclass
class PartConfig:
    """Configuration for a single skeleton part participating in a merge."""

    name: str
    blend_hash: str = ""
    bone_count: int = 0
    bone_offset: int = 0
    anchor_base_bone: int = 0
    anchor_self_bone: int = 0
    vertex_count: int = 0
    position_resource: str = ""
    blend_resource: str = ""
    blend_section: str = ""
    ib_sections: List[str] = field(default_factory=list)
    blender_object: str = ""
    enabled: bool = True

    @property
    def safe_id(self) -> str:
        return sanitize_identifier(self.name, "Part")

    @property
    def row_count(self) -> int:
        return max(0, int(self.bone_count)) * 3

    @property
    def row_offset(self) -> int:
        return max(0, int(self.bone_offset)) * 3

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "blend_hash": self.blend_hash,
            "bone_count": int(self.bone_count),
            "bone_offset": int(self.bone_offset),
            "anchor_base_bone": int(self.anchor_base_bone),
            "anchor_self_bone": int(self.anchor_self_bone),
            "vertex_count": int(self.vertex_count),
            "position_resource": self.position_resource,
            "blend_resource": self.blend_resource,
            "blend_section": self.blend_section,
            "ib_sections": list(self.ib_sections),
            "blender_object": self.blender_object,
            "enabled": bool(self.enabled),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PartConfig":
        return cls(
            name=str(data.get("name", "Part")),
            blend_hash=str(data.get("blend_hash", "")),
            bone_count=int(data.get("bone_count", 0)),
            bone_offset=int(data.get("bone_offset", 0)),
            anchor_base_bone=int(data.get("anchor_base_bone", 0)),
            anchor_self_bone=int(data.get("anchor_self_bone", 0)),
            vertex_count=int(data.get("vertex_count", 0)),
            position_resource=str(data.get("position_resource", "")),
            blend_resource=str(data.get("blend_resource", "")),
            blend_section=str(data.get("blend_section", "")),
            ib_sections=[str(x) for x in data.get("ib_sections", [])],
            blender_object=str(data.get("blender_object", "")),
            enabled=bool(data.get("enabled", True)),
        )


@dataclass
class MergeConfig:
    """Full skeleton merge configuration for a mod."""

    game: str = "ZZMI"
    source_format: str = "STANDARD"  # "SM_A", "LLMEXT_B", "STANDARD"
    parts: List[PartConfig] = field(default_factory=list)
    ini_path: str = ""

    @property
    def active_parts(self) -> List[PartConfig]:
        return [p for p in self.parts if p.enabled]

    @property
    def total_bones(self) -> int:
        active = self.active_parts
        if not active:
            return 0
        return max(p.bone_offset + p.bone_count for p in active)

    @property
    def total_rows(self) -> int:
        return self.total_bones * 3

    def recompute_offsets(self) -> None:
        """Assign contiguous bone offsets to active parts in order."""
        offset = 0
        for part in self.parts:
            if not part.enabled:
                continue
            part.bone_offset = offset
            offset += max(0, int(part.bone_count))

    def to_meta_line(self) -> str:
        payload = {
            "version": META_VERSION,
            "game": self.game,
            "parts": [p.to_dict() for p in self.active_parts],
        }
        return META_PREFIX + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_meta_line(cls, line: str, ini_path: str = "") -> Optional["MergeConfig"]:
        stripped = line.strip()
        if not stripped.startswith(META_PREFIX.strip()):
            return None
        idx = stripped.find("{")
        if idx < 0:
            return None
        try:
            payload = json.loads(stripped[idx:])
        except json.JSONDecodeError:
            return None
        parts = [PartConfig.from_dict(p) for p in payload.get("parts", [])]
        return cls(
            game=str(payload.get("game", "ZZMI")),
            source_format="SM_A",
            parts=parts,
            ini_path=ini_path,
        )
