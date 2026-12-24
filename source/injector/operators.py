"""Compact Blender operators for Skeleton Merge."""

from __future__ import annotations

import os
import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy.types import Operator

from ..core.bone_ops import (
    _estimate_anchor_from_shared_verts,
    auto_estimate_anchor_from_objects,
    auto_unmerge_object_bones,
    create_merged_weight_reference,
    detect_object_bone_count,
    merge_part_object_bones,
)
from ..properties import _recompute_scene_offsets
from ..utils import (
    auto_match_blender_collection,
    auto_match_blender_object,
    collect_part_meshes,
)
from .base import get_adapter
from .ini_parser import resolve_ini_path
from .loader import load_merge_config_from_ini

# Ensure ZZMI adapter is registered
from . import zzmi as _zzmi  # noqa: F401


FORMAT_LABELS = {
    "EVBH_JSON": "skeleton_merge.json",
    "SM_A": "자체 병합 INI",
    "LLMEXT_B": "외부 병합 INI (LLMEXT)",
    "STANDARD": "일반 XXMI INI",
    "HASH_JSON": "에셋 덤프 (hash.json)",
}


def _load_mod_into_scene(operator: Operator, context, mod_path: str):
    cleaned = os.path.normpath(mod_path) if mod_path else ""
    if not cleaned or not os.path.exists(cleaned):
        operator.report({"ERROR"}, f"유효한 모드 폴더를 선택해 주세요: {mod_path}")
        return {"CANCELLED"}

    props = context.scene.skel_merge
    try:
        cfg = load_merge_config_from_ini(cleaned)
    except Exception as e:
        operator.report({"ERROR"}, f"모드 분석 실패: {e}")
        return {"CANCELLED"}

    if not cfg.parts:
        operator.report({"WARNING"}, "모드에서 Blend 파츠를 찾지 못했습니다.")
        return {"CANCELLED"}

    props.source_ini_path = cleaned if os.path.isdir(cleaned) else os.path.dirname(cleaned)
    props.load_from_merge_config(cfg, scene=context.scene)

    # Best-effort auto-match for anchor estimation / bone count fallback
    for item in props.parts:
        if item.blender_col is None:
            matched_col = auto_match_blender_collection(item.name)
            if matched_col is not None:
                item.blender_col = matched_col
        if item.blender_col is None and item.blender_obj is None:
            matched = auto_match_blender_object(item.name)
            if matched is not None:
                item.blender_obj = matched
        if item.bone_count <= 0:
            meshes = collect_part_meshes(item)
            if meshes:
                item.bone_count = max(detect_object_bone_count(m) for m in meshes)

    _recompute_scene_offsets(context.scene)

    fmt_label = FORMAT_LABELS.get(cfg.source_format, cfg.source_format)
    operator.report({"INFO"}, f"[{fmt_label}] {len(cfg.parts)}개 파츠 불러옴")
    return {"FINISHED"}


class SKEL_MERGE_OT_select_source_ini(Operator):
    bl_idname = "skel_merge.select_source_ini"
    bl_label = "모드 폴더 열기"
    bl_description = "모드 폴더를 선택하면 skeleton_merge.json 및 .ini를 자동으로 읽어옵니다"

    directory: StringProperty(name="모드 폴더", subtype="DIR_PATH", default="")
    filter_folder: BoolProperty(default=True, options={"HIDDEN"})

    def invoke(self, context, event):
        props = context.scene.skel_merge
        if props.source_ini_path and os.path.isdir(props.source_ini_path):
            self.directory = props.source_ini_path
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        return _load_mod_into_scene(self, context, self.directory)


class SKEL_MERGE_OT_load_ini(Operator):
    bl_idname = "skel_merge.load_ini"
    bl_label = "모드 폴더 다시 불러오기"
    bl_description = "현재 모드 폴더의 설정을 다시 불러옵니다"

    def execute(self, context):
        props = context.scene.skel_merge
        raw_path = props.source_ini_path.strip()
        if not raw_path:
            self.report({"ERROR"}, "모드 폴더를 먼저 선택해 주세요.")
            return {"CANCELLED"}
        return _load_mod_into_scene(self, context, bpy.path.abspath(raw_path))


