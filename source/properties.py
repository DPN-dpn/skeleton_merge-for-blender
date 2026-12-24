"""Blender Scene properties for Skeleton Merge addon."""

from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import PropertyGroup

from .core.schema import MergeConfig, PartConfig


def _recompute_scene_offsets(scene):
    props = getattr(scene, "skel_merge", None)
    if props is None:
        return
    offset = 0
    for item in props.parts:
        if not item.enabled:
            continue
        if item.bone_offset != offset:
            item.bone_offset = offset
        offset += max(0, int(item.bone_count))


def _on_part_changed(self, context):
    if context and getattr(context, "scene", None):
        _recompute_scene_offsets(context.scene)


def _mesh_object_poll(self, obj):
    return obj is not None and obj.type == "MESH"


class SkelMergePartItem(PropertyGroup):
    """Single skeleton part entry in the merge list."""

    enabled: BoolProperty(
        name="병합 포함",
        description="이 파츠를 스켈레톤 병합에 포함합니다",
        default=True,
        update=_on_part_changed,
    )
    name: StringProperty(
        name="파츠 이름",
        description="파츠 식별 이름 (예: DracaeneLower, DracaeneUpper)",
        default="Part",
    )
    blender_col: PointerProperty(
        name="대상 컬렉션",
        description="앵커 본 추정 등에 사용할 파츠 컬렉션 (선택 사항)",
        type=bpy.types.Collection,
    )
    blender_obj: PointerProperty(
        name="단일 오브젝트",
        description="앵커 본 추정 등에 사용할 단일 메쉬 오브젝트 (선택 사항)",
        type=bpy.types.Object,
        poll=_mesh_object_poll,
    )
    blend_hash: StringProperty(
        name="Blend 해시",
        description="TextureOverride...Blend 섹션의 8자리 해시",
        default="",
    )
    bone_count: IntProperty(
        name="본 개수",
        description="이 파츠의 원본 본 개수 (0 ~ N-1)",
        default=0,
        min=0,
        max=4096,
        update=_on_part_changed,
    )
    bone_offset: IntProperty(
        name="본 오프셋",
        description="병합 스켈레톤에서 이 파츠가 시작하는 본 번호 (자동 계산)",
        default=0,
        min=0,
        max=4096,
    )
    anchor_base_bone: IntProperty(
        name="기준 파츠 앵커 본",
        description="0번 파츠의 공통 앵커 본 번호 (좌표계 정렬용)",
        default=0,
        min=0,
        max=4096,
    )
    anchor_self_bone: IntProperty(
        name="현재 파츠 앵커 본",
        description="이 파츠의 공통 앵커 본 번호 (좌표계 정렬용)",
        default=0,
        min=0,
        max=4096,
    )
    vertex_count: IntProperty(
        name="버텍스 수",
        description="내보낸 모드의 이 파츠 버텍스 개수 (주입 시 자동 갱신)",
        default=0,
        min=0,
    )
    position_resource: StringProperty(
        name="Position 리소스",
        description="INI의 Position 버퍼 리소스 섹션 이름",
        default="",
    )
    blend_resource: StringProperty(
        name="Blend 리소스",
        description="INI의 Blend 버퍼 리소스 섹션 이름",
        default="",
    )
    blend_section: StringProperty(
        name="Blend 섹션",
        description="INI의 TextureOverride...Blend 섹션 이름",
        default="",
    )
    ib_sections_csv: StringProperty(
        name="IB 섹션 목록",
        description="이 파츠의 IB 드로우 섹션 이름들 (쉼표 구분)",
        default="",
    )

    def to_part_config(self) -> PartConfig:
        ib_list = [s.strip() for s in self.ib_sections_csv.split(",") if s.strip()]
        return PartConfig(
            name=self.name,
            blend_hash=self.blend_hash.strip(),
            bone_count=int(self.bone_count),
            bone_offset=int(self.bone_offset),
            anchor_base_bone=int(self.anchor_base_bone),
            anchor_self_bone=int(self.anchor_self_bone),
            vertex_count=int(self.vertex_count),
            position_resource=self.position_resource.strip(),
            blend_resource=self.blend_resource.strip(),
            blend_section=self.blend_section.strip(),
            ib_sections=ib_list,
            blender_object=self.blender_obj.name if self.blender_obj else "",
            enabled=bool(self.enabled),
        )

    def load_from_part_config(self, cfg: PartConfig) -> None:
        self.enabled = bool(cfg.enabled)
        self.name = cfg.name
        self.blend_hash = cfg.blend_hash
        self.bone_count = max(0, int(cfg.bone_count))
        self.bone_offset = max(0, int(cfg.bone_offset))
        self.anchor_base_bone = max(0, int(cfg.anchor_base_bone))
        self.anchor_self_bone = max(0, int(cfg.anchor_self_bone))
        self.vertex_count = max(0, int(cfg.vertex_count))
        self.position_resource = cfg.position_resource
        self.blend_resource = cfg.blend_resource
        self.blend_section = cfg.blend_section
        self.ib_sections_csv = ", ".join(cfg.ib_sections)
        if cfg.blender_object:
            obj = bpy.data.objects.get(cfg.blender_object)
            if obj and obj.type == "MESH":
                self.blender_obj = obj


