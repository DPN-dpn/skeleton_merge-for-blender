"""Blender vertex group operations for skeleton merge, unmerge, and anchor estimation."""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

import bmesh
import bpy

from .bone_math import (
    classify_object_part_weights,
    estimate_anchor_bone_pair,
    is_already_merged,
)
from .schema import PartConfig


def parse_numeric_vg_name(name: str) -> Optional[int]:
    """Return non-negative integer bone index if `name` is a pure integer string."""
    s = name.strip()
    if s.isdigit():
        return int(s)
    return None


def detect_object_bone_count(obj: bpy.types.Object) -> int:
    """Return `max_numeric_vg + 1` for a mesh object (0 if none)."""
    if obj is None or obj.type != "MESH":
        return 0
    max_idx = -1
    for vg in obj.vertex_groups:
        idx = parse_numeric_vg_name(vg.name)
        if idx is not None and idx > max_idx:
            max_idx = idx
    return max_idx + 1 if max_idx >= 0 else 0


def remap_object_vertex_groups(obj: bpy.types.Object, mapping: Dict[int, int]) -> int:
    """Safely rename numeric vertex groups on `obj` using a two-pass rename.

    Non-numeric vertex groups are untouched.
    If two source groups map to the same destination index, their weights are merged.
    Returns the number of groups renamed/remapped.
    """
    if obj is None or obj.type != "MESH" or not mapping:
        return 0

    # Collect numeric groups that need changes
    targets: List[Tuple[bpy.types.VertexGroup, int, int]] = []
    for vg in obj.vertex_groups:
        src_idx = parse_numeric_vg_name(vg.name)
        if src_idx is not None and src_idx in mapping:
            dst_idx = mapping[src_idx]
            if dst_idx != src_idx:
                targets.append((vg, src_idx, dst_idx))

    if not targets:
        return 0

    # Pass 1: Move all affected groups to collision-free temporary names
    temp_entries: List[Tuple[bpy.types.VertexGroup, int]] = []
    for seq, (vg, _src, dst_idx) in enumerate(targets):
        vg.name = f"__sm_tmp_{seq}_{dst_idx}"
        temp_entries.append((vg, dst_idx))

    # Pass 2: Rename to final target names (merge if a group with dst name already exists)
    changed = 0
    for vg, dst_idx in temp_entries:
        dst_name = str(dst_idx)
        existing = obj.vertex_groups.get(dst_name)
        if existing is not None and existing != vg:
            _merge_vertex_group_weights(obj, src_vg=vg, dst_vg=existing)
            obj.vertex_groups.remove(vg)
        else:
            vg.name = dst_name
        changed += 1

    return changed


def _merge_vertex_group_weights(
    obj: bpy.types.Object,
    src_vg: bpy.types.VertexGroup,
    dst_vg: bpy.types.VertexGroup,
) -> None:
    """Add all vertex weights from `src_vg` into `dst_vg`."""
    src_idx = src_vg.index
    dst_idx = dst_vg.index
    for v in obj.data.vertices:
        src_w = 0.0
        dst_w = 0.0
        has_src = False
        for g in v.groups:
            if g.group == src_idx:
                src_w = g.weight
                has_src = True
            elif g.group == dst_idx:
                dst_w = g.weight
        if has_src and src_w > 0.0:
            dst_vg.add([v.index], min(1.0, dst_w + src_w), "REPLACE")


def _object_is_already_merged(obj: bpy.types.Object, bone_offset: int, bone_count: int) -> bool:
    """Return True if `obj`'s numeric vertex groups are already in merged bone space."""
    if obj is None or obj.type != "MESH" or bone_offset <= 0:
        return False
    parsed = (parse_numeric_vg_name(vg.name) for vg in obj.vertex_groups)
    return is_already_merged((i for i in parsed if i is not None), bone_offset, bone_count)