class SKEL_MERGE_OT_convert_to_merged(Operator):
    bl_idname = "skel_merge.convert_to_merged"
    bl_label = "선택 오브젝트 → 병합 본 변환"
    bl_description = "현재 선택한 메쉬 오브젝트들의 버텍스 그룹을 목록에서 고른 파츠의 병합 본 번호(+오프셋)로 변환합니다"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.skel_merge
        _recompute_scene_offsets(context.scene)

        if not (0 <= props.active_part_index < len(props.parts)):
            self.report({"WARNING"}, "변환할 파츠를 목록에서 먼저 선택해 주세요.")
            return {"CANCELLED"}

        part = props.parts[props.active_part_index]
        if part.bone_offset <= 0:
            self.report({"INFO"}, f"'{part.name}'은(는) 0~{part.bone_count - 1} 그대로 사용하므로 변환이 필요 없습니다.")
            return {"CANCELLED"}

        selected = [o for o in context.selected_objects if o.type == "MESH"]
        if not selected:
            self.report({"WARNING"}, "병합 본으로 변환할 메쉬 오브젝트를 먼저 선택해 주세요.")
            return {"CANCELLED"}

        converted_objs = 0
        total_groups = 0
        skipped_already = 0
        for obj in selected:
            n = merge_part_object_bones(obj, part.bone_offset, part.bone_count)
            if n > 0:
                converted_objs += 1
                total_groups += n
            else:
                skipped_already += 1

        extra = f" (이미 병합된 {skipped_already}개 건너뜀)" if skipped_already else ""
        self.report(
            {"INFO"},
            f"'{part.name}' (+{part.bone_offset}) 적용 완료: 메쉬 {converted_objs}개, 그룹 {total_groups}개 변환{extra}",
        )
        return {"FINISHED"}


class SKEL_MERGE_OT_unmerge_blender_bones(Operator):
    bl_idname = "skel_merge.unmerge_blender_bones"
    bl_label = "선택 오브젝트 → 원본 본 복원"
    bl_description = "선택한 메쉬 오브젝트의 병합 본 번호를 각 파츠의 원본 본 번호(0~N-1)로 되돌립니다"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.skel_merge
        active_items = [it for it in props.parts if it.enabled]
        if len(active_items) < 2:
            self.report({"WARNING"}, "최소 2개 이상의 활성 파츠가 필요합니다.")
            return {"CANCELLED"}

        selected = [o for o in context.selected_objects if o.type == "MESH"]
        if not selected:
            self.report({"WARNING"}, "원본 본으로 복원할 메쉬 오브젝트를 먼저 선택해 주세요.")
            return {"CANCELLED"}

        # Auto-fill missing anchor_base_bone / anchor_self_bone from shared seam vertices
        # (e.g. skeleton_merge.json only stores anchor_bone without anchor_base_bone)
        base_item = active_items[0]
        anchor_notes = []
        for item in active_items[1:]:
            base_invalid = (
                item.anchor_base_bone == 0
                or (base_item.bone_count > 0 and item.anchor_base_bone >= base_item.bone_count)
            )
            self_invalid = (
                (item.anchor_base_bone == 0 and item.anchor_self_bone == 0)
                or (item.bone_count > 0 and item.anchor_self_bone >= item.bone_count)
            )
            if base_invalid or self_invalid:
                shared = _estimate_anchor_from_shared_verts(
                    selected,
                    base_bone_count=base_item.bone_count,
                    part_bone_offset=item.bone_offset,
                    part_bone_count=item.bone_count,
                )
                if shared is not None:
                    if base_invalid:
                        item.anchor_base_bone = shared[0]
                    if self_invalid:
                        item.anchor_self_bone = shared[1]
                    anchor_notes.append(f"{item.name}({item.anchor_base_bone}↔{item.anchor_self_bone})")

        cfg = props.to_merge_config()
        active_cfgs = cfg.active_parts
        split_mixed = bool(props.unmerge_split_mixed)

        restored_objs = 0
        split_objs = 0
        total_groups = 0
        mixed_names = []
        created_objs = []

        for obj in list(selected):
            status, dom_part, remapped, foreign_cnt, split_results = auto_unmerge_object_bones(
                obj,
                active_cfgs,
                select_foreign_verts=True,
                split_mixed=split_mixed,
            )
            if status == "unmerged":
                restored_objs += 1
                total_groups += remapped
            elif status == "split" and split_results:
                src_cols = list(obj.users_collection) or [context.scene.collection]
                bpy.data.objects.remove(obj, do_unlink=True)
                for new_obj, part_cfg, _r in split_results:
                    part_name = (part_cfg.name or "").strip()
                    if part_name:
                        new_obj.name = part_name
                        new_obj.data.name = part_name
                    for col in src_cols:
                        col.objects.link(new_obj)
                    created_objs.append(new_obj)
                split_objs += 1
                total_groups += remapped
            elif status == "mixed" and dom_part is not None:
                mixed_names.append(f"{obj.name}({foreign_cnt}v)")

        if created_objs:
            for o in list(context.selected_objects):
                o.select_set(False)
            for new_obj in created_objs:
                new_obj.select_set(True)
            context.view_layer.objects.active = created_objs[0]

        anchor_txt = f" [앵커 자동보정: {', '.join(anchor_notes)}]" if anchor_notes else ""
        if mixed_names:
            self.report(
                {"WARNING"},
                f"메쉬 {restored_objs}개 원본 복원(그룹 {total_groups}개). "
                f"상·하체 혼합 메쉬 {len(mixed_names)}개는 유지(타 파츠 버텍스 선택됨): "
                + ", ".join(mixed_names[:4])
                + anchor_txt,
            )
        elif split_objs > 0:
            self.report(
                {"INFO"},
                f"혼합 메쉬 {split_objs}개 자동 분리({len(created_objs)}개 생성) + "
                f"단일 메쉬 {restored_objs}개 원본 본 복원 완료 (그룹 {total_groups}개 변환){anchor_txt}",
            )
        else:
            self.report(
                {"INFO"},
                f"메쉬 {restored_objs}개 원본 본 복원 완료 (그룹 {total_groups}개 변환){anchor_txt}",
            )
        return {"FINISHED"}


class SKEL_MERGE_OT_create_weight_ref(Operator):
    bl_idname = "skel_merge.create_weight_ref"
    bl_label = "웨이트 참조 바디 생성"
    bl_description = "선택한 하체·상체 메쉬들을 원본 유지한 채 복제·통합 본(0~N) 변환 후 1개 오브젝트로 합쳐 웨이트 전송 소스를 만듭니다"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = context.scene.skel_merge
        cfg = props.to_merge_config()
        active_cfgs = cfg.active_parts
        if len(active_cfgs) < 2:
            self.report({"WARNING"}, "최소 2개 이상의 활성 파츠가 필요합니다.")
            return {"CANCELLED"}

        selected = [o for o in context.selected_objects if o.type == "MESH"]
        if not selected:
            self.report({"WARNING"}, "웨이트 참조 바디로 합칠 하체·상체 메쉬들을 먼저 선택해 주세요.")
            return {"CANCELLED"}

        ref_name = f"{active_cfgs[0].name}_MergedWeightRef"
        ref_obj = create_merged_weight_reference(context, selected, active_cfgs, ref_name=ref_name)
        if ref_obj is None:
            self.report({"ERROR"}, "참조 바디 생성에 실패했습니다.")
            return {"CANCELLED"}

        self.report(
            {"INFO"},
            f"통합 웨이트 참조 바디 생성 완료: '{ref_obj.name}' (총 0~{cfg.total_bones - 1}본, Data Transfer 소스로 사용하세요)",
        )
        return {"FINISHED"}


