"""Pure-Python unit tests for Skeleton Merge core math, loader, and ZZMI injector."""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from source.core.bone_math import (
    classify_object_part_weights,
    compute_bone_offsets,
    estimate_anchor_bone_pair,
    extract_part_match_tokens,
    is_already_merged,
    names_match_merged_parts,
    read_max_bone_from_blend_buf,
)
from source.core.schema import MergeConfig, PartConfig
from source.injector.base import get_adapter
from source.injector.ini_parser import read_ini_text, resolve_ini_path
from source.injector.loader import load_merge_config_from_ini
from source.injector import zzmi as _zzmi  # noqa: F401


SAMPLE_STANDARD_INI = """\
; Sample ZZMI Mod

[TextureOverrideCharLowerBlend]
hash = 941ec532
handling = skip
if DRAW_TYPE == 2 || DRAW_TYPE == 4
\tvb1 = ResourceCharLowerTexcoord
\tvb2 = ResourceCharLowerBlend
\tchecktextureoverride = ib
elif DRAW_TYPE == 1
\tvb0 = ResourceCharLowerPosition
\tvb2 = ResourceCharLowerBlend
\tDraw = 1000, 0
endif

[TextureOverrideCharLowerVertexLimitRaise]
hash = ce4e9149
override_vertex_count = 1000
override_byte_stride = 40

[TextureOverrideCharUpperBlend]
hash = 2a724faf
handling = skip
if DRAW_TYPE == 2 || DRAW_TYPE == 4
\tvb1 = ResourceCharUpperTexcoord
\tvb2 = ResourceCharUpperBlend
\tchecktextureoverride = ib
elif DRAW_TYPE == 1
\tvb0 = ResourceCharUpperPosition
\tvb2 = ResourceCharUpperBlend
\tDraw = 500, 0
endif

[TextureOverrideCharLowerA]
hash = 8242fef3
match_first_index = 0
match_index_count = 300
handling = skip
ib = ResourceCharLowerAIB
drawindexed = 300, 0, 0

[TextureOverrideCharUpperA]
hash = b7ca8a1d
match_first_index = 0
match_index_count = 200
handling = skip
ib = ResourceCharUpperAIB
drawindexed = 200, 0, 0

[ResourceCharLowerPosition]
type = Buffer
stride = 40
filename = CharLowerPosition.buf

[ResourceCharLowerBlend]
type = Buffer
stride = 32
filename = CharLowerBlend.buf

[ResourceCharUpperPosition]
type = Buffer
stride = 40
filename = CharUpperPosition.buf

[ResourceCharUpperBlend]
type = Buffer
stride = 32
filename = CharUpperBlend.buf
"""


SAMPLE_B_TYPE_HLSL = """\
Buffer<float4> t0 : register(t0);
Buffer<float4> t1 : register(t1);
RWBuffer<float4> u0 : register(u0);
RWBuffer<float4> u1 : register(u1);

float4 MergedRow(uint id)
{
    if (id < 141)
    {
        return t0[id - 0];
    }
    if (id < 441)
    {
        uint local_row = id - 141;
        uint base = local_row - local_row % 3;
        return Rebase(t1[12], t1[13], t1[14],
                      t0[15], t0[16], t0[17],
                      t1[base], t1[base + 1], t1[base + 2], local_row % 3);
    }
    return float4(0, 0, 0, 0);
}

[numthreads(64, 1, 1)]
void main(uint3 dispatchThreadID : SV_DispatchThreadID) {}
"""


SAMPLE_B_TYPE_INI = """\
[TextureOverrideCharLowerBlend]
hash = 941ec532
handling = skip
elif DRAW_TYPE == 1
\tvb2 = ResourceCharLowerBlend
\tResourceLLSkelVST_Lower = copy vs-t0
endif

[TextureOverrideCharUpperBlend]
hash = 2a724faf
handling = skip
elif DRAW_TYPE == 1
\tvb2 = ResourceCharUpperBlend
\tResourceLLSkelVST_Upper = copy vs-t0
endif

[CommandListLLSkeletonMerge]
if !$ll_skel_merged
\tcs-t0 = ref ResourceLLSkelVST_Lower
\tcs-t1 = ref ResourceLLSkelVST_Upper
\trun = CustomShaderLLSkeletonMerge
endif

[CommandListLLSkeletonSkin_Lower]
cs-t1 = ref ResourceCharLowerPosition
cs-t2 = ref ResourceCharLowerBlend

[CommandListLLSkeletonSkin_Upper]
cs-t1 = ref ResourceCharUpperPosition
cs-t2 = ref ResourceCharUpperBlend

[CustomShaderLLSkeletonMerge]
cs = .\\Resources\\SkeletonMerge\\LLMEXT_MERGE_BONES.hlsl
dispatch = $ll_skel_dispatch, 1, 1
"""