def merge_part_object_bones(obj: bpy.types.Object, bone_offset: int, bone_count: int) -> int:
    """Shift a part object's local vertex groups [0, bone_count) by `+bone_offset`.

    Skips objects whose numeric vertex groups are already in merged space
    (see `is_already_merged`) to prevent accidental double-offsetting.
    """
    if obj is None or obj.type != "MESH" or bone_offset <= 0:
        return 0
    if _object_is_already_merged(obj, bone_offset, bone_count):
        return 0
    mapping = {i: i + bone_offset for i in range(max(0, bone_count))}
    return remap_object_vertex_groups(obj, mapping)


def create_merged_weight_reference(
    context,
    source_objects: Sequence[bpy.types.Object],
    active_parts: Sequence[PartConfig],
    ref_name: str = "MergedWeightRef",
) -> Optional[bpy.types.Object]:
    """Duplicate `source_objects`, normalize each into merged bone space, and join into 1 reference mesh.

    Original objects and their collections are left completely untouched.
    """
    meshes = [o for o in source_objects if o is not None and o.type == "MESH"]
    if not meshes:
        return None

    from .bone_math import extract_part_match_tokens, names_match_merged_parts

    # Build per-part token list to detect which part each source object comes from
    part_tokens = []
    all_tokens = extract_part_match_tokens(active_parts)
    for part in active_parts:
        toks = [part.name.strip().lower()]
        for t in all_tokens:
            if t in part.name.strip().lower() and t not in toks:
                toks.append(t)
        part_tokens.append((part, toks))

    duplicates: List[bpy.types.Object] = []
    target_col = context.scene.collection

    for src in meshes:
        dup = src.copy()
        dup.data = src.data.copy()
        dup.name = f"__sm_ref_tmp_{src.name}"
        target_col.objects.link(dup)

        # If this duplicate matches a non-base part and is still in local [0, count), shift it
        cand_names = [src.name] + [c.name for c in src.users_collection]
        for part, toks in part_tokens:
            if part.bone_offset > 0 and names_match_merged_parts(cand_names, toks):
                merge_part_object_bones(dup, part.bone_offset, part.bone_count)
                break

        duplicates.append(dup)

    if len(duplicates) == 1:
        ref_obj = duplicates[0]
        ref_obj.name = ref_name
        return ref_obj

    # Join duplicates into a single mesh object using a temporary override
    # Copies of selected objects can start out selected; join() deletes them, so never restore them.
    prev_selected = [o for o in context.selected_objects if o not in duplicates]
    prev_active = context.view_layer.objects.active
    try:
        for o in list(context.selected_objects):
            o.select_set(False)
        for d in duplicates:
            d.select_set(True)
        context.view_layer.objects.active = duplicates[0]
        bpy.ops.object.join()
        ref_obj = context.view_layer.objects.active
        ref_obj.name = ref_name
    finally:
        for o in list(context.selected_objects):
            o.select_set(False)
        for o in prev_selected:
            if o.name in bpy.data.objects:
                o.select_set(True)
        if prev_active and prev_active.name in bpy.data.objects:
            context.view_layer.objects.active = prev_active

    return ref_obj


def _find_anchor_equivalent(
    foreign_bone: int,
    target_part: PartConfig,
    all_parts: Sequence[PartConfig],
) -> Optional[int]:
    """Return the equivalent merged bone index inside `target_part` if `foreign_bone` is a shared anchor."""
    active = [p for p in all_parts if p.enabled]
    if len(active) < 2:
        return None
    base_part = active[0]

    if target_part is base_part:
        for other in active[1:]:
            if foreign_bone == other.bone_offset + other.anchor_self_bone:
                return other.anchor_base_bone
    else:
        if foreign_bone == target_part.anchor_base_bone:
            return target_part.bone_offset + target_part.anchor_self_bone
    return None


