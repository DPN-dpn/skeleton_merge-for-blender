"""UI and general utility helpers for Skeleton Merge addon."""

from __future__ import annotations

import bpy
from bpy.props import StringProperty
from bpy.types import Operator


class SKEL_MERGE_OT_show_help(Operator):
    bl_idname = "skel_merge.show_help"
    bl_label = "도움말"
    bl_description = "이 패널의 사용 방법을 확인합니다"

    message: StringProperty(default="")

    def execute(self, context):
        lines = [line for line in self.message.splitlines()]

        def _draw(popup_self, _ctx):
            col = popup_self.layout.column(align=True)
            for line in lines:
                col.label(text=line if line else " ")

        context.window_manager.popup_menu(_draw, title="스켈레톤 병합 도움말", icon="QUESTION")
        return {"FINISHED"}


def draw_help_button(layout, message: str, label: str = "사용법") -> None:
    row = layout.row()
    row.alignment = "RIGHT"
    op = row.operator("skel_merge.show_help", text=label, icon="QUESTION", emboss=False)
    op.message = message


def auto_match_blender_collection(part_name: str, collections=None):
    """Best-effort match of a Blender Collection (e.g. from ini_part_splitter) to an INI part name."""
    cols = collections if collections is not None else bpy.data.collections
    non_empty = [c for c in cols if any(o.type == "MESH" for o in c.all_objects)]
    if not non_empty or not part_name:
        return None

    target_low = part_name.lower()

    for c in non_empty:
        if c.name.lower() == target_low:
            return c

    prefix_matches = [c for c in non_empty if c.name.lower().startswith(target_low)]
    if prefix_matches:
        prefix_matches.sort(key=lambda c: len(c.name))
        return prefix_matches[0]

    sub_matches = [c for c in non_empty if target_low in c.name.lower() or c.name.lower() in target_low]
    if sub_matches:
        sub_matches.sort(key=lambda c: abs(len(c.name) - len(part_name)))
        return sub_matches[0]

    return None


def collect_part_meshes(item) -> list:
    """Return deduplicated list of MESH objects linked to a SkelMergePartItem (collection + object)."""
    meshes = []
    seen = set()
    col = getattr(item, "blender_col", None)
    if col is not None:
        for obj in col.all_objects:
            if obj.type == "MESH" and obj not in seen:
                seen.add(obj)
                meshes.append(obj)
    obj = getattr(item, "blender_obj", None)
    if obj is not None and obj.type == "MESH" and obj not in seen:
        seen.add(obj)
        meshes.append(obj)
    return meshes


def auto_match_blender_object(part_name: str, scene_objects=None):
    """Best-effort match of a Blender mesh object to an INI part name."""
    objs = scene_objects if scene_objects is not None else bpy.data.objects
    meshes = [o for o in objs if o.type == "MESH"]
    if not meshes or not part_name:
        return None

    target_low = part_name.lower()

    # 1. Exact match
    for obj in meshes:
        if obj.name.lower() == target_low:
            return obj

    # 2. Prefix match (e.g. DracaeneLower matches DracaeneLowerA)
    prefix_matches = [o for o in meshes if o.name.lower().startswith(target_low)]
    if prefix_matches:
        prefix_matches.sort(key=lambda o: len(o.name))
        return prefix_matches[0]

    # 3. Substring match
    sub_matches = [o for o in meshes if target_low in o.name.lower() or o.name.lower() in target_low]
    if sub_matches:
        sub_matches.sort(key=lambda o: abs(len(o.name) - len(part_name)))
        return sub_matches[0]

    return None


classes = (
    SKEL_MERGE_OT_show_help,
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
