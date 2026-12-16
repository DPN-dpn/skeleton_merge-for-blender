"""GitHub release checker and auto-updater for skeleton_merge-for-blender."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import urllib.request
import webbrowser
import zipfile

import bpy
from bpy.types import Operator


GITHUB_REPO_URL = "https://github.com/DPN-dpn/skeleton_merge-for-blender"
GITHUB_API_LATEST_URL = "https://api.github.com/repos/DPN-dpn/skeleton_merge-for-blender/releases/latest"
ADDON_ASSET_NAME = "skeleton_merge-for-blender.zip"


def _redraw_ui_regions(context):
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                for region in area.regions:
                    if region.type == "UI":
                        region.tag_redraw()


class SKEL_MERGE_OT_check_update(Operator):
    bl_idname = "skel_merge.check_update"
    bl_label = "업데이트 체크"
    bl_description = "GitHub 저장소에서 최신 릴리스 버전이 있는지 확인합니다"

    def execute(self, context):
        try:
            with urllib.request.urlopen(GITHUB_API_LATEST_URL, timeout=5) as response:
                data = json.loads(response.read().decode())
                latest_version = data.get("tag_name", "").lstrip("v")
                context.scene["skel_merge_latest_version"] = latest_version

                from ... import bl_info

                current_version = ".".join(map(str, bl_info["version"]))
                context.scene["skel_merge_current_version"] = current_version
                context.scene["skel_merge_show_restart"] = False
                if latest_version and latest_version != current_version:
                    context.scene["skel_merge_update_available"] = True
                    self.report({"INFO"}, f"업데이트 가능: {current_version} → {latest_version}")
                else:
                    context.scene["skel_merge_update_available"] = False
                    self.report({"INFO"}, "최신 버전입니다.")
        except Exception as e:
            context.scene["skel_merge_update_available"] = False
            self.report({"ERROR"}, f"업데이트 확인 실패: {e}")

        _redraw_ui_regions(context)
        return {"FINISHED"}


class SKEL_MERGE_OT_do_update(Operator):
    bl_idname = "skel_merge.do_update"
    bl_label = "업데이트"
    bl_description = "애드온을 최신 버전으로 자동 다운로드 및 업데이트합니다"

    def execute(self, context):
        temp_dir = None
        try:
            with urllib.request.urlopen(GITHUB_API_LATEST_URL, timeout=5) as response:
                data = json.loads(response.read().decode())
                assets = data.get("assets", [])
                zip_url = next(
                    (
                        asset.get("browser_download_url")
                        for asset in assets
                        if asset.get("name") == ADDON_ASSET_NAME
                    ),
                    None,
                )
                if not zip_url:
                    # Fallback to first .zip asset or zipball_url
                    zip_url = next(
                        (
                            asset.get("browser_download_url")
                            for asset in assets
                            if str(asset.get("name", "")).lower().endswith(".zip")
                        ),
                        data.get("zipball_url"),
                    )
                if not zip_url:
                    self.report({"ERROR"}, "릴리스 zip 파일을 찾을 수 없습니다.")
                    return {"CANCELLED"}

            addon_dir = os.path.dirname(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            )

            temp_dir = tempfile.mkdtemp(prefix="skel_merge_update_")
            zip_path = os.path.join(temp_dir, ADDON_ASSET_NAME)
            urllib.request.urlretrieve(zip_url, zip_path)

            extract_dir = os.path.join(temp_dir, "extracted")
            os.makedirs(extract_dir, exist_ok=True)
            with zipfile.ZipFile(zip_path, "r") as zip_ref:
                zip_ref.extractall(extract_dir)

            new_addon_src = None
            if os.path.isfile(os.path.join(extract_dir, "__init__.py")) and os.path.isdir(
                os.path.join(extract_dir, "source")
            ):
                new_addon_src = extract_dir
            else:
                for root, dirs, files in os.walk(extract_dir):
                    if "__init__.py" in files and "source" in dirs:
                        new_addon_src = root
                        break

            if not new_addon_src:
                self.report({"ERROR"}, "새 버전 애드온 폴더를 찾지 못했습니다.")
                shutil.rmtree(temp_dir, ignore_errors=True)
                return {"CANCELLED"}

            if os.path.exists(addon_dir):
                for name in os.listdir(addon_dir):
                    if name == ".git":
                        continue
                    target = os.path.join(addon_dir, name)
                    if os.path.isfile(target) or os.path.islink(target):
                        os.remove(target)
                    elif os.path.isdir(target):
                        shutil.rmtree(target)

            for name in os.listdir(new_addon_src):
                if name == ".git":
                    continue
                shutil.move(os.path.join(new_addon_src, name), os.path.join(addon_dir, name))

            shutil.rmtree(temp_dir, ignore_errors=True)
            context.scene["skel_merge_show_restart"] = True
            self.report({"WARNING"}, "업데이트 완료! 블렌더를 재시작해 애드온을 새로고침해 주세요.")
            _redraw_ui_regions(context)
            return {"FINISHED"}
        except Exception as e:
            if temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)
            self.report({"ERROR"}, f"업데이트 실패: {e}")
            return {"CANCELLED"}


class SKEL_MERGE_OT_open_github(Operator):
    bl_idname = "skel_merge.open_github"
    bl_label = "GitHub 열기"
    bl_description = "스켈레톤 병합 애드온 GitHub 페이지를 엽니다"

    def execute(self, context):
        webbrowser.open(GITHUB_REPO_URL)
        return {"FINISHED"}


classes = (
    SKEL_MERGE_OT_check_update,
    SKEL_MERGE_OT_do_update,
    SKEL_MERGE_OT_open_github,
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