def _clean_foreign_weights_and_remap(
    obj: bpy.types.Object,
    target_part: PartConfig,
    all_parts: Sequence[PartConfig],
) -> int:
    """Fold shared anchor bone weights into `target_part`, drop residual foreign groups,
    normalize per-vertex weights, and remap `[offset, offset + count)` -> `[0, count)`.
    """
    own_start = target_part.bone_offset
    own_end = target_part.bone_offset + target_part.bone_count

    # 1. Fold any foreign shared anchor bone weights into target_part's equivalent anchor bone
    for vg in list(obj.vertex_groups):
        b = parse_numeric_vg_name(vg.name)
        if b is None or (own_start <= b < own_end):
            continue
        equiv = _find_anchor_equivalent(b, target_part, all_parts)
        if equiv is not None:
            dst_name = str(equiv)
            dst_vg = obj.vertex_groups.get(dst_name)
            if dst_vg is None:
                dst_vg = obj.vertex_groups.new(name=dst_name)
            _merge_vertex_group_weights(obj, src_vg=vg, dst_vg=dst_vg)
            obj.vertex_groups.remove(vg)

    # 2. Track vertices that had numeric weights before removing foreign groups
    had_numeric_weight = set()
    if any(
        (b := parse_numeric_vg_name(vg.name)) is not None and not (own_start <= b < own_end)
        for vg in obj.vertex_groups
    ):
        all_num_indices = {
            vg.index for vg in obj.vertex_groups if parse_numeric_vg_name(vg.name) is not None
        }
        for v in obj.data.vertices:
            if any(g.group in all_num_indices and g.weight > 1e-6 for g in v.groups):
                had_numeric_weight.add(v.index)

    # Remove remaining out-of-range numeric groups
    removed_any = False
    for vg in list(obj.vertex_groups):
        b = parse_numeric_vg_name(vg.name)
        if b is not None and not (own_start <= b < own_end):
            obj.vertex_groups.remove(vg)
            removed_any = True

    # 3. Renormalize numeric weights if foreign weights were removed;
    #    assign fallback anchor weight to any seam vertex left with 0 weight.
    if removed_any:
        numeric_vg_indices = {
            vg.index for vg in obj.vertex_groups if parse_numeric_vg_name(vg.name) is not None
        }
        fallback_vg = None
        active = [p for p in all_parts if p.enabled]
        if len(active) >= 2:
            if target_part is active[0]:
                fb_bone = active[1].anchor_base_bone
            else:
                fb_bone = target_part.bone_offset + target_part.anchor_self_bone
            fb_name = str(fb_bone)
            fallback_vg = obj.vertex_groups.get(fb_name)
        for v in obj.data.vertices:
            pairs = [(g.group, g.weight) for g in v.groups if g.group in numeric_vg_indices and g.weight > 1e-6]
            total = sum(w for _, w in pairs)
            if total > 1e-6:
                if abs(total - 1.0) > 1e-4:
                    inv = 1.0 / total
                    for g_idx, w in pairs:
                        obj.vertex_groups[g_idx].add([v.index], w * inv, "REPLACE")
            elif v.index in had_numeric_weight:
                if fallback_vg is None and len(active) >= 2:
                    fb_bone = (
                        active[1].anchor_base_bone
                        if target_part is active[0]
                        else target_part.bone_offset + target_part.anchor_self_bone
                    )
                    fallback_vg = obj.vertex_groups.new(name=str(fb_bone))
                if fallback_vg is not None:
                    fallback_vg.add([v.index], 1.0, "REPLACE")

    if own_start == 0:
        return 0

    mapping = {own_start + i: i for i in range(max(0, target_part.bone_count))}
    return remap_object_vertex_groups(obj, mapping)


