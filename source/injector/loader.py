"""Unified loader for `skeleton_merge.json`, A-type, B-type (LLMEXT), and standard ZZMI mods."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..core.bone_math import read_max_bone_from_blend_buf
from ..core.schema import MergeConfig, PartConfig
from .ini_parser import (
    IniSection,
    find_section,
    get_resource_filename,
    parse_ini_sections,
    read_ini_text,
    resolve_ini_path,
)
from .zzmi import (
    DRAWINDEXED_RE,
    DRAW_RE,
    VB0_RE,
    VB2_RE,
    _detect_vertex_count_for_part,
    _resolve_part_sections,
)


COPY_VST0_RE = re.compile(r"^\s*([^\s=]+)\s*=\s*copy\s+vs-t0\b", re.IGNORECASE)
CS_T_BIND_RE = re.compile(r"^\s*cs-t(\d+)\s*=\s*(?:ref\s+)?([^\s;]+)", re.IGNORECASE)
RUN_CALL_RE = re.compile(r"^\s*run\s*=\s*([^\s;]+)", re.IGNORECASE)

# HLSL parsing patterns for B-type (LLMEXT_MERGE_BONES.hlsl and similar)
IF_ID_LT_RE = re.compile(r"if\s*\(\s*id\s*<\s*(\d+)\s*\)\s*\{([^}]*)\}", re.DOTALL)
REBASE_CALL_RE = re.compile(
    r"Rebase\w*\s*\(\s*t(\d+)\s*\[\s*(\d+)\s*\]\s*,[^,]+,[^,]+,\s*t(\d+)\s*\[\s*(\d+)\s*\]",
    re.DOTALL,
)
DIRECT_T_READ_RE = re.compile(r"\bt(\d+)\s*\[")


def load_merge_config_from_ini(ini_path: str | Path) -> MergeConfig:
    """Auto-detect and load a `MergeConfig` from a mod folder or `.ini` file.

    Detection order:
    1. `skeleton_merge.json` metadata exported by `export_vb-helper-for-blender` (`EVBH_JSON`).
    2. A-type: `; SKELETON_MERGE_META = {...}` embedded in `.ini` (`SM_A`).
    3. B-type: Custom skeleton merge shader such as `LLMEXT_MERGE_BONES.hlsl` (`LLMEXT_B`).
    4. Standard: Unmerged XXMI-Toolbox ZZMI `.ini` (`STANDARD`).
    """
    raw = Path(ini_path)
    if raw.is_dir():
        mod_dir = raw
        resolved_ini = resolve_ini_path(mod_dir)
    elif raw.is_file():
        mod_dir = raw.parent
        resolved_ini = raw
    else:
        raise FileNotFoundError(f"경로를 찾을 수 없습니다: {raw}")

    lines: List[str] = []
    sections: List[IniSection] = []
    if resolved_ini is not None and resolved_ini.is_file():
        text = read_ini_text(resolved_ini)
        lines = text.splitlines()
        sections = parse_ini_sections(lines)

    # 1. Try `skeleton_merge.json` in mod_dir (exported by export_vb-helper-for-blender)
    evbh_cfg = _try_load_evbh_json(mod_dir, sections, resolved_ini)
    if evbh_cfg is not None:
        return evbh_cfg

    if resolved_ini is not None and resolved_ini.is_file():
        # 2. Try A-type metadata
        for line in lines:
            cfg = MergeConfig.from_meta_line(line, ini_path=str(resolved_ini))
            if cfg is not None:
                for part in cfg.parts:
                    _resolve_part_sections(part, sections)
                    if part.vertex_count <= 0:
                        part.vertex_count = _detect_vertex_count_for_part(part, sections, mod_dir)
                cfg.recompute_offsets()
                return cfg

        # 3. Try B-type (LLMEXT / custom merge HLSL)
        b_cfg = _try_load_b_type(resolved_ini, sections, mod_dir)
        if b_cfg is not None:
            return b_cfg

        # 4. Standard unmerged ZZMI INI
        return _load_standard_zzmi(resolved_ini, sections, mod_dir)

    # 5. No INI present: try `hash.json` (fresh XXMI character dump / asset folder)
    hash_cfg = _try_load_hash_json(mod_dir)
    if hash_cfg is not None:
        return hash_cfg

    raise FileNotFoundError(
        f"폴더에서 INI, skeleton_merge.json 또는 hash.json을 찾을 수 없습니다: {mod_dir}"
    )


def _try_load_hash_json(mod_dir: Path) -> Optional[MergeConfig]:
    """Load component names and blend_vb hashes from a fresh ZZMI asset/dump `hash.json`."""
    hash_path = mod_dir / "hash.json"
    if not hash_path.is_file():
        return None

    try:
        data = json.loads(hash_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None

    if not isinstance(data, list):
        return None

    blend_bufs = sorted(
        f for f in mod_dir.iterdir()
        if f.is_file() and f.name.lower().endswith("blend.buf")
    )

    parts: List[PartConfig] = []
    for idx, entry in enumerate(data):
        if not isinstance(entry, dict):
            continue
        blend_vb = str(entry.get("blend_vb") or "").strip()
        if not blend_vb:
            continue
        comp_name = str(entry.get("component_name") or f"Part{idx}").strip()

        bone_count = 0
        comp_low = comp_name.lower()
        for bf in blend_bufs:
            if comp_low in bf.name.lower():
                detected = read_max_bone_from_blend_buf(bf)
                if detected is not None:
                    bone_count = detected
                break

        parts.append(
            PartConfig(
                name=comp_name,
                blend_hash=blend_vb,
                bone_count=bone_count,
            )
        )

    if not parts:
        return None

    cfg = MergeConfig(
        game="ZZMI",
        source_format="HASH_JSON",
        parts=parts,
        ini_path=str(mod_dir),
    )
    cfg.recompute_offsets()
    return cfg


def _try_load_evbh_json(
    mod_dir: Path,
    sections: List[IniSection],
    resolved_ini: Optional[Path],
) -> Optional[MergeConfig]:
    """Load `skeleton_merge.json` written by `export_vb-helper-for-blender`."""
    json_path = mod_dir / "skeleton_merge.json"
    if not json_path.is_file():
        return None

    try:
        payload = json.loads(json_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None

    if not isinstance(payload, dict):
        return None

    # Handle both single-entry (`{"parts": [...]}`) and multi-entry (`{"entries": [...]}`)
    entry: Dict[str, Any] = payload
    if "parts" not in entry and isinstance(entry.get("entries"), list) and entry["entries"]:
        entry = entry["entries"][0]

    raw_parts = entry.get("parts")
    if isinstance(raw_parts, dict):
        raw_parts = list(raw_parts.values())
    if not isinstance(raw_parts, list) or len(raw_parts) < 2:
        return None

    raw_parts_sorted = sorted(raw_parts, key=lambda p: int(p.get("offset", 0)))

    # Optional map from exported Blend.buf filename -> resource section name in INI
    buf_to_res: Dict[str, str] = {}
    for sec in sections:
        if sec.name_lower.startswith("resource"):
            fn = sec.get_value("filename")
            if fn:
                buf_to_res[Path(fn).name.lower()] = sec.name

    parts: List[PartConfig] = []
    for idx, rp in enumerate(raw_parts_sorted):
        comp_name = (rp.get("component") or rp.get("tag") or f"Part{idx}").strip()
        offset = int(rp.get("offset", 0))
        count = int(rp.get("count", 0))
        anchor_self = rp.get("anchor_self_bone")
        if anchor_self is None:
            anchor_self = rp.get("anchor_bone")
        anchor_self_int = int(anchor_self) if anchor_self is not None else 0
        anchor_base = rp.get("anchor_base_bone")
        anchor_base_int = int(anchor_base) if anchor_base is not None else 0

        exported_blend = (rp.get("exported_blend") or "").strip()
        blend_res = buf_to_res.get(Path(exported_blend).name.lower(), "") if exported_blend else ""

        p = PartConfig(
            name=comp_name,
            blend_hash=str(rp.get("blend_hash", "")).strip(),
            bone_count=count,
            bone_offset=offset,
            anchor_base_bone=anchor_base_int,
            anchor_self_bone=anchor_self_int,
            blend_resource=blend_res,
        )
        if sections:
            _resolve_part_sections(p, sections)
            p.vertex_count = _detect_vertex_count_for_part(p, sections, mod_dir)
        parts.append(p)

    return MergeConfig(
        game=str(entry.get("game", "ZZMI")),
        source_format="EVBH_JSON",
        parts=parts,
        ini_path=str(resolved_ini) if resolved_ini is not None else str(mod_dir),
    )


def _strip_part_name(blend_section_name: str) -> str:
    name = blend_section_name
    if name.lower().startswith("textureoverride"):
        name = name[len("textureoverride"):]
    if name.lower().endswith("blend"):
        name = name[:-len("blend")]
    return name or blend_section_name


def _try_load_b_type(
    ini_path: Path,
    sections: List[IniSection],
    mod_dir: Path,
) -> Optional[MergeConfig]:
    """Detect and parse B-type skeleton merge (e.g., `LLMEXT_MERGE_BONES.hlsl`)."""
    merge_shader_sec: Optional[IniSection] = None
    hlsl_text: Optional[str] = None

    for sec in sections:
        if not sec.name_lower.startswith("customshader"):
            continue
        cs_rel = sec.get_value("cs")
        if not cs_rel:
            continue
        cs_path = (mod_dir / cs_rel.replace("\\", "/")).resolve()
        if not cs_path.is_file():
            continue
        try:
            content = cs_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "MergedRow" in content or ("Rebase(" in content and "SV_DispatchThreadID" in content):
            merge_shader_sec = sec
            hlsl_text = content
            break

    if merge_shader_sec is None or hlsl_text is None:
        return None

    # Parse MergedRow(...) branches from HLSL
    # Extract body of MergedRow if present, otherwise scan whole file
    body_start = hlsl_text.find("MergedRow")
    search_text = hlsl_text[body_start:] if body_start >= 0 else hlsl_text
    # Stop before [numthreads if MergedRow precedes main
    nt_idx = search_text.find("[numthreads")
    if nt_idx > 0:
        search_text = search_text[:nt_idx]

    branches: List[Dict[str, int]] = []
    prev_row_end = 0
    for m in IF_ID_LT_RE.finditer(search_text):
        row_end = int(m.group(1))
        body = m.group(2)
        if row_end <= prev_row_end:
            continue
        row_count = row_end - prev_row_end

        slot = len(branches)
        anchor_self = 0
        anchor_base = 0

        m_reb = REBASE_CALL_RE.search(body)
        if m_reb:
            slot = int(m_reb.group(1))
            anchor_self = int(m_reb.group(2)) // 3
            # group(3) is base slot (usually 0)
            anchor_base = int(m_reb.group(4)) // 3
        else:
            m_t = DIRECT_T_READ_RE.search(body)
            if m_t:
                slot = int(m_t.group(1))

        branches.append({
            "slot": slot,
            "row_offset": prev_row_end,
            "row_count": row_count,
            "bone_offset": prev_row_end // 3,
            "bone_count": row_count // 3,
            "anchor_self": anchor_self,
            "anchor_base": anchor_base,
        })
        prev_row_end = row_end

    if len(branches) < 2:
        return None

    # Find CommandList that runs `merge_shader_sec.name` and read its `cs-t<slot> = ref <VSTResource>`
    slot_to_vst_res: Dict[int, str] = {}
    for sec in sections:
        if not sec.name_lower.startswith("commandlist"):
            continue
        calls_merge = any(
            (m := RUN_CALL_RE.match(l)) and m.group(1).lower() == merge_shader_sec.name_lower
            for l in sec.lines
        )
        if not calls_merge:
            continue
        for line in sec.lines:
            mt = CS_T_BIND_RE.match(line)
            if mt:
                s_idx = int(mt.group(1))
                res_name = mt.group(2).strip()
                if res_name.lower() != "null" and s_idx not in slot_to_vst_res:
                    slot_to_vst_res[s_idx] = res_name
        if slot_to_vst_res:
            break

    # Map VST resource name -> TextureOverride...Blend section via `<VSTResource> = copy vs-t0`
    vst_to_blend_sec: Dict[str, IniSection] = {}
    for sec in sections:
        if not sec.name_lower.startswith("textureoverride"):
            continue
        for line in sec.lines:
            mc = COPY_VST0_RE.match(line)
            if mc:
                vst_to_blend_sec[mc.group(1).strip().lower()] = sec

    # Map Skin CommandLists (`cs-t1 = ref Resource...Position`, `cs-t2 = ref Resource...Blend`)
    blend_res_to_pos_res: Dict[str, str] = {}
    for sec in sections:
        if not sec.name_lower.startswith("commandlist"):
            continue
        pos_r = None
        bld_r = None
        for line in sec.lines:
            mt = CS_T_BIND_RE.match(line)
            if mt:
                if mt.group(1) == "1" and mt.group(2).lower() != "null":
                    pos_r = mt.group(2).strip()
                elif mt.group(1) == "2" and mt.group(2).lower() != "null":
                    bld_r = mt.group(2).strip()
        if pos_r and bld_r:
            blend_res_to_pos_res[bld_r.lower()] = pos_r

    parts: List[PartConfig] = []
    for idx, br in enumerate(branches):
        slot = br["slot"]
        vst_res = slot_to_vst_res.get(slot, "")
        blend_sec = vst_to_blend_sec.get(vst_res.lower()) if vst_res else None

        if blend_sec is not None:
            part_name = _strip_part_name(blend_sec.name)
            blend_hash = (blend_sec.get_value("hash") or "").strip()
            blend_sec_name = blend_sec.name
            pos_res = ""
            bld_res = ""
            for line in blend_sec.lines:
                m0 = VB0_RE.match(line)
                if m0 and not pos_res and m0.group(2).strip().lower().startswith("resource"):
                    pos_res = m0.group(2).strip()
                m2 = VB2_RE.match(line)
                if m2 and not bld_res and m2.group(2).strip().lower().startswith("resource"):
                    bld_res = m2.group(2).strip()
            if not pos_res and bld_res:
                pos_res = blend_res_to_pos_res.get(bld_res.lower(), "")
        else:
            part_name = vst_res.replace("Resource", "") if vst_res else f"Part{idx}"
            blend_hash = ""
            blend_sec_name = ""
            pos_res = ""
            bld_res = ""

        p = PartConfig(
            name=part_name,
            blend_hash=blend_hash,
            bone_count=br["bone_count"],
            bone_offset=br["bone_offset"],
            anchor_base_bone=br["anchor_base"],
            anchor_self_bone=br["anchor_self"],
            position_resource=pos_res,
            blend_resource=bld_res,
            blend_section=blend_sec_name,
        )
        _resolve_part_sections(p, sections)
        p.vertex_count = _detect_vertex_count_for_part(p, sections, mod_dir)
        parts.append(p)

    return MergeConfig(
        game="ZZMI",
        source_format="LLMEXT_B",
        parts=parts,
        ini_path=str(ini_path),
    )


def _load_standard_zzmi(
    ini_path: Path,
    sections: List[IniSection],
    mod_dir: Path,
) -> MergeConfig:
    """Scan a standard unmerged XXMI-Toolbox ZZMI INI and auto-discover all Blend parts."""
    parts: List[PartConfig] = []

    for sec in sections:
        if not sec.name_lower.startswith("textureoverride"):
            continue
        has_draw_type_1 = any("DRAW_TYPE == 1" in line.upper() for line in sec.lines)
        has_vb2 = any(VB2_RE.match(line) for line in sec.lines)
        if not (has_draw_type_1 and has_vb2):
            continue

        part_name = _strip_part_name(sec.name)
        blend_hash = (sec.get_value("hash") or "").strip()
        pos_res = ""
        bld_res = ""
        for line in sec.lines:
            m0 = VB0_RE.match(line)
            if m0 and not pos_res and m0.group(2).strip().lower().startswith("resource"):
                pos_res = m0.group(2).strip()
            m2 = VB2_RE.match(line)
            if m2 and not bld_res and m2.group(2).strip().lower().startswith("resource"):
                bld_res = m2.group(2).strip()

        bone_count = 0
        if bld_res:
            bld_file = get_resource_filename(sections, bld_res)
            if bld_file:
                detected = read_max_bone_from_blend_buf(mod_dir / bld_file)
                if detected is not None:
                    bone_count = detected

        part = PartConfig(
            name=part_name,
            blend_hash=blend_hash,
            bone_count=bone_count,
            position_resource=pos_res,
            blend_resource=bld_res,
            blend_section=sec.name,
        )
        _resolve_part_sections(part, sections)
        part.vertex_count = _detect_vertex_count_for_part(part, sections, mod_dir)
        parts.append(part)

    cfg = MergeConfig(
        game="ZZMI",
        source_format="STANDARD",
        parts=parts,
        ini_path=str(ini_path),
    )
    cfg.recompute_offsets()
    return cfg