def _write_blend_buf(path: Path, bone_indices: list[int]) -> None:
    buf = bytearray()
    for b in bone_indices:
        buf.extend(struct.pack("<4f4I", 1.0, 0.0, 0.0, 0.0, b, 0, 0, 0))
    path.write_bytes(buf)


class TestSkeletonMerge(unittest.TestCase):
    def test_bone_offsets_and_anchor_estimation(self):
        self.assertEqual(compute_bone_offsets([47, 100, 20]), [0, 47, 147])

        # Seam vertices near y=1.0 connect base bone 5 with part bone 4
        base_verts = [
            (0.0, 0.5, 0.0, 2, 1.0),
            (0.0, 1.0, 0.0, 5, 0.9),
            (0.01, 1.0, 0.0, 5, 0.95),
        ]
        part_verts = [
            (0.0, 1.005, 0.0, 4, 0.9),
            (0.01, 1.002, 0.0, 4, 0.85),
            (0.0, 1.6, 0.0, 10, 1.0),
        ]
        b_bone, p_bone, method = estimate_anchor_bone_pair(base_verts, part_verts, seam_radius=0.03)
        self.assertEqual((b_bone, p_bone, method), (5, 4, "seam"))

    def test_is_already_merged_with_overlapping_ranges(self):
        # Lower(47) -> Upper(100): local 0~99 overlaps merged 47~146
        self.assertFalse(is_already_merged(range(100), 47, 100))
        self.assertTrue(is_already_merged(range(47, 147), 47, 100))
        self.assertTrue(is_already_merged(range(147), 47, 100))
        # Upper(100) -> Lower(47): ranges do not overlap
        self.assertFalse(is_already_merged(range(47), 100, 47))
        self.assertTrue(is_already_merged(range(100, 147), 100, 47))
        self.assertTrue(is_already_merged(range(147), 100, 47))
        # Edge cases: empty / non-positive offset
        self.assertFalse(is_already_merged([], 47, 100))
        self.assertFalse(is_already_merged(range(47), 0, 47))

    def test_standard_load_inject_reload_uninject_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp)
            ini_path = mod_dir / "Char.ini"
            ini_path.write_text(SAMPLE_STANDARD_INI, encoding="utf-8")
            _write_blend_buf(mod_dir / "CharLowerBlend.buf", [0, 5, 46])
            _write_blend_buf(mod_dir / "CharUpperBlend.buf", [0, 4, 99])

            # 1. Load standard INI
            cfg = load_merge_config_from_ini(ini_path)
            self.assertEqual(cfg.source_format, "STANDARD")
            self.assertEqual(len(cfg.parts), 2)
            self.assertEqual(cfg.parts[0].name, "CharLower")
            self.assertEqual(cfg.parts[0].bone_count, 47)
            self.assertEqual(cfg.parts[0].bone_offset, 0)
            self.assertEqual(cfg.parts[0].vertex_count, 1000)
            self.assertEqual(cfg.parts[1].name, "CharUpper")
            self.assertEqual(cfg.parts[1].bone_count, 100)
            self.assertEqual(cfg.parts[1].bone_offset, 47)
            self.assertEqual(cfg.parts[1].vertex_count, 500)

            cfg.parts[1].anchor_base_bone = 5
            cfg.parts[1].anchor_self_bone = 4

            # 2. Inject (Option B: `<mod_dir>/SkeletonMerge/`)
            adapter = get_adapter("ZZMI")
            adapter.inject(ini_path, cfg, create_backup=True)

            self.assertTrue((mod_dir / "Char.ini.skelmerge.bak").is_file())
            self.assertTrue((mod_dir / "SkeletonMerge" / "MergeBones.hlsl").is_file())
            self.assertTrue((mod_dir / "SkeletonMerge" / "Skinning.hlsl").is_file())

            injected_text = read_ini_text(ini_path)
            self.assertIn("SKELETON_MERGE_META", injected_text)
            self.assertIn("ResourceSkelMergeVST_CharLower = copy vs-t0", injected_text)
            self.assertIn("run = CommandListSkelMergeSkin_CharLower", injected_text)
            self.assertIn("format = R32_FLOAT", injected_text)
            # 3DMigoto does NOT allow trailing inline `;` comments on code lines!
            for ln in injected_text.splitlines():
                stripped = ln.strip()
                if stripped and not stripped.startswith(";"):
                    self.assertNotIn(";", stripped, f"Inline comment found on INI code line: {ln}")

            # 3. Reload A-type INI
            reloaded = load_merge_config_from_ini(ini_path)
            self.assertEqual(reloaded.source_format, "SM_A")
            self.assertEqual(reloaded.total_bones, 147)
            self.assertEqual(reloaded.parts[1].anchor_base_bone, 5)
            self.assertEqual(reloaded.parts[1].anchor_self_bone, 4)

            # 4. Idempotent re-injection produces identical INI
            adapter.inject(ini_path, reloaded, create_backup=True)
            reinjected_text = read_ini_text(ini_path)
            self.assertEqual(injected_text, reinjected_text)

            # 5. Uninject restores original INI exactly
            adapter.uninject(ini_path)
            restored_text = read_ini_text(ini_path)
            self.assertEqual(restored_text.strip(), SAMPLE_STANDARD_INI.strip())

    def test_b_type_llmext_loader(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp)
            hlsl_dir = mod_dir / "Resources" / "SkeletonMerge"
            hlsl_dir.mkdir(parents=True)
            (hlsl_dir / "LLMEXT_MERGE_BONES.hlsl").write_text(SAMPLE_B_TYPE_HLSL, encoding="utf-8")
            ini_path = mod_dir / "Char_MT.ini"
            ini_path.write_text(SAMPLE_B_TYPE_INI, encoding="utf-8")

            cfg = load_merge_config_from_ini(ini_path)
            self.assertEqual(cfg.source_format, "LLMEXT_B")
            self.assertEqual(len(cfg.parts), 2)
            self.assertEqual(cfg.parts[0].name, "CharLower")
            self.assertEqual(cfg.parts[0].blend_hash, "941ec532")
            self.assertEqual(cfg.parts[0].bone_count, 47)
            self.assertEqual(cfg.parts[0].bone_offset, 0)
            self.assertEqual(cfg.parts[1].name, "CharUpper")
            self.assertEqual(cfg.parts[1].blend_hash, "2a724faf")
            self.assertEqual(cfg.parts[1].bone_count, 100)
            self.assertEqual(cfg.parts[1].bone_offset, 47)
            self.assertEqual(cfg.parts[1].anchor_base_bone, 5)
            self.assertEqual(cfg.parts[1].anchor_self_bone, 4)

    def test_three_part_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp)
            ini_text = SAMPLE_STANDARD_INI + """
[TextureOverrideCharHairBlend]
hash = 11223344
handling = skip
elif DRAW_TYPE == 1
\tvb0 = ResourceCharHairPosition
\tvb2 = ResourceCharHairBlend
\tDraw = 250, 0
endif

[TextureOverrideCharHairA]
hash = 55667788
ib = ResourceCharHairAIB
drawindexed = 100, 0, 0

[ResourceCharHairPosition]
type = Buffer
stride = 40
filename = CharHairPosition.buf

[ResourceCharHairBlend]
type = Buffer
stride = 32
filename = CharHairBlend.buf
"""
            ini_path = mod_dir / "Char3.ini"
            ini_path.write_text(ini_text, encoding="utf-8")
            _write_blend_buf(mod_dir / "CharLowerBlend.buf", [46])
            _write_blend_buf(mod_dir / "CharUpperBlend.buf", [99])
            _write_blend_buf(mod_dir / "CharHairBlend.buf", [19])

            cfg = load_merge_config_from_ini(ini_path)
            self.assertEqual(len(cfg.parts), 3)
            self.assertEqual([p.bone_offset for p in cfg.parts], [0, 47, 147])
            self.assertEqual(cfg.total_bones, 167)

            adapter = get_adapter("ZZMI")
            adapter.inject(ini_path, cfg, create_backup=False)
            out = read_ini_text(ini_path)
            self.assertIn("[ResourceSkelMergeFrame_CharUpper]", out)
            self.assertIn("[ResourceSkelMergeFrame_CharHair]", out)
            self.assertIn("[CommandListSkelMergeSkin_CharHair]", out)

    def test_cross_name_hash_match_injection(self):
        """Config loaded from B-type with different part names resolves cleanly by hash."""
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp)
            ini_path = mod_dir / "Char.ini"
            ini_path.write_text(SAMPLE_STANDARD_INI, encoding="utf-8")

            cfg = MergeConfig(
                game="ZZMI",
                source_format="LLMEXT_B",
                parts=[
                    PartConfig(
                        name="OldBodyLegs",
                        blend_hash="941ec532",
                        bone_count=47,
                        bone_offset=0,
                        position_resource="ResourceOldBodyLegsPosition",
                        blend_resource="ResourceOldBodyLegsBlend",
                        blend_section="TextureOverrideOldBodyLegsBlend",
                    ),
                    PartConfig(
                        name="OldArmsChest",
                        blend_hash="2a724faf",
                        bone_count=100,
                        bone_offset=47,
                        anchor_base_bone=5,
                        anchor_self_bone=4,
                        position_resource="ResourceOldArmsChestPosition",
                        blend_resource="ResourceOldArmsChestBlend",
                        blend_section="TextureOverrideOldArmsChestBlend",
                    ),
                ],
            )
            get_adapter("ZZMI").inject(ini_path, cfg, create_backup=False)
            self.assertEqual(cfg.parts[0].position_resource, "ResourceCharLowerPosition")
            self.assertEqual(cfg.parts[0].blend_resource, "ResourceCharLowerBlend")
            self.assertEqual(cfg.parts[0].ib_sections, ["TextureOverrideCharLowerA"])
            self.assertEqual(cfg.parts[1].position_resource, "ResourceCharUpperPosition")
            self.assertEqual(cfg.parts[1].blend_resource, "ResourceCharUpperBlend")
            self.assertEqual(cfg.parts[1].ib_sections, ["TextureOverrideCharUpperA"])

    def test_resolve_ini_path_from_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp)
            (mod_dir / "helper.ini").write_text("[Constants]\n", encoding="utf-8")
            (mod_dir / "disabled_old.ini").write_text("copy vs-t0\n", encoding="utf-8")
            (mod_dir / "MainMod.ini").write_text(SAMPLE_B_TYPE_INI, encoding="utf-8")

            resolved = resolve_ini_path(mod_dir)
            self.assertEqual(resolved, mod_dir / "MainMod.ini")

    def test_classify_object_part_weights(self):
        parts = [
            PartConfig(name="Lower", bone_count=47, bone_offset=0),
            PartConfig(name="Upper", bone_count=100, bone_offset=47),
        ]
        dom, used = classify_object_part_weights({50: 12.0, 88: 4.0}, parts)
        self.assertEqual(dom.name, "Upper")
        self.assertEqual([p.name for p in used], ["Upper"])

        dom2, used2 = classify_object_part_weights({5: 20.0, 50: 3.0}, parts)
        self.assertEqual(dom2.name, "Lower")
        self.assertEqual([p.name for p in used2], ["Lower", "Upper"])

    def test_evbh_skeleton_merge_json_folder_loader(self):
        import json

        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp)
            (mod_dir / "Char.ini").write_text(SAMPLE_STANDARD_INI, encoding="utf-8")
            evbh_meta = {
                "format": "LLSkel",
                "source_ini": "Char_MT.ini",
                "hlsl": "Resources/SkeletonMerge/LLMEXT_MERGE_BONES.hlsl",
                "total_bones": 147,
                "parts": [
                    {
                        "slot": 0,
                        "tag": "BodyLegs",
                        "offset": 0,
                        "count": 47,
                        "bone_range": [0, 46],
                        "anchor_bone": None,
                        "exported_blend": "CharLowerBlend.buf",
                        "component": "CharLower",
                    },
                    {
                        "slot": 1,
                        "tag": "ArmsChest",
                        "offset": 47,
                        "count": 100,
                        "bone_range": [47, 146],
                        "anchor_bone": 4,
                        "exported_blend": "CharUpperBlend.buf",
                        "component": "CharUpper",
                    },
                ],
            }
            (mod_dir / "skeleton_merge.json").write_text(
                json.dumps(evbh_meta, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            cfg = load_merge_config_from_ini(mod_dir)
            self.assertEqual(cfg.source_format, "EVBH_JSON")
            self.assertEqual(cfg.total_bones, 147)
            self.assertEqual(cfg.parts[0].name, "CharLower")
            self.assertEqual(cfg.parts[0].blend_hash, "941ec532")
            self.assertEqual(cfg.parts[0].bone_count, 47)
            self.assertEqual(cfg.parts[1].name, "CharUpper")
            self.assertEqual(cfg.parts[1].blend_hash, "2a724faf")
            self.assertEqual(cfg.parts[1].bone_offset, 47)
            self.assertEqual(cfg.parts[1].anchor_self_bone, 4)

    def test_auto_target_part_matching_skips_unrelated(self):
        parts = [
            PartConfig(name="DracaeneLower", bone_count=47, bone_offset=0),
            PartConfig(name="DracaeneUpper", bone_count=100, bone_offset=47),
        ]
        tokens = extract_part_match_tokens(parts)
        self.assertTrue(names_match_merged_parts(["part_0", "LowerA"], tokens))
        self.assertTrue(names_match_merged_parts(["part_1", "DracaeneLowerB"], tokens))
        self.assertTrue(names_match_merged_parts(["part_2", "UpperA"], tokens))
        self.assertFalse(names_match_merged_parts(["part_3", "HairA"], tokens))
        self.assertFalse(names_match_merged_parts(["DracaeneHairB", "DracaeneHairB"], tokens))

    def test_capture_only_empty_secondary_part_injection(self):
        """Entire merged full-body placed in Lower while Upper is empty (0 verts) injects cleanly."""
        lower_only_ini = """\
[TextureOverrideCharLowerBlend]
hash = 941ec532
handling = skip
elif DRAW_TYPE == 1
\tvb0 = ResourceCharLowerPosition
\tvb2 = ResourceCharLowerBlend
\tDraw = 2000, 0
endif

[TextureOverrideCharLowerA]
hash = 8242fef3
ib = ResourceCharLowerAIB
drawindexed = 600, 0, 0

[ResourceCharLowerPosition]
type = Buffer
stride = 40
filename = CharLowerPosition.buf

[ResourceCharLowerBlend]
type = Buffer
stride = 32
filename = CharLowerBlend.buf
"""
        with tempfile.TemporaryDirectory() as tmp:
            ini_path = Path(tmp) / "FullBody.ini"
            ini_path.write_text(lower_only_ini, encoding="utf-8")

            cfg = MergeConfig(
                game="ZZMI",
                parts=[
                    PartConfig(name="CharLower", blend_hash="941ec532", bone_count=47, bone_offset=0),
                    PartConfig(
                        name="CharUpper",
                        blend_hash="2a724faf",
                        bone_count=100,
                        bone_offset=47,
                        anchor_base_bone=5,
                        anchor_self_bone=4,
                    ),
                ],
            )
            get_adapter("ZZMI").inject(ini_path, cfg, create_backup=False)
            out = read_ini_text(ini_path)
            self.assertIn("[TextureOverrideSkelMergeCapture_CharUpper]", out)
            self.assertIn("hash = 2a724faf", out)
            self.assertIn("ResourceSkelMergeVST_CharUpper = copy vs-t0", out)
            self.assertIn("[CommandListSkelMergeSkin_CharLower]", out)
            self.assertNotIn("[CommandListSkelMergeSkin_CharUpper]", out)

    def test_hash_json_only_folder_loader(self):
        """Fresh dump/asset folder with only hash.json (no .ini) loads parts and blend_vb hashes."""
        import json

        with tempfile.TemporaryDirectory() as tmp:
            asset_dir = Path(tmp)
            hash_data = [
                {"component_name": "Lower", "blend_vb": "941ec532"},
                {"component_name": "Upper", "blend_vb": "2a724faf"},
            ]
            (asset_dir / "hash.json").write_text(json.dumps(hash_data), encoding="utf-8")
            _write_blend_buf(asset_dir / "CharLowerBlend.buf", [46])
            _write_blend_buf(asset_dir / "CharUpperBlend.buf", [99])

            cfg = load_merge_config_from_ini(asset_dir)
            self.assertEqual(cfg.source_format, "HASH_JSON")
            self.assertEqual(len(cfg.parts), 2)
            self.assertEqual(cfg.parts[0].name, "Lower")
            self.assertEqual(cfg.parts[0].blend_hash, "941ec532")
            self.assertEqual(cfg.parts[0].bone_count, 47)
            self.assertEqual(cfg.parts[1].name, "Upper")
            self.assertEqual(cfg.parts[1].blend_hash, "2a724faf")
            self.assertEqual(cfg.parts[1].bone_count, 100)
            self.assertEqual(cfg.parts[1].bone_offset, 47)

    def test_short_name_from_selected_objects_injects_without_hash(self):
        """Parts created from Blender objects (`Lower`, `Upper`) with no prior INI/hash match exported INI."""
        with tempfile.TemporaryDirectory() as tmp:
            ini_path = Path(tmp) / "Char.ini"
            ini_path.write_text(SAMPLE_STANDARD_INI, encoding="utf-8")

            cfg = MergeConfig(
                game="ZZMI",
                parts=[
                    PartConfig(name="Lower", bone_count=47, bone_offset=0),
                    PartConfig(name="Upper", bone_count=100, bone_offset=47, anchor_base_bone=5, anchor_self_bone=4),
                ],
            )
            get_adapter("ZZMI").inject(ini_path, cfg, create_backup=False)
            self.assertEqual(cfg.parts[0].blend_section, "TextureOverrideCharLowerBlend")
            self.assertEqual(cfg.parts[0].blend_hash, "941ec532")
            self.assertEqual(cfg.parts[1].blend_section, "TextureOverrideCharUpperBlend")
            self.assertEqual(cfg.parts[1].blend_hash, "2a724faf")

    def test_empty_part_clears_stale_vertex_count_and_hides_vanilla_ib(self):
        """Empty secondary part loaded with stale vertex_count/blend_section injects cleanly and skips vanilla IB."""
        ini_body_only = """[TextureOverrideCharBodyBlend]
hash = 347a0e9d
handling = skip
if DRAW_TYPE == 2 || DRAW_TYPE == 4
\tvb1 = ResourceCharBodyTexcoord
\tvb2 = ResourceCharBodyBlend
\tchecktextureoverride = ib
elif DRAW_TYPE == 1
\tvb0 = ResourceCharBodyPosition
\tvb2 = ResourceCharBodyBlend
\tDraw = 8199, 0
endif

[TextureOverrideCharLegsA]
hash = aa7ba2dc
match_first_index = 0
match_index_count = 13962
Resource\\ZZMI\\Diffuse = ref ResourceCharLegsADiffuse
run = CommandList\\ZZMI\\SetTextures

[TextureOverrideCharBodyA]
hash = 79679a10
handling = skip
ib = ResourceCharBodyAIB
drawindexed = 14478, 0, 0

[ResourceCharBodyPosition]
type = Buffer
stride = 40
filename = CharBodyPosition.buf

[ResourceCharBodyBlend]
type = Buffer
stride = 32
filename = CharBodyBlend.buf
"""
        with tempfile.TemporaryDirectory() as tmp:
            ini_path = Path(tmp) / "Char.ini"
            ini_path.write_text(ini_body_only, encoding="utf-8")

            # Simulate stale state loaded from an original unmerged mod INI
            cfg = MergeConfig(
                game="ZZMI",
                parts=[
                    PartConfig(
                        name="CharBody",
                        blend_hash="347a0e9d",
                        bone_count=85,
                        bone_offset=0,
                        vertex_count=3075,
                    ),
                    PartConfig(
                        name="CharLegs",
                        blend_hash="deadbeef",
                        bone_count=66,
                        bone_offset=85,
                        anchor_base_bone=7,
                        anchor_self_bone=1,
                        vertex_count=2413,
                        blend_section="TextureOverrideCharLegsBlend",
                        position_resource="ResourceCharLegsPosition",
                        blend_resource="ResourceCharLegsBlend",
                    ),
                ],
            )
            adapter = get_adapter("ZZMI")
            adapter.inject(ini_path, cfg, create_backup=False)
            out = read_ini_text(ini_path)
            self.assertIn("[TextureOverrideSkelMergeCapture_CharLegs]", out)
            self.assertIn("hash = deadbeef", out)
            self.assertIn("global $sm_captured_charbody = 0", out)
            self.assertIn("global $sm_captured_charlegs = 0", out)
            self.assertIn("if !$sm_captured_charbody", out)
            self.assertIn("if !$sm_captured_charlegs", out)
            # Vanilla Legs IB must now have `handling = skip` injected
            legs_ib_block = out.split("[TextureOverrideCharLegsA]")[1].split("[TextureOverrideCharBodyA]")[0]
            self.assertIn("handling = skip", legs_ib_block)

            # Uninject restores original INI cleanly without `handling = skip` in CharLegsA
            adapter.uninject(ini_path)
            restored = read_ini_text(ini_path)
            legs_ib_restored = restored.split("[TextureOverrideCharLegsA]")[1].split("[TextureOverrideCharBodyA]")[0]
            self.assertNotIn("handling = skip", legs_ib_restored)


if __name__ == "__main__":
    unittest.main()
