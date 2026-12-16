"""Updater N-Panel for Skeleton Merge addon."""

from __future__ import annotations

import bpy
from bpy.types import Panel

from ..injector.panel import PANEL_CATEGORY
from ..utils import draw_help_button


class SKEL_MERGE_PT_updater(Panel):
    bl_label = ""
    bl_idname = "SKEL_MERGE_PT_updater"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = PANEL_CATEGORY
    bl_order = 9
    bl_options = {"DEFAULT_CLOSED"}

    def draw_header(self, context):
        self.layout.label(text="업데이트", icon="FILE_REFRESH")

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        draw_help_button(
            layout,
            (
                "[애드온 업데이트]\n"
                "GitHub 공식 저장소(DPN-dpn/skeleton_merge-for-blender)에서\n"
                "최신 릴리스 버전을 확인하고 자동으로 다운로드 및 설치합니다."
            ),
        )

        layout.use_property_split = True
        layout.use_property_decorate = False

        latest_version = scene.get("skel_merge_latest_version", "")
        current_version = scene.get("skel_merge_current_version", "")
        update_available = scene.get("skel_merge_update_available", False)
        show_restart = scene.get("skel_merge_show_restart", False)

        if not latest_version:
            update_label = "업데이트 체크 필요"
        elif not update_available:
            update_label = "현재 최신 버전입니다"
        else:
            update_label = f"업데이트: {current_version} → {latest_version}"

        layout.operator("skel_merge.check_update", text="업데이트 체크", icon="FILE_REFRESH")

        row = layout.row()
        if show_restart:
            row.operator("wm.quit_blender", text="블렌더 종료(애드온 재실행)", icon="CANCEL")
        else:
            row.enabled = bool(update_available)
            row.operator("skel_merge.do_update", text=update_label, icon="IMPORT")

        layout.separator()
        layout.operator("skel_merge.open_github", text="GitHub", icon="URL")


classes = (
    SKEL_MERGE_PT_updater,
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
