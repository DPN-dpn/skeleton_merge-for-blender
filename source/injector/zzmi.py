"""ZZMI Skeleton Merge injector (Option B: self-contained `<mod_dir>/SkeletonMerge/`)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..core.schema import MergeConfig, PartConfig
from .base import GameAdapter, register_adapter
from .ini_parser import (
    INLINE_ORIG_PREFIX,
    IniSection,
    backup_ini_file,
    find_section,
    get_resource_filename,
    parse_ini_sections,
    read_ini_text,
    strip_injected_markers,
    write_ini_text,
)
from .templates.zzmi_shaders import SKINNING_HLSL, build_merge_bones_hlsl


SHADER_DIR_NAME = "SkeletonMerge"
MERGE_BONES_FILENAME = "MergeBones.hlsl"
SKINNING_FILENAME = "Skinning.hlsl"
INLINE_BEGIN = "; >>> SKELETON_MERGE_INLINE_BEGIN"
INLINE_END = "; <<< SKELETON_MERGE_INLINE_END"

DRAW_RE = re.compile(r"^(\s*)draw\s*=\s*(\d+)\s*,\s*\d+", re.IGNORECASE)
VB0_RE = re.compile(r"^(\s*)vb0\s*=\s*(.+?)\s*$", re.IGNORECASE)
VB2_RE = re.compile(r"^(\s*)vb2\s*=\s*(.+?)\s*$", re.IGNORECASE)
ELIF_DRAW1_RE = re.compile(r"^\s*(?:el)?if\s+.*DRAW_TYPE\s*==\s*1\b", re.IGNORECASE)
ENDIF_RE = re.compile(r"^\s*endif\b", re.IGNORECASE)
ELIF_ELSE_RE = re.compile(r"^\s*(?:elif\b|else\b)", re.IGNORECASE)
DRAWINDEXED_RE = re.compile(r"^(\s*)drawindexed\s*=", re.IGNORECASE)
IB_ASSIGN_RE = re.compile(r"^(\s*)ib\s*=\s*([^\s;]+)", re.IGNORECASE)


def _detect_vertex_count_for_part(
    part: PartConfig,
    sections: List[IniSection],
    mod_dir: Path,
) -> int:
    """Resolve vertex count from Blend section `Draw = N, 0`, VertexLimitRaise, or Position.buf."""
    # 1. Blend section Draw = N, 0
    if part.blend_section:
        sec = find_section(sections, part.blend_section)
        if sec is not None:
            for line in sec.lines:
                m = DRAW_RE.match(line)
                if m:
                    return int(m.group(2))

    # 2. VertexLimitRaise section matching part name
    vlr_name = f"TextureOverride{part.name}VertexLimitRaise"
    vlr_sec = find_section(sections, vlr_name)
    if vlr_sec is not None:
        v = vlr_sec.get_value("override_vertex_count")
        if v and v.isdigit():
            return int(v)

    # 3. Position.buf file size / 40
    if part.position_resource:
        fname = get_resource_filename(sections, part.position_resource)
        if fname:
            buf_path = mod_dir / fname
            if buf_path.is_file():
                return buf_path.stat().st_size // 40

    # No Draw / VertexLimitRaise / Position.buf found in target INI -> empty (0-vertex) part
    return 0


def _strip_blend_stem(section_name: str) -> str:
    stem = section_name
    if stem.lower().startswith("textureoverride"):
        stem = stem[len("textureoverride"):]
    if stem.lower().endswith("blend"):
        stem = stem[:-len("blend")]
    return stem or section_name


def _resolve_part_sections(part: PartConfig, sections: List[IniSection]) -> None:
    """Fill in or refresh blend_section / position_resource / blend_resource / ib_sections from INI."""
    # Match Blend section by existing name first, then by hash (handles renamed parts across mods!)
    blend_sec: Optional[IniSection] = None
    if part.blend_section:
        blend_sec = find_section(sections, part.blend_section)
    if blend_sec is None and part.blend_hash:
        h_low = part.blend_hash.lower()
        for sec in sections:
            if not sec.name_lower.startswith("textureoverride"):
                continue
            sec_hash = (sec.get_value("hash") or "").lower()
            if sec_hash == h_low:
                blend_sec = sec
                break
    if blend_sec is None:
        blend_sec = find_section(sections, f"TextureOverride{part.name}Blend")
    if blend_sec is None and part.name:
        # Fallback: match `Lower` -> `TextureOverrideDracaeneLowerBlend` or `DracaeneLowerA` -> `TextureOverrideDracaeneLowerBlend`
        clean_name = re.sub(r"(?<=[a-z])[A-D]$", "", part.name.strip()).lower()
        for sec in sections:
            if not (sec.name_lower.startswith("textureoverride") and sec.name_lower.endswith("blend")):
                continue
            stem_low = _strip_blend_stem(sec.name).lower()
            if stem_low == clean_name or stem_low.endswith(clean_name) or clean_name.endswith(stem_low):
                blend_sec = sec
                break

    # Drop stale section/resource names that do not exist in the target INI
    if blend_sec is None:
        part.blend_section = ""
    if part.position_resource and find_section(sections, part.position_resource) is None:
        part.position_resource = ""
    if part.blend_resource and find_section(sections, part.blend_resource) is None:
        part.blend_resource = ""

    resolved_stem = part.name
    if blend_sec is not None:
        part.blend_section = blend_sec.name
        resolved_stem = _strip_blend_stem(blend_sec.name)
        if not part.blend_hash:
            part.blend_hash = (blend_sec.get_value("hash") or "").strip()
        for line in blend_sec.lines:
            m0 = VB0_RE.match(line)
            if m0 and not part.position_resource:
                val = m0.group(2).strip()
                if val.lower().startswith("resource"):
                    part.position_resource = val
            m2 = VB2_RE.match(line)
            if m2 and not part.blend_resource:
                val = m2.group(2).strip()
                if val.lower().startswith("resource"):
                    part.blend_resource = val

    for stem in (resolved_stem, part.name):
        if not part.position_resource:
            cand = f"Resource{stem}Position"
            if find_section(sections, cand):
                part.position_resource = cand
        if not part.blend_resource:
            cand = f"Resource{stem}Blend"
            if find_section(sections, cand):
                part.blend_resource = cand

    # Resolve IB sections that draw this part (if not explicitly set or stale)
    existing_ibs = [s for s in part.ib_sections if find_section(sections, s) is not None]
    if existing_ibs:
        part.ib_sections = existing_ibs
        return

    # Infer IB sections from `ib = Resource<Stem>...IB` or `TextureOverride<Stem><Suffix>`
    stems_low = tuple({resolved_stem.lower(), part.name.lower()})
    res_prefixes = tuple(f"resource{s}" for s in stems_low)
    sec_prefixes = tuple(f"textureoverride{s}" for s in stems_low)
    found_ibs: List[str] = []
    for sec in sections:
        if not sec.name_lower.startswith("textureoverride"):
            continue
        if sec.name == part.blend_section:
            continue
        if sec.name_lower.endswith(("texcoord", "vertexlimitraise", "blend")):
            continue
        has_draw = any(DRAWINDEXED_RE.match(l) for l in sec.lines)
        ib_val = (sec.get_value("ib") or "").lower()
        if has_draw and (
            (ib_val and ib_val.startswith(res_prefixes))
            or sec.name_lower.startswith(sec_prefixes)
        ):
            found_ibs.append(sec.name)

    part.ib_sections = found_ibs


@register_adapter
class ZZMIGameAdapter(GameAdapter):
    """ZZMI Skeleton Merge adapter using self-contained `<mod_dir>/SkeletonMerge/` shaders."""

    game_id = "ZZMI"

    def inject(
        self,
        ini_path: str | Path,
        config: MergeConfig,
        create_backup: bool = True,
    ) -> str:
        ini_file = Path(ini_path)
        if not ini_file.is_file():
            raise FileNotFoundError(f"INI 파일을 찾을 수 없습니다: {ini_file}")

        active_parts = config.active_parts
        if len(active_parts) < 2:
            raise ValueError("스켈레톤 병합에는 최소 2개 이상의 활성 파츠가 필요합니다.")

        # Clean previous injection first so re-injection is 100% idempotent
        raw_text = read_ini_text(ini_file)
        clean_text = strip_injected_markers(raw_text)
        lines = clean_text.splitlines()
        sections = parse_ini_sections(lines)
        mod_dir = ini_file.parent

        # Resolve per-part INI bindings and vertex counts
        # Parts with vertex_count == 0 (e.g. entire merged body placed in Lower, Upper left empty)
        # still participate as capture-only skeleton sources via their Blend hash!
        for part in active_parts:
            _resolve_part_sections(part, sections)
            part.vertex_count = _detect_vertex_count_for_part(part, sections, mod_dir)
            if part.bone_count <= 0:
                raise ValueError(
                    f"파츠 '{part.name}'의 본 개수가 0입니다. 본 개수를 먼저 설정해 주세요."
                )
            if not part.blend_section and not part.blend_hash:
                raise ValueError(
                    f"파츠 '{part.name}'의 Blend 섹션과 해시를 모두 찾을 수 없습니다."
                )
            if part.vertex_count > 0 and (not part.position_resource or not part.blend_resource):
                raise ValueError(
                    f"파츠 '{part.name}'의 Position/Blend 리소스를 INI에서 찾지 못했습니다."
                )

        if not any(p.vertex_count > 0 for p in active_parts):
            raise ValueError("버텍스가 존재하는 파츠가 하나도 없습니다.")

        # Validate anchor bone bounds so an out-of-range anchor never zeroes out matrices
        base_count = active_parts[0].bone_count
        for part in active_parts[1:]:
            if not (0 <= part.anchor_base_bone < base_count):
                raise ValueError(
                    f"파츠 '{part.name}'의 0번 앵커 본({part.anchor_base_bone})이 "
                    f"기준 파츠 본 범위(0~{base_count - 1})를 벗어났습니다."
                )
            if not (0 <= part.anchor_self_bone < part.bone_count):
                raise ValueError(
                    f"파츠 '{part.name}'의 현재 앵커 본({part.anchor_self_bone})이 "
                    f"본 범위(0~{part.bone_count - 1})를 벗어났습니다."
                )

        config.recompute_offsets()

        if create_backup:
            backup_ini_file(ini_file)

        skinned_parts = [p for p in active_parts if p.vertex_count > 0]
        skinned_secondary_indices = [
            idx for idx, p in enumerate(active_parts) if idx > 0 and p.vertex_count > 0
        ]

        # Write HLSL shaders into `<mod_dir>/SkeletonMerge/`
        shader_dir = mod_dir / SHADER_DIR_NAME
        shader_dir.mkdir(parents=True, exist_ok=True)
        merge_hlsl = build_merge_bones_hlsl(active_parts, skinned_secondary_indices)
        (shader_dir / MERGE_BONES_FILENAME).write_text(merge_hlsl, encoding="utf-8", newline="\n")
        (shader_dir / SKINNING_FILENAME).write_text(SKINNING_HLSL, encoding="utf-8", newline="\n")

        # Build modified INI line-by-line by transforming sections in place
        section_replacements: Dict[int, List[str]] = {}
        synthetic_capture_parts: List[PartConfig] = []

        # 1. Constants section
        const_sec = find_section(sections, "Constants")
        const_lines = self._build_constants_lines(active_parts, skinned_parts)
        if const_sec is not None:
            section_replacements[const_sec.start_line] = const_sec.lines + const_lines

        # 2. Present section
        present_sec = find_section(sections, "Present")
        present_lines = [
            "; >>> SKELETON_MERGE_PRESENT_BEGIN",
            "post $sm_reset_pending = 1",
            "; <<< SKELETON_MERGE_PRESENT_END",
        ]
        if present_sec is not None:
            section_replacements[present_sec.start_line] = present_sec.lines + present_lines

        # 3. Blend override sections (capture vs-t0; skip native Draw only for skinned parts)
        for part in active_parts:
            bsec = find_section(sections, part.blend_section) if part.blend_section else None
            if bsec is not None:
                section_replacements[bsec.start_line] = self._transform_blend_section(
                    bsec, part, active_parts, skinned_parts
                )
            else:
                synthetic_capture_parts.append(part)

        # 4. IB draw sections (invoke CommandListSkelMergeSkin_<id> for skinned parts only)
        for part in skinned_parts:
            for ib_name in part.ib_sections:
                ib_sec = find_section(sections, ib_name)
                if ib_sec is not None:
                    section_replacements[ib_sec.start_line] = self._transform_ib_section(
                        ib_sec, part
                    )

        # 4b. Empty (0-vertex) parts: hide vanilla mesh by injecting `handling = skip` into their IB overrides
        for part in active_parts:
            if part.vertex_count > 0:
                continue
            stems_low = tuple({
                _strip_blend_stem(part.blend_section).lower() if part.blend_section else part.name.lower(),
                part.name.lower(),
            })
            sec_prefixes = tuple(f"textureoverride{s}" for s in stems_low if s)
            for sec in sections:
                if sec.start_line in section_replacements:
                    continue
                if not sec.name_lower.startswith(sec_prefixes):
                    continue
                if sec.name_lower.endswith(("texcoord", "vertexlimitraise", "blend")):
                    continue
                if sec.get_value("hash"):
                    section_replacements[sec.start_line] = self._transform_empty_ib_section(sec)

        # 5. Position & Blend Resource sections (ensure format = R32_FLOAT for skinned parts)
        for part in skinned_parts:
            for res_name in (part.position_resource, part.blend_resource):
                rsec = find_section(sections, res_name)
                if rsec is not None:
                    section_replacements[rsec.start_line] = self._ensure_r32_float(rsec)

        # Reassemble INI with transformed sections
        out_lines: List[str] = []
        cursor = 0
        for sec in sections:
            if cursor < sec.start_line:
                out_lines.extend(lines[cursor:sec.start_line])
            if sec.start_line in section_replacements:
                out_lines.extend(section_replacements[sec.start_line])
            else:
                out_lines.extend(sec.lines)
            cursor = sec.end_line
        if cursor < len(lines):
            out_lines.extend(lines[cursor:])

        # Append main Skeleton Merge block (including [Constants]/[Present] if absent)
        append_block = self._build_append_block(
            config=config,
            active_parts=active_parts,
            skinned_parts=skinned_parts,
            synthetic_capture_parts=synthetic_capture_parts,
            need_constants=(const_sec is None),
            need_present=(present_sec is None),
        )
        if out_lines and out_lines[-1].strip() != "":
            out_lines.append("")
        out_lines.extend(append_block)

        write_ini_text(ini_file, "\n".join(out_lines) + "\n")

        part_summary = ", ".join(
            f"{p.name}({p.bone_offset}~{p.bone_offset + p.bone_count - 1})"
            for p in active_parts
        )
        return (
            f"ZZMI 스켈레톤 병합 주입 완료 ({len(active_parts)}개 파츠, 총 {config.total_bones}본): "
            f"{part_summary}"
        )

    def uninject(self, ini_path: str | Path) -> str:
        ini_file = Path(ini_path)
        if not ini_file.is_file():
            raise FileNotFoundError(f"INI 파일을 찾을 수 없습니다: {ini_file}")

        raw_text = read_ini_text(ini_file)
        clean_text = strip_injected_markers(raw_text)
        write_ini_text(ini_file, clean_text)
        return f"스켈레톤 병합 주입 블록을 제거하고 원본 INI로 복원했습니다: {ini_file.name}"

    def _build_constants_lines(
        self,
        active_parts: List[PartConfig],
        skinned_parts: List[PartConfig],
    ) -> List[str]:
        out = [
            "; >>> SKELETON_MERGE_CONSTANTS_BEGIN",
            "global $sm_merged = 0",
            "global $sm_dispatch = 0",
            "global $sm_reset_pending = 1",
        ]
        for p in skinned_parts:
            out.append(f"global $sm_skinned_{p.safe_id.lower()} = 0")
        for p in active_parts:
            out.append(f"global $sm_captured_{p.safe_id.lower()} = 0")
        out.append("; <<< SKELETON_MERGE_CONSTANTS_END")
        return out

    def _transform_blend_section(
        self,
        sec: IniSection,
        part: PartConfig,
        active_parts: List[PartConfig],
        skinned_parts: List[PartConfig],
    ) -> List[str]:
        out: List[str] = []
        in_draw1 = False
        injected_capture = False

        cap_var = f"$sm_captured_{part.safe_id.lower()}"
        capture_lines = [
            f"\t{INLINE_BEGIN}",
            "\tif $sm_reset_pending",
            "\t\t$sm_merged = 0",
        ]
        for sp in skinned_parts:
            capture_lines.append(f"\t\t$sm_skinned_{sp.safe_id.lower()} = 0")
        for ap in active_parts:
            capture_lines.append(f"\t\t$sm_captured_{ap.safe_id.lower()} = 0")
        capture_lines.extend([
            "\t\t$sm_reset_pending = 0",
            "\tendif",
            f"\tif !{cap_var}",
            f"\t\tResourceSkelMergeVST_{part.safe_id} = copy vs-t0",
            f"\t\t{cap_var} = 1",
            "\tendif",
            f"\t{INLINE_END}",
        ])

        for line in sec.lines:
            if ELIF_DRAW1_RE.match(line):
                in_draw1 = True
                out.append(line)
                continue

            if in_draw1:
                if ENDIF_RE.match(line) or ELIF_ELSE_RE.match(line):
                    if not injected_capture:
                        out.extend(capture_lines)
                        injected_capture = True
                    in_draw1 = False
                    out.append(line)
                    continue

                # Comment out native vb0 and Draw inside DRAW_TYPE == 1
                m_vb0 = VB0_RE.match(line)
                if m_vb0:
                    indent = m_vb0.group(1)
                    out.append(f"{indent}{INLINE_ORIG_PREFIX}{line.lstrip()}")
                    continue
                m_draw = DRAW_RE.match(line)
                if m_draw:
                    indent = m_draw.group(1)
                    out.append(f"{indent}{INLINE_ORIG_PREFIX}{line.lstrip()}")
                    if not injected_capture:
                        out.extend(capture_lines)
                        injected_capture = True
                    continue

            out.append(line)

        if not injected_capture:
            # Fallback if DRAW_TYPE == 1 block was absent
            out.append(INLINE_BEGIN)
            out.append("if DRAW_TYPE == 1")
            for cl in capture_lines:
                if INLINE_BEGIN in cl or INLINE_END in cl:
                    continue
                out.append(cl)
            out.append("endif")
            out.append(INLINE_END)

        return out

    def _transform_ib_section(self, sec: IniSection, part: PartConfig) -> List[str]:
        out: List[str] = []
        inserted = False
        skin_call = f"run = CommandListSkelMergeSkin_{part.safe_id}"

        for line in sec.lines:
            if not inserted and DRAWINDEXED_RE.match(line):
                indent = DRAWINDEXED_RE.match(line).group(1)
                out.append(f"{indent}{INLINE_BEGIN}")
                out.append(f"{indent}{skin_call}")
                out.append(f"{indent}{INLINE_END}")
                inserted = True
            out.append(line)

        if not inserted:
            # If no drawindexed line found, insert right after `ib = ...`
            out2: List[str] = []
            for line in out:
                out2.append(line)
                if not inserted and IB_ASSIGN_RE.match(line):
                    indent = IB_ASSIGN_RE.match(line).group(1)
                    out2.append(f"{indent}{INLINE_BEGIN}")
                    out2.append(f"{indent}{skin_call}")
                    out2.append(f"{indent}{INLINE_END}")
                    inserted = True
            out = out2

        return out

    def _transform_empty_ib_section(self, sec: IniSection) -> List[str]:
        """Inject `handling = skip` into a 0-vertex part's IB override so vanilla mesh is hidden."""
        if (sec.get_value("handling") or "").strip().lower() == "skip":
            return list(sec.lines)

        insert_after = 0
        for idx, line in enumerate(sec.lines):
            low = line.strip().lower()
            if low.startswith(("hash", "match_first_index", "match_index_count", "match_priority")):
                insert_after = idx

        out: List[str] = []
        for idx, line in enumerate(sec.lines):
            out.append(line)
            if idx == insert_after:
                out.append(INLINE_BEGIN)
                out.append("handling = skip")
                out.append(INLINE_END)
        return out

    def _ensure_r32_float(self, sec: IniSection) -> List[str]:
        existing_fmt = sec.get_value("format")
        if existing_fmt and existing_fmt.upper() == "R32_FLOAT":
            return list(sec.lines)

        out: List[str] = []
        inserted = False
        for line in sec.lines:
            out.append(line)
            if not inserted and line.strip().lower().startswith("stride"):
                out.append(INLINE_BEGIN)
                out.append("format = R32_FLOAT")
                out.append(INLINE_END)
                inserted = True
        if not inserted:
            out.append(INLINE_BEGIN)
            out.append("format = R32_FLOAT")
            out.append(INLINE_END)
        return out

    def _build_append_block(
        self,
        config: MergeConfig,
        active_parts: List[PartConfig],
        skinned_parts: List[PartConfig],
        synthetic_capture_parts: List[PartConfig],
        need_constants: bool,
        need_present: bool,
    ) -> List[str]:
        total_rows = config.total_rows
        base_part = active_parts[0]
        skinned_ids = {p.safe_id for p in skinned_parts}

        lines: List[str] = [
            "; >>> SKELETON_MERGE_BLOCK_BEGIN",
            config.to_meta_line(),
            "",
        ]

        if need_constants:
            lines.append("[Constants]")
            lines.append("global $sm_merged = 0")
            lines.append("global $sm_dispatch = 0")
            lines.append("global $sm_reset_pending = 1")
            for p in skinned_parts:
                lines.append(f"global $sm_skinned_{p.safe_id.lower()} = 0")
            for p in active_parts:
                lines.append(f"global $sm_captured_{p.safe_id.lower()} = 0")
            lines.append("")

        if need_present:
            lines.append("[Present]")
            lines.append("post $sm_reset_pending = 1")
            lines.append("")

        # Capture-only overrides for empty parts omitted by XXMI Tools (e.g. 100% body in Lower)
        for part in synthetic_capture_parts:
            cap_var = f"$sm_captured_{part.safe_id.lower()}"
            lines.extend([
                f"[TextureOverrideSkelMergeCapture_{part.safe_id}]",
                f"hash = {part.blend_hash}",
                "if DRAW_TYPE == 1",
                "\tif $sm_reset_pending",
                "\t\t$sm_merged = 0",
            ])
            for sp in skinned_parts:
                lines.append(f"\t\t$sm_skinned_{sp.safe_id.lower()} = 0")
            for ap in active_parts:
                lines.append(f"\t\t$sm_captured_{ap.safe_id.lower()} = 0")
            lines.extend([
                "\t\t$sm_reset_pending = 0",
                "\tendif",
                f"\tif !{cap_var}",
                f"\t\tResourceSkelMergeVST_{part.safe_id} = copy vs-t0",
                f"\t\t{cap_var} = 1",
                "\tendif",
                "endif",
                "",
            ])

        # [CommandListSkelMergeBones] — Single dispatch, zero IniParams!
        skinned_secondary_parts = [p for p in active_parts[1:] if p.safe_id in skinned_ids]
        lines.extend([
            "[CommandListSkelMergeBones]",
            "if !$sm_merged",
        ])
        for t_idx, part in enumerate(active_parts):
            lines.append(f"\tcs-t{t_idx} = ref ResourceSkelMergeVST_{part.safe_id}")
        lines.append("\tcs-u0 = ref ResourceSkelMergeBase")
        for u_idx, part in enumerate(skinned_secondary_parts, start=1):
            lines.append(f"\tcs-u{u_idx} = ref ResourceSkelMergeFrame_{part.safe_id}")
        lines.extend([
            f"\t$sm_dispatch = ({total_rows} + 63) // 64",
            "\trun = CustomShaderSkelMergeBones",
            "\tcs-u0 = null",
        ])
        for u_idx in range(1, len(skinned_secondary_parts) + 1):
            lines.append(f"\tcs-u{u_idx} = null")
        for t_idx in range(len(active_parts)):
            lines.append(f"\tcs-t{t_idx} = null")
        lines.extend([
            "\t$sm_merged = 1",
            "endif",
            "",
        ])

        # Per-part skinning CommandLists (only for parts that actually render vertices)
        for idx, part in enumerate(active_parts):
            if part.safe_id not in skinned_ids:
                continue
            bone_buf = "ResourceSkelMergeBase" if idx == 0 else f"ResourceSkelMergeFrame_{part.safe_id}"
            flag_var = f"$sm_skinned_{part.safe_id.lower()}"
            lines.extend([
                f"[CommandListSkelMergeSkin_{part.safe_id}]",
                "run = CommandListSkelMergeBones",
                f"if $sm_merged && !{flag_var}",
                f"\tcs-t0 = ref {bone_buf}",
                f"\tcs-t1 = ref {part.position_resource}",
                f"\tcs-t2 = ref {part.blend_resource}",
                "\tcs-t120 = IniParams",
                "\tvb0 = null",
                "\tvb3 = null",
                f"\tcs-u0 = ref ResourceSkelMergeOutput_{part.safe_id}",
                "\tlocal $sm_old_x0 = x0",
                f"\tx0 = {part.vertex_count}",
                f"\t$sm_dispatch = ({part.vertex_count} + 63) // 64",
                "\trun = CustomShaderSkelMergeSkin",
                "\tx0 = $sm_old_x0",
                "\tcs-u0 = null",
                "\tcs-t0 = null",
                "\tcs-t1 = null",
                "\tcs-t2 = null",
                f"\t{flag_var} = 1",
                "endif",
                f"vb0 = ref ResourceSkelMergeOutput_{part.safe_id}",
                f"vb3 = ref ResourceSkelMergeOutput_{part.safe_id}",
                "",
            ])

        # CustomShaders
        lines.extend([
            "[CustomShaderSkelMergeBones]",
            f"cs = .\\{SHADER_DIR_NAME}\\{MERGE_BONES_FILENAME}",
            "dispatch = $sm_dispatch, 1, 1",
            "",
            "[CustomShaderSkelMergeSkin]",
            f"cs = .\\{SHADER_DIR_NAME}\\{SKINNING_FILENAME}",
            "dispatch = $sm_dispatch, 1, 1",
            "",
        ])

        # Capture resources (all active parts)
        for part in active_parts:
            lines.append(f"[ResourceSkelMergeVST_{part.safe_id}]")
            lines.append("")

        # Merged skeleton buffers
        merged_byte_width = total_rows * 16
        lines.extend([
            "[ResourceSkelMergeBase]",
            "type = Buffer",
            "stride = 16",
            "format = R32G32B32A32_FLOAT",
            f"byte_width = {merged_byte_width}",
            "bind_flags = shader_resource unordered_access",
            "",
        ])
        for part in active_parts[1:]:
            if part.safe_id not in skinned_ids:
                continue
            lines.extend([
                f"[ResourceSkelMergeFrame_{part.safe_id}]",
                "type = Buffer",
                "stride = 16",
                "format = R32G32B32A32_FLOAT",
                f"byte_width = {merged_byte_width}",
                "bind_flags = shader_resource unordered_access",
                "",
            ])

        # Output vertex buffers (skinned parts only)
        for part in skinned_parts:
            out_byte_width = part.vertex_count * 40
            lines.extend([
                f"[ResourceSkelMergeOutput_{part.safe_id}]",
                "type = Buffer",
                "stride = 40",
                "format = R32_FLOAT",
                f"byte_width = {out_byte_width}",
                "bind_flags = vertex_buffer shader_resource unordered_access",
                "",
            ])

        lines.append("; <<< SKELETON_MERGE_BLOCK_END")
        return lines
