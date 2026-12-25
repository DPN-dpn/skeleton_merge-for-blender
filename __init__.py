bl_info = {
    "name": "스켈레톤 병합",
    "author": "DPN",
    "version": (1, 0, 4),
    "blender": (2, 80, 0),
    "location": "3D 뷰 > N-Panel > 스켈레톤 병합",
    "description": "XXMI(ZZMI) 모드에 스켈레톤 병합 셰이더 및 INI 로직을 주입하고, 기존 병합 모드를 불러오기/역분리하는 애드온",
    "category": "3D View",
}

from . import source


def register():
    source.register()


def unregister():
    source.unregister()