def _split_mixed_object_by_part(
    obj: bpy.types.Object,
    active_parts: Sequence[PartConfig],
    vert_dom_part_idx: List[int],
    dominant_part_idx: int,
    vert_part_sets: Optional[List[set]] = None,
) -> List[Tuple[bpy.types.Object, PartConfig, int]]:
    """Split a mixed mesh object into one object per owning part using seam-aware face assignment.

    Vertices carrying weights from 2+ parts lie on the shared boundary loop between parts.
    Voting with pure (single-part) vertices first keeps every triangle touching the shared
    seam loop on its true owning side, preserving the original smooth boundary edge loop
    instead of zigzagging across triangulated seam strips.
    Returns list of `(new_obj, part_cfg, remapped_group_count)`.
    """
    mesh = obj.data
    part_face_indices: Dict[int, List[int]] = {}

    for poly in mesh.polygons:
        # Pass 1: vote using only pure (single-part) vertices so shared seam-loop
        # vertices do not pull adjacent triangles across the boundary.
        pure_votes: Dict[int, int] = {}
        if vert_part_sets is not None:
            for vi in poly.vertices:
                ps = vert_part_sets[vi]
                if len(ps) == 1:
                    p_idx = next(iter(ps))
                    pure_votes[p_idx] = pure_votes.get(p_idx, 0) + 1

        if pure_votes:
            chosen = max(
                pure_votes.items(),
                key=lambda kv: (kv[1], 1 if kv[0] == dominant_part_idx else 0),
            )[0]
        else:
            # Fallback: dominant-part vote across all vertices of the face
            votes: Dict[int, int] = {}
            for vi in poly.vertices:
                p_idx = vert_dom_part_idx[vi]
                if p_idx >= 0:
                    votes[p_idx] = votes.get(p_idx, 0) + 1
            if not votes:
                chosen = dominant_part_idx
            else:
                chosen = max(
                    votes.items(),
                    key=lambda kv: (kv[1], 1 if kv[0] == dominant_part_idx else 0),
                )[0]
        part_face_indices.setdefault(chosen, []).append(poly.index)

    created: List[Tuple[bpy.types.Object, PartConfig, int]] = []
    for p_idx, keep_faces in part_face_indices.items():
        part_cfg = active_parts[p_idx]
        keep_set = set(keep_faces)

        new_obj = obj.copy()
        new_obj.data = obj.data.copy()
        part_name = (part_cfg.name or "").strip() or f"Part{p_idx}"
        new_obj.name = part_name
        new_obj.data.name = part_name

        bm = bmesh.new()
        bm.from_mesh(new_obj.data)
        bm.faces.ensure_lookup_table()
        del_faces = [f for f in bm.faces if f.index not in keep_set]
        if del_faces:
            bmesh.ops.delete(bm, geom=del_faces, context="FACES")
        # Remove any orphan vertices not connected to remaining faces
        orphan_verts = [v for v in bm.verts if not v.link_faces]
        if orphan_verts:
            bmesh.ops.delete(bm, geom=orphan_verts, context="VERTS")
        bm.to_mesh(new_obj.data)
        bm.free()
        new_obj.data.update()

        remapped = _clean_foreign_weights_and_remap(new_obj, part_cfg, active_parts)
        created.append((new_obj, part_cfg, remapped))

    return created