class SkelMergeProperties(PropertyGroup):
    """Scene-level settings for Skeleton Merge."""

    ui_mode: EnumProperty(
        name="작업 모드",
        description="진행할 작업 유형을 선택하세요",
        items=[
            ("NEW", "신규 병합", "일반 캐릭터/모드에서 새로 스켈레톤 병합 모드를 제작합니다"),
            ("EDIT", "병합 수정", "기존 스켈레톤 병합 모드(A안/LLMEXT 등)를 수정해 다시 주입합니다"),
            ("UNMERGE", "일반 복원", "병합 모드의 파츠를 일반 모드용 원본 본 번호(0~N)로 복원합니다"),
        ],
        default="NEW",
    )
    game: EnumProperty(
        name="대상 게임",
        description="스켈레톤 병합을 적용할 XXMI 게임",
        items=[
            ("ZZMI", "ZZMI (젠레스 존 제로)", "Zenless Zone Zero (ZZMI)"),
        ],
        default="ZZMI",
    )
    source_ini_path: StringProperty(
        name="불러온 모드 폴더",
        description="설정을 불러온 모드 폴더 경로",
        default="",
    )
    target_ini_path: StringProperty(
        name="최근 주입 폴더",
        description="최근에 스켈레톤 병합을 주입한 모드 폴더 경로",
        default="",
    )
    source_format: StringProperty(
        name="감지된 형식",
        description="불러온 모드 폴더에서 감지된 형식",
        default="",
    )
    parts: CollectionProperty(
        name="병합 파츠 목록",
        type=SkelMergePartItem,
    )
    active_part_index: IntProperty(
        name="선택된 파츠 인덱스",
        default=0,
    )
    show_step1: BoolProperty(
        name="1단계 펼치기",
        description="1단계 영역을 펼치거나 접습니다",
        default=False,
    )
    show_step2: BoolProperty(
        name="2단계 펼치기",
        description="2단계 영역을 펼치거나 접습니다",
        default=False,
    )
    show_step3: BoolProperty(
        name="3단계 펼치기",
        description="3단계 영역을 펼치거나 접습니다",
        default=False,
    )
    show_part_details: BoolProperty(
        name="선택 파츠 상세 설정",
        description="선택한 파츠의 본 개수, 앵커 본, 연결 오브젝트 및 해시/리소스를 표시합니다",
        default=False,
    )
    show_advanced: BoolProperty(
        name="주입 설정",
        description="대상 게임 및 원본 INI 백업 옵션을 표시합니다",
        default=False,
    )
    create_backup: BoolProperty(
        name="원본 INI 백업 생성",
        description="최초 주입 시 원본 .ini의 백업(.skelmerge.bak)을 자동 생성합니다",
        default=True,
    )
    unmerge_split_mixed: BoolProperty(
        name="혼합 메쉬 자동 분리",
        description=(
            "상·하체 본이 함께 쓰인 전신 메쉬를 파츠별 오브젝트로 자동 분리하고 "
            "경계면 웨이트를 정리해 원본 본(0~N)으로 바로 복원합니다 "
            "(해제 시 타 파츠 버텍스만 선택)"
        ),
        default=True,
    )

    def to_merge_config(self) -> MergeConfig:
        parts = [item.to_part_config() for item in self.parts]
        cfg = MergeConfig(
            game=self.game,
            source_format=self.source_format or "STANDARD",
            parts=parts,
            ini_path=bpy.path.abspath(self.target_ini_path or self.source_ini_path),
        )
        cfg.recompute_offsets()
        return cfg

    def load_from_merge_config(self, cfg: MergeConfig, scene=None) -> None:
        if cfg.game in ("ZZMI",):
            self.game = cfg.game
        self.source_format = cfg.source_format
        self.parts.clear()
        for part_cfg in cfg.parts:
            item = self.parts.add()
            item.load_from_part_config(part_cfg)
        self.active_part_index = min(1, len(self.parts) - 1) if len(self.parts) >= 2 else 0
        if scene is not None:
            _recompute_scene_offsets(scene)


classes = (
    SkelMergePartItem,
    SkelMergeProperties,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.skel_merge = PointerProperty(type=SkelMergeProperties)


def unregister():
    if hasattr(bpy.types.Scene, "skel_merge"):
        del bpy.types.Scene.skel_merge
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass
