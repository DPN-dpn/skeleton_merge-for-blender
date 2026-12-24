"""Tabbed step-by-step Korean N-Panel UI for Skeleton Merge addon."""

from __future__ import annotations

import os
import bpy
from bpy.types import Panel, UIList

from .operators import FORMAT_LABELS


PANEL_CATEGORY = "스켈레톤 병합"


class SKEL_MERGE_UL_parts(UIList):
    """Compact part list showing explicit bone index mapping (e.g. `0~99 → 47~146`)."""

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.prop(item, "enabled", text="")
        row.label(text=item.name)

        if item.bone_count <= 0:
            range_txt = "본 미설정"
        elif item.bone_offset == 0:
            range_txt = f"0~{item.bone_count - 1} (고정)"
        else:
            end_idx = item.bone_offset + item.bone_count - 1
            range_txt = f"0~{item.bone_count - 1} → {item.bone_offset}~{end_idx}"

        sub = row.row(align=True)
        sub.alignment = "RIGHT"
        sub.label(text=range_txt)


def _draw_step_accordion(layout, props, prop_name: str, title: str, icon: str):
    box = layout.box()
    is_open = getattr(props, prop_name)
    row = box.row(align=True)
    row.prop(
        props,
        prop_name,
        text=title,
        icon="TRIA_DOWN" if is_open else "TRIA_RIGHT",
        emboss=False,
    )
    sub = row.row()
    sub.alignment = "RIGHT"
    sub.label(text="", icon=icon)
    return box if is_open else None


def _draw_part_details(layout, props, sel_part):
    if sel_part is None:
        return
    sub_box = layout.box()
    is_open = props.show_part_details
    hdr = sub_box.row(align=True)
    hdr.prop(
        props,
        "show_part_details",
        text=f"선택 파츠 상세 ({sel_part.name})",
        icon="TRIA_DOWN" if is_open else "TRIA_RIGHT",
        emboss=False,
    )
    if not is_open:
        return

    sub_box.prop(sel_part, "name")
    sub_box.prop(sel_part, "bone_count")
    if props.active_part_index > 0:
        arow = sub_box.row(align=True)
        arow.prop(sel_part, "anchor_base_bone", text="0번 앵커")
        arow.prop(sel_part, "anchor_self_bone", text="현재 앵커")
    if len([p for p in props.parts if p.enabled]) >= 2:
        sub_box.operator("skel_merge.estimate_anchors", text="앵커 본 자동 추정", icon="VIEWZOOM")
    sub_box.prop(sel_part, "blender_col")
    sub_box.prop(sel_part, "blender_obj")
    sub_box.prop(sel_part, "blend_hash")
    sub_box.prop(sel_part, "blend_section")
    sub_box.prop(sel_part, "position_resource")
    sub_box.prop(sel_part, "blend_resource")


def _draw_guide_lines(box, lines):
    col = box.column(align=True)
    col.scale_y = 0.85
    for line in lines:
        col.label(text=line)


def _draw_part_list(layout, props, show_controls=True):
    if props.source_ini_path:
        folder_name = os.path.basename(os.path.normpath(props.source_ini_path))
        fmt_txt = FORMAT_LABELS.get(props.source_format, props.source_format)
        layout.label(text=f"{folder_name} ({fmt_txt})", icon="INFO")

    row = layout.row()
    row.template_list(
        "SKEL_MERGE_UL_parts",
        "",
        props,
        "parts",
        props,
        "active_part_index",
        rows=4 if show_controls else 2,
    )
    if show_controls:
        col = row.column(align=True)
        col.operator("skel_merge.add_part", text="", icon="ADD")
        col.operator("skel_merge.remove_part", text="", icon="REMOVE")
        col.separator()
        op_up = col.operator("skel_merge.move_part", text="", icon="TRIA_UP")
        op_up.direction = "UP"
        op_dn = col.operator("skel_merge.move_part", text="", icon="TRIA_DOWN")
        op_dn.direction = "DOWN"


def _draw_convert_button(layout, sel_part):
    row = layout.row(align=True)
    row.scale_y = 1.2
    if sel_part is not None and sel_part.bone_offset > 0:
        row.operator(
            "skel_merge.convert_to_merged",
            text=f"{sel_part.name} → 병합 본 (+{sel_part.bone_offset})",
            icon="AUTOMERGE_ON",
        )
    else:
        row.enabled = False
        lbl = (
            f"{sel_part.name}: 0~{sel_part.bone_count - 1} 그대로 사용"
            if sel_part is not None and sel_part.bone_count > 0
            else "변환할 파츠를 위 목록에서 선택하세요"
        )
        row.operator("skel_merge.convert_to_merged", text=lbl, icon="AUTOMERGE_ON")


class SKEL_MERGE_PT_main(Panel):
    bl_label = ""
    bl_idname = "SKEL_MERGE_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = PANEL_CATEGORY
    bl_order = 1

    def draw_header(self, context):
        self.layout.label(text="스켈레톤 병합", icon="MOD_ARMATURE")

    def draw(self, context):
        layout = self.layout
        props = context.scene.skel_merge

        # --- Top Mode Tabs ---
        tab_row = layout.row(align=True)
        tab_row.scale_y = 1.25
        tab_row.prop(props, "ui_mode", expand=True)

        active_parts = [p for p in props.parts if p.enabled]
        sel_part = (
            props.parts[props.active_part_index]
            if 0 <= props.active_part_index < len(props.parts)
            else None
        )

        if props.ui_mode == "NEW":
            self._draw_new_tab(layout, props, active_parts, sel_part)
        elif props.ui_mode == "EDIT":
            self._draw_edit_tab(layout, props, active_parts, sel_part)
        else:
            self._draw_unmerge_tab(layout, props, active_parts, sel_part)

    def _draw_new_tab(self, layout, props, active_parts, sel_part):
        # Step 1
        b1 = _draw_step_accordion(layout, props, "show_step1", "1. 합칠 파츠 등록", "OBJECT_DATA")
        if b1 is not None:
            _draw_guide_lines(
                b1,
                [
                    "블렌더에서 합칠 원본 파츠(예: Lower, Upper)를",
                    "선택한 뒤 추가하세요. (또는 에셋/모드 폴더 열기)",
                ],
            )
            row = b1.row(align=True)
            row.scale_y = 1.2
            row.operator("skel_merge.add_from_selected", text="선택 오브젝트 추가", icon="ADD")
            row.operator("skel_merge.select_source_ini", text="폴더 열기", icon="FILE_FOLDER")
            _draw_part_list(b1, props)
            _draw_part_details(b1, props, sel_part)

        # Step 2
        b2 = _draw_step_accordion(layout, props, "show_step2", "2. 블렌더 본 준비", "GROUP_BONE")
        if b2 is not None:
            _draw_guide_lines(
                b2,
                [
                    "• 분리된 모델 합치기: 변환할 파츠 선택 후 아래 버튼 클릭",
                ],
            )
            _draw_convert_button(b2, sel_part)

            b2.separator(factor=0.5)
            _draw_guide_lines(
                b2,
                [
                    "• 외부 전신 모델 이식: 원본 Lower+Upper 선택 후",
                    "  참조 바디 생성 → 외부 모델에 웨이트 전송",
                ],
            )
            row_ref = b2.row(align=True)
            row_ref.scale_y = 1.15
            row_ref.enabled = len(active_parts) >= 2
            row_ref.operator("skel_merge.create_weight_ref", text="웨이트 참조 바디 생성", icon="MOD_DATA_TRANSFER")

        # Step 3
        b3 = _draw_step_accordion(layout, props, "show_step3", "3. 편집 후 모드 주입", "EXPORT")
        if b3 is not None:
            _draw_guide_lines(
                b3,
                [
                    "자유롭게 편집·합치기 후 XXMI Tools로 내보내고",
                    "내보낸 모드 폴더를 선택해 병합 셰이더를 주입하세요.",
                ],
            )
            row_inj = b3.row(align=True)
            row_inj.scale_y = 1.3
            row_inj.enabled = len(active_parts) >= 2
            row_inj.operator("skel_merge.inject_ini", text="내보낸 모드에 주입", icon="MOD_ARMATURE")
            self._draw_inject_options(b3, props)

    def _draw_edit_tab(self, layout, props, active_parts, sel_part):
        # Step 1
        b1 = _draw_step_accordion(layout, props, "show_step1", "1. 기존 병합 모드 불러오기", "FILE_FOLDER")
        if b1 is not None:
            _draw_guide_lines(
                b1,
                [
                    "기존 병합 모드 폴더(또는 역립 폴더)를 열어주세요.",
                    "skeleton_merge.json / A안 / LLMEXT를 자동 인식합니다.",
                ],
            )
            row = b1.row(align=True)
            row.scale_y = 1.2
            row.operator("skel_merge.select_source_ini", text="모드 폴더 열기", icon="FILE_FOLDER")
            if props.source_ini_path:
                row.operator("skel_merge.load_ini", text="", icon="FILE_REFRESH")
            _draw_part_list(b1, props)
            _draw_part_details(b1, props, sel_part)

        # Step 2
        b2 = _draw_step_accordion(layout, props, "show_step2", "2. 블렌더 편집 (선택 사항)", "EDITMODE_HLT")
        if b2 is not None:
            _draw_guide_lines(
                b2,
                [
                    "기존 메쉬는 이미 통합 본 상태이므로 그대로 수정하세요.",
                    "일반 모드 의상(0~99)을 새로 붙일 때만 선택 후 변환:",
                ],
            )
            _draw_convert_button(b2, sel_part)

        # Step 3
        b3 = _draw_step_accordion(layout, props, "show_step3", "3. 내보내기 후 재주입", "EXPORT")
        if b3 is not None:
            _draw_guide_lines(
                b3,
                [
                    "XXMI Tools로 내보낸 뒤 아래 버튼으로 주입하세요.",
                ],
            )
            row_inj = b3.row(align=True)
            row_inj.scale_y = 1.3
            row_inj.enabled = len(active_parts) >= 2
            row_inj.operator("skel_merge.inject_ini", text="내보낸 모드에 주입", icon="MOD_ARMATURE")
            b3.operator("skel_merge.uninject_ini", text="주입 제거 (원본 복원)", icon="LOOP_BACK")
            self._draw_inject_options(b3, props)

    def _draw_unmerge_tab(self, layout, props, active_parts, sel_part):
        # Step 1
        b1 = _draw_step_accordion(layout, props, "show_step1", "1. 병합 모드 정보 불러오기", "FILE_FOLDER")
        if b1 is not None:
            _draw_guide_lines(
                b1,
                [
                    "병합 모드 폴더(또는 역립 폴더)를 열어",
                    "각 파츠의 본 오프셋 정보를 불러오세요.",
                ],
            )
            row = b1.row(align=True)
            row.scale_y = 1.2
            row.operator("skel_merge.select_source_ini", text="모드 폴더 열기", icon="FILE_FOLDER")
            if props.source_ini_path:
                row.operator("skel_merge.load_ini", text="", icon="FILE_REFRESH")
            _draw_part_list(b1, props, show_controls=False)
            _draw_part_details(b1, props, sel_part)

        # Step 2
        b2 = _draw_step_accordion(layout, props, "show_step2", "2. 선택 오브젝트 원본 본 복원", "UNLINKED")
        if b2 is not None:
            _draw_guide_lines(
                b2,
                [
                    "일반 모드로 빼낼 메쉬 오브젝트들을 선택한 뒤 실행하세요.",
                    "• 단일 파츠: 컬렉션 유지, 본 번호만 원본(0~N)으로 복원",
                    "• 혼합 메쉬: 자동 분리 체크 시 파츠별 분할 + 경계면 정리",
                ],
            )
            b2.prop(props, "unmerge_split_mixed")
            row_u = b2.row(align=True)
            row_u.scale_y = 1.3
            row_u.enabled = len(active_parts) >= 2
            row_u.operator("skel_merge.unmerge_blender_bones", text="병합 본 → 원본 본 복원", icon="UNLINKED")

        # Step 3
        b3 = _draw_step_accordion(layout, props, "show_step3", "3. 일반 모드로 내보내기", "CHECKMARK")
        if b3 is not None:
            _draw_guide_lines(
                b3,
                [
                    "복원이 끝난 메쉬는 별도 주입 없이",
                    "XXMI Tools로 바로 일반 모드로 내보내시면 됩니다.",
                ],
            )

    def _draw_inject_options(self, layout, props):
        opt_box = layout.box()
        opt_row = opt_box.row(align=True)
        opt_row.prop(
            props,
            "show_advanced",
            text="주입 설정",
            icon="TRIA_DOWN" if props.show_advanced else "TRIA_RIGHT",
            emboss=False,
        )

        if not props.show_advanced:
            return

        opt_box.prop(props, "game")
        opt_box.prop(props, "create_backup")


classes = (
    SKEL_MERGE_UL_parts,
    SKEL_MERGE_PT_main,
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