def auto_unmerge_object_bones(
    obj: bpy.types.Object,
    all_parts: Sequence[PartConfig],
    select_foreign_verts: bool = True,
    split_mixed: bool = False,
) -> Tuple[str, Optional[PartConfig], int, int, List[Tuple[bpy.types.Object, PartConfig, int]]]:
    """Auto-classify `obj` by its per-vertex dominant merged bone and unmerge to local [0, N).

    - Single dominant part (including tiny residual anchor bleed like `타파츠 0v`):
      folds shared anchor weights into the owning part, cleans residual foreign weights,
      and remaps `[offset, offset + count)` -> `[0, count)`.
    - True mixed object (2+ parts each own >= 1 dominant vertex):
      - If `split_mixed` is False: leaves vertex groups intact and selects foreign vertices.
      - If `split_mixed` is True: splits into per-part objects via face-majority assignment,
        cleans/remaps each, and returns them in `split_results`.

    Returns `(status, dominant_part, remapped_group_count, foreign_vertex_count, split_results)`
    where `status` is `"unmerged"`, `"mixed"`, `"split"`, or `"empty"`.
    """
    if obj is None or obj.type != "MESH":
        return "empty", None, 0, 0, []

    active_parts = [p for p in all_parts if p.enabled]
    if not active_parts:
        return "empty", None, 0, 0, []

    vg_to_bone: Dict[int, int] = {}
    for vg in obj.vertex_groups:
        b = parse_numeric_vg_name(vg.name)
        if b is not None:
            vg_to_bone[vg.index] = b

    if not vg_to_bone:
        return "empty", None, 0, 0, []

    # Per-vertex dominant part classification + per-vertex active part set (for shared seam detection)
    n_verts = len(obj.data.vertices)
    vert_dom_part: List[int] = [-1] * n_verts
    vert_part_sets: List[set] = [set() for _ in range(n_verts)]
    part_vert_counts: Dict[int, int] = {}

    for v in obj.data.vertices:
        best_bone = -1
        best_w = 0.0
        pset = vert_part_sets[v.index]
        for g in v.groups:
            b = vg_to_bone.get(g.group)
            if b is None:
                continue
            if g.weight > best_w:
                best_w = g.weight
                best_bone = b
            if g.weight > 1e-4:
                for p_idx, part in enumerate(active_parts):
                    if part.bone_offset <= b < part.bone_offset + part.bone_count:
                        pset.add(p_idx)
                        break
        if best_bone >= 0 and best_w > 1e-6:
            for p_idx, part in enumerate(active_parts):
                if part.bone_offset <= best_bone < part.bone_offset + part.bone_count:
                    vert_dom_part[v.index] = p_idx
                    part_vert_counts[p_idx] = part_vert_counts.get(p_idx, 0) + 1
                    break

    if not part_vert_counts:
        return "empty", None, 0, 0, []

    ranked_parts = sorted(part_vert_counts.items(), key=lambda kv: kv[1], reverse=True)
    dom_p_idx = ranked_parts[0][0]
    dominant_part = active_parts[dom_p_idx]

    # Single dominant part (even if minor seam bleed existed on 0 dominant foreign verts!)
    if len(ranked_parts) == 1:
        remapped = _clean_foreign_weights_and_remap(obj, dominant_part, active_parts)
        return "unmerged", dominant_part, remapped, 0, []

    # True mixed object (2+ parts each have >= 1 dominant vertex)
    foreign_vert_indices = [
        vi for vi, p_idx in enumerate(vert_dom_part) if p_idx >= 0 and p_idx != dom_p_idx
    ]

    if split_mixed:
        split_results = _split_mixed_object_by_part(
            obj,
            active_parts,
            vert_dom_part,
            dom_p_idx,
            vert_part_sets=vert_part_sets,
        )
        return "split", dominant_part, sum(r for _, _, r in split_results), len(foreign_vert_indices), split_results

    if select_foreign_verts:
        for v in obj.data.vertices:
            v.select = False
        for vi in foreign_vert_indices:
            obj.data.vertices[vi].select = True
        obj.data.update()

    return "mixed", dominant_part, 0, len(foreign_vert_indices), []


def extract_dominant_bone_verts(
    obj: bpy.types.Object,
    bone_min: int = 0,
    bone_max: Optional[int] = None,
    subtract_offset: int = 0,
) -> List[Tuple[float, float, float, int, float]]:
    """Extract world-space `(x, y, z, local_bone_idx, dominant_weight)` for a mesh object.

    Only considers numeric vertex groups in `[bone_min, bone_max)` (if `bone_max` is set),
    subtracting `subtract_offset` to normalize merged indices back to local `[0, count)`.
    """
    if obj is None or obj.type != "MESH":
        return []

    vg_to_bone: Dict[int, int] = {}
    for vg in obj.vertex_groups:
        b = parse_numeric_vg_name(vg.name)
        if b is None or b < bone_min:
            continue
        if bone_max is not None and b >= bone_max:
            continue
        vg_to_bone[vg.index] = b - subtract_offset

    if not vg_to_bone:
        return []

    mw = obj.matrix_world
    result: List[Tuple[float, float, float, int, float]] = []
    for v in obj.data.vertices:
        best_bone = -1
        best_w = 0.0
        for g in v.groups:
            b = vg_to_bone.get(g.group)
            if b is not None and g.weight > best_w:
                best_w = g.weight
                best_bone = b
        if best_bone >= 0:
            co = mw @ v.co
            result.append((co.x, co.y, co.z, best_bone, best_w))
    return result