class SKEL_MERGE_OT_inject_ini(Operator):
    bl_idname = "skel_merge.inject_ini"
    bl_label = "내보낸 모드에 주입"
    bl_description = "XXMI Tools로 내보낸 모드 폴더를 선택하면 SkeletonMerge/ 셰이더와 INI 로직을 즉시 주입합니다"

    directory: StringProperty(name="내보낸 모드 폴더", subtype="DIR_PATH", default="")
    filter_folder: BoolProperty(default=True, options={"HIDDEN"})

    def invoke(self, context, event):
        props = context.scene.skel_merge
        cur = props.target_ini_path or props.source_ini_path
        if cur and os.path.isdir(cur):
            self.directory = cur
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        props = context.scene.skel_merge
        folder = os.path.normpath(self.directory) if self.directory else ""
        if not folder or not os.path.isdir(folder):
            self.report({"ERROR"}, "유효한 모드 폴더를 선택해 주세요.")
            return {"CANCELLED"}

        resolved = resolve_ini_path(folder)
        if resolved is None:
            self.report({"ERROR"}, f"폴더에서 .ini 파일을 찾을 수 없습니다: {folder}")
            return {"CANCELLED"}

        # Auto-estimate anchors if missing (either both 0, or base anchor out-of-range / missing)
        active_items = [it for it in props.parts if it.enabled]
        if len(active_items) >= 2:
            base_item = active_items[0]
            base_meshes = collect_part_meshes(base_item)
            if base_meshes:
                for item in active_items[1:]:
                    base_invalid = (
                        item.anchor_base_bone == 0
                        or (base_item.bone_count > 0 and item.anchor_base_bone >= base_item.bone_count)
                    )
                    self_invalid = (
                        (item.anchor_base_bone == 0 and item.anchor_self_bone == 0)
                        or (item.bone_count > 0 and item.anchor_self_bone >= item.bone_count)
                    )
                    if base_invalid or self_invalid:
                        part_meshes = collect_part_meshes(item)
                        if part_meshes or base_meshes:
                            b_bone, p_bone, method = auto_estimate_anchor_from_objects(
                                base_meshes,
                                part_meshes,
                                base_bone_count=base_item.bone_count or None,
                                part_bone_count=item.bone_count or None,
                                part_bone_offset=item.bone_offset,
                            )
                            if part_meshes or method == "shared_vert":
                                if base_invalid:
                                    item.anchor_base_bone = b_bone
                                if self_invalid:
                                    item.anchor_self_bone = p_bone

        cfg = props.to_merge_config()
        try:
            adapter = get_adapter(props.game)
            msg = adapter.inject(str(resolved), cfg, create_backup=props.create_backup)
        except Exception as e:
            self.report({"ERROR"}, f"주입 실패: {e}")
            return {"CANCELLED"}

        props.target_ini_path = folder
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class SKEL_MERGE_OT_uninject_ini(Operator):
    bl_idname = "skel_merge.uninject_ini"
    bl_label = "주입 제거 (원본 복원)"
    bl_description = "주입된 모드 폴더를 선택해 스켈레톤 병합 블록을 제거하고 원본 INI로 복원합니다"

    directory: StringProperty(name="복원할 모드 폴더", subtype="DIR_PATH", default="")
    filter_folder: BoolProperty(default=True, options={"HIDDEN"})

    def invoke(self, context, event):
        props = context.scene.skel_merge
        cur = props.target_ini_path or props.source_ini_path
        if cur and os.path.isdir(cur):
            self.directory = cur
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        props = context.scene.skel_merge
        folder = os.path.normpath(self.directory) if self.directory else ""
        if not folder or not os.path.isdir(folder):
            self.report({"ERROR"}, "유효한 모드 폴더를 선택해 주세요.")
            return {"CANCELLED"}

        resolved = resolve_ini_path(folder)
        if resolved is None:
            self.report({"ERROR"}, f"폴더에서 .ini 파일을 찾을 수 없습니다: {folder}")
            return {"CANCELLED"}

        try:
            adapter = get_adapter(props.game)
            msg = adapter.uninject(str(resolved))
        except Exception as e:
            self.report({"ERROR"}, f"복원 실패: {e}")
            return {"CANCELLED"}

        self.report({"INFO"}, msg)
        return {"FINISHED"}


# --- Advanced Part Management Operators ---

class SKEL_MERGE_OT_add_part(Operator):
    bl_idname = "skel_merge.add_part"
    bl_label = "파츠 추가"
    bl_description = "병합 파츠 목록에 새 항목을 추가합니다"

    def execute(self, context):
        props = context.scene.skel_merge
        item = props.parts.add()
        item.name = f"Part{len(props.parts)}"
        props.active_part_index = len(props.parts) - 1
        _recompute_scene_offsets(context.scene)
        return {"FINISHED"}


def _clean_part_name_from_object(obj_name: str) -> str:
    """Normalize XXMI mesh names like `DracaeneLowerA` or `LowerA.001` -> `DracaeneLower` / `Lower`."""
    import re
    name = re.sub(r"\.\d+$", "", (obj_name or "").strip())
    # Strip single trailing uppercase sub-part letter (A/B/C/D) after a lowercase letter
    name = re.sub(r"(?<=[a-z])[A-D]$", "", name)
    return name or obj_name


class SKEL_MERGE_OT_add_from_selected(Operator):
    bl_idname = "skel_merge.add_from_selected"
    bl_label = "선택 오브젝트 추가"
    bl_description = "선택한 메쉬 오브젝트들을 기준으로 파츠 목록에 추가하고 본 개수를 자동 감지합니다 (폴더 열기 없이 바로 시작)"

    def execute(self, context):
        props = context.scene.skel_merge
        selected = [o for o in context.selected_objects if o.type == "MESH"]
        if not selected:
            self.report({"WARNING"}, "파츠로 추가할 메쉬 오브젝트를 먼저 선택해 주세요.")
            return {"CANCELLED"}

        existing_by_name = {it.name.lower(): it for it in props.parts}
        added = 0
        for obj in selected:
            part_name = _clean_part_name_from_object(obj.name)
            cnt = detect_object_bone_count(obj)
            existing = existing_by_name.get(part_name.lower())
            if existing is not None:
                if cnt > existing.bone_count:
                    existing.bone_count = cnt
                if existing.blender_obj is None:
                    existing.blender_obj = obj
                continue
            item = props.parts.add()
            item.name = part_name
            item.blender_obj = obj
            item.bone_count = cnt
            existing_by_name[part_name.lower()] = item
            added += 1

        _recompute_scene_offsets(context.scene)
        if added:
            props.active_part_index = min(1, len(props.parts) - 1) if len(props.parts) >= 2 else 0
            self.report({"INFO"}, f"선택 오브젝트에서 파츠 {added}개를 추가했습니다.")
        else:
            self.report({"INFO"}, "선택한 오브젝트에 해당하는 파츠가 이미 목록에 있습니다 (본 개수 갱신됨).")
        return {"FINISHED"}