def _estimate_anchor_from_shared_verts(
    objs: Sequence[bpy.types.Object],
    base_bone_count: int,
    part_bone_offset: int,
    part_bone_count: int,
) -> Optional[Tuple[int, int]]:
    """For already-merged meshes, find the (base_bone, part_local_bone) pair that most
    frequently co-occurs on the *same* seam vertex (e.g. bone 5 & bone 51 -> (5, 4)).
    """
    if base_bone_count <= 0 or part_bone_offset <= 0 or part_bone_count <= 0:
        return None

    pair_scores: Dict[Tuple[int, int], float] = {}
    part_end = part_bone_offset + part_bone_count

    for obj in objs:
        if obj is None or obj.type != "MESH":
            continue
        vg_to_bone: Dict[int, int] = {}
        for vg in obj.vertex_groups:
            b = parse_numeric_vg_name(vg.name)
            if b is not None:
                vg_to_bone[vg.index] = b
        if not vg_to_bone:
            continue

        for v in obj.data.vertices:
            base_pairs = []
            part_pairs = []
            for g in v.groups:
                if g.weight <= 1e-4:
                    continue
                b = vg_to_bone.get(g.group)
                if b is None:
                    continue
                if 0 <= b < base_bone_count:
                    base_pairs.append((b, g.weight))
                elif part_bone_offset <= b < part_end:
                    part_pairs.append((b - part_bone_offset, g.weight))
            if base_pairs and part_pairs:
                for bb, bw in base_pairs:
                    for pb, pw in part_pairs:
                        key = (bb, pb)
                        pair_scores[key] = pair_scores.get(key, 0.0) + bw * pw

    if not pair_scores:
        return None
    return max(pair_scores.items(), key=lambda kv: kv[1])[0]


def auto_estimate_anchor_from_objects(
    base_objs,
    part_objs,
    seam_radius: float = 0.03,
    base_bone_count: Optional[int] = None,
    part_bone_count: Optional[int] = None,
    part_bone_offset: int = 0,
) -> Tuple[int, int, str]:
    """Estimate shared anchor bone pair `(base_local_bone, part_local_bone)`.

    Works for BOTH unmerged meshes (`0..base_count-1` vs `0..part_count-1`) AND
    already-merged meshes (`0..base_count-1` vs `part_offset..part_offset+part_count-1`)!
    """
    if isinstance(base_objs, bpy.types.Object):
        base_objs = [base_objs]
    if isinstance(part_objs, bpy.types.Object):
        part_objs = [part_objs]

    # 1. If meshes are already merged, same-vertex cross-part weight co-occurrence is exact!
    if base_bone_count and part_bone_count and part_bone_offset > 0:
        merged_candidates = [
            obj
            for obj in (list(base_objs) + list(part_objs))
            if _object_is_already_merged(obj, part_bone_offset, part_bone_count)
        ]
        if merged_candidates:
            shared = _estimate_anchor_from_shared_verts(
                merged_candidates,
                base_bone_count=base_bone_count,
                part_bone_offset=part_bone_offset,
                part_bone_count=part_bone_count,
            )
            if shared is not None:
                return shared[0], shared[1], "shared_vert"

    base_verts: List[Tuple[float, float, float, int, float]] = []
    for obj in base_objs:
        base_verts.extend(
            extract_dominant_bone_verts(obj, bone_min=0, bone_max=base_bone_count, subtract_offset=0)
        )

    # Check whether `part_objs` are already in merged bone space
    part_is_merged = False
    if part_bone_offset > 0:
        for obj in part_objs:
            if _object_is_already_merged(obj, part_bone_offset, part_bone_count or 0):
                part_is_merged = True
                break

    part_verts: List[Tuple[float, float, float, int, float]] = []
    for obj in part_objs:
        if part_is_merged and part_bone_count:
            part_verts.extend(
                extract_dominant_bone_verts(
                    obj,
                    bone_min=part_bone_offset,
                    bone_max=part_bone_offset + part_bone_count,
                    subtract_offset=part_bone_offset,
                )
            )
        else:
            part_verts.extend(
                extract_dominant_bone_verts(obj, bone_min=0, bone_max=part_bone_count, subtract_offset=0)
            )

    return estimate_anchor_bone_pair(base_verts, part_verts, seam_radius=seam_radius)