class SKEL_MERGE_OT_remove_part(Operator):
    bl_idname = "skel_merge.remove_part"
    bl_label = "파츠 삭제"
    bl_description = "선택된 파츠를 목록에서 제거합니다"

    def execute(self, context):
        props = context.scene.skel_merge
        idx = props.active_part_index
        if 0 <= idx < len(props.parts):
            props.parts.remove(idx)
            props.active_part_index = max(0, min(idx, len(props.parts) - 1))
            _recompute_scene_offsets(context.scene)
        return {"FINISHED"}


class SKEL_MERGE_OT_move_part(Operator):
    bl_idname = "skel_merge.move_part"
    bl_label = "파츠 순서 이동"
    bl_description = "파츠 순서를 변경합니다 (맨 위 파츠가 0~N 고정)"

    direction: EnumProperty(items=[("UP", "위로", ""), ("DOWN", "아래로", "")], default="UP")

    def execute(self, context):
        props = context.scene.skel_merge
        idx = props.active_part_index
        new_idx = idx - 1 if self.direction == "UP" else idx + 1
        if 0 <= idx < len(props.parts) and 0 <= new_idx < len(props.parts):
            props.parts.move(idx, new_idx)
            props.active_part_index = new_idx
            _recompute_scene_offsets(context.scene)
        return {"FINISHED"}


class SKEL_MERGE_OT_estimate_anchors(Operator):
    bl_idname = "skel_merge.estimate_anchors"
    bl_label = "앵커 본 자동 추정"
    bl_description = "연결된 메쉬들의 경계면을 비교해 좌표계 정렬용 공통 앵커 본을 자동 추정합니다"

    def execute(self, context):
        props = context.scene.skel_merge
        active_items = [it for it in props.parts if it.enabled]
        if len(active_items) < 2:
            self.report({"WARNING"}, "최소 2개 이상의 활성 파츠가 필요합니다.")
            return {"CANCELLED"}

        base_item = active_items[0]
        base_meshes = collect_part_meshes(base_item)
        if not base_meshes:
            self.report({"ERROR"}, f"'{base_item.name}'에 메쉬/컬렉션이 연결되어 있지 않습니다.")
            return {"CANCELLED"}

        results = []
        for item in active_items[1:]:
            part_meshes = collect_part_meshes(item)
            if not part_meshes:
                # Even if this part has no separate mesh (e.g. merged into base part),
                # shared seam vertices inside base_meshes can still yield the exact anchor pair!
                shared = _estimate_anchor_from_shared_verts(
                    base_meshes,
                    base_bone_count=base_item.bone_count,
                    part_bone_offset=item.bone_offset,
                    part_bone_count=item.bone_count,
                )
                if shared is not None:
                    item.anchor_base_bone = shared[0]
                    item.anchor_self_bone = shared[1]
                    results.append(f"{item.name}({shared[0]}↔{shared[1]}, shared_vert)")
                else:
                    results.append(f"{item.name}: 미연결")
                continue
            b_bone, p_bone, method = auto_estimate_anchor_from_objects(
                base_meshes,
                part_meshes,
                base_bone_count=base_item.bone_count or None,
                part_bone_count=item.bone_count or None,
                part_bone_offset=item.bone_offset,
            )
            item.anchor_base_bone = b_bone
            item.anchor_self_bone = p_bone
            results.append(f"{item.name}({b_bone}↔{p_bone}, {method})")

        self.report({"INFO"}, "앵커 본 추정 완료: " + ", ".join(results))
        return {"FINISHED"}


classes = (
    SKEL_MERGE_OT_select_source_ini,
    SKEL_MERGE_OT_load_ini,
    SKEL_MERGE_OT_convert_to_merged,
    SKEL_MERGE_OT_unmerge_blender_bones,
    SKEL_MERGE_OT_create_weight_ref,
    SKEL_MERGE_OT_inject_ini,
    SKEL_MERGE_OT_uninject_ini,
    SKEL_MERGE_OT_add_part,
    SKEL_MERGE_OT_add_from_selected,
    SKEL_MERGE_OT_remove_part,
    SKEL_MERGE_OT_move_part,
    SKEL_MERGE_OT_estimate_anchors,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass
