"""Pure-Python bone offset math, remap tables, and anchor bone estimation."""

from __future__ import annotations

import math
import struct
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .schema import PartConfig


def compute_bone_offsets(bone_counts: Sequence[int]) -> List[int]:
    """Return contiguous starting bone offsets for a sequence of part bone counts."""
    offsets: List[int] = []
    running = 0
    for count in bone_counts:
        offsets.append(running)
        running += max(0, int(count))
    return offsets


def build_merge_remap(bone_count: int, bone_offset: int) -> Dict[int, int]:
    """Map local bone indices [0, bone_count) to merged indices [offset, offset + count)."""
    return {i: i + bone_offset for i in range(max(0, int(bone_count)))}


def is_already_merged(bone_indices: Iterable[int], bone_offset: int, bone_count: int) -> bool:
    """Return True if a part's bone indices are already in merged space.

    When `bone_count > bone_offset` (e.g. Lower 47 -> Upper 100), the local range
    [0, count) overlaps the merged range [offset, offset + count), so a single
    index `>= bone_offset` does not prove that the object was already shifted.
    """
    if bone_offset <= 0:
        return False
    indices = list(bone_indices)
    if not indices:
        return False
    return max(indices) >= max(bone_offset, bone_count) or min(indices) >= bone_offset


def build_unmerge_remap(part: PartConfig) -> Dict[int, int]:
    """Map merged bone indices belonging to `part` back to local [0, bone_count)."""
    return {
        part.bone_offset + i: i
        for i in range(max(0, int(part.bone_count)))
    }


def classify_merged_bone(
    bone_index: int,
    parts: Sequence[PartConfig],
) -> Optional[Tuple[int, PartConfig, int]]:
    """Find which part owns `bone_index` in merged space.

    Returns (part_list_index, PartConfig, local_bone_index) or None.
    """
    for idx, part in enumerate(parts):
        if not part.enabled:
            continue
        start = part.bone_offset
        end = start + part.bone_count
        if start <= bone_index < end:
            return idx, part, bone_index - start
    return None


def classify_object_part_weights(
    bone_weight_totals: Dict[int, float],
    parts: Sequence[PartConfig],
    min_weight: float = 1e-5,
) -> Tuple[Optional[PartConfig], List[PartConfig]]:
    """Classify a mesh object's active merged bone weights into owning skeleton part(s).

    Returns `(dominant_part, all_used_parts)` ordered by descending total weight.
    If `len(all_used_parts) == 1`, the object cleanly belongs to a single part and can
    be unmerged with zero bone-index collision.
    If `len(all_used_parts) > 1`, the object has weights spanning multiple parts (mixed).
    """
    part_totals: Dict[int, float] = defaultdict(float)
    active_parts = [p for p in parts if p.enabled]
    for bone_idx, total_w in bone_weight_totals.items():
        if total_w <= min_weight:
            continue
        for p_idx, part in enumerate(active_parts):
            if part.bone_offset <= bone_idx < part.bone_offset + part.bone_count:
                part_totals[p_idx] += total_w
                break

    if not part_totals:
        return None, []

    ranked = sorted(part_totals.items(), key=lambda item: item[1], reverse=True)
    used_parts = [active_parts[p_idx] for p_idx, _ in ranked]
    return used_parts[0], used_parts


def extract_part_match_tokens(parts: Sequence[PartConfig]) -> List[str]:
    """Build lowercase matching tokens from active merged part names (and stripped common prefix).

    Example: `[DracaeneLower, DracaeneUpper]` -> `['dracaenelower', 'dracaeneupper', 'lower', 'upper']`.
    Does NOT match unrelated parts like `DracaeneHairA` or `HairB`.
    """
    active = [p for p in parts if p.enabled and p.name.strip()]
    if not active:
        return []

    raw_names = [p.name.strip().lower() for p in active]
    tokens = set(raw_names)

    # Strip shared character prefix (e.g. "dracaene" from "dracaenelower" / "dracaeneupper")
    if len(raw_names) >= 2:
        prefix = raw_names[0]
        for nm in raw_names[1:]:
            while prefix and not nm.startswith(prefix):
                prefix = prefix[:-1]
        if len(prefix) >= 3:
            for nm in raw_names:
                suffix = nm[len(prefix):].lstrip("_ -")
                if len(suffix) >= 3:
                    tokens.add(suffix)

    return sorted(tokens, key=len, reverse=True)


def names_match_merged_parts(candidate_names: Sequence[str], tokens: Sequence[str]) -> bool:
    """Return True if any object/collection name matches any merged part token."""
    if not tokens:
        return False
    for raw in candidate_names:
        low = (raw or "").strip().lower()
        if not low:
            continue
        for tok in tokens:
            if tok in low:
                return True
    return False


def read_max_bone_from_blend_buf(
    buf_path: str | Path,
    stride: int = 32,
) -> Optional[int]:
    """Scan a ZZMI Blend.buf (4x float32 weights + 4x uint32 indices) for max used bone index.

    Returns `max_bone_index + 1` (bone count), or None if file is missing/invalid.
    """
    path = Path(buf_path)
    if not path.is_file() or stride < 32:
        return None
    data = path.read_bytes()
    if len(data) < stride:
        return None

    max_idx = -1
    total_verts = len(data) // stride
    for i in range(total_verts):
        base = i * stride
        w0, w1, w2, w3, b0, b1, b2, b3 = struct.unpack_from("<4f4I", data, base)
        for w, b in ((w0, b0), (w1, b1), (w2, b2), (w3, b3)):
            if w > 1e-6 and b < 4096:
                if b > max_idx:
                    max_idx = b
    if max_idx < 0:
        return None
    return max_idx + 1


def estimate_anchor_bone_pair(
    base_verts: Sequence[Tuple[float, float, float, int, float]],
    part_verts: Sequence[Tuple[float, float, float, int, float]],
    seam_radius: float = 0.03,
) -> Tuple[int, int, str]:
    """Estimate the best shared anchor bone pair (base_bone, part_bone).

    Each vertex tuple is `(x, y, z, dominant_bone_index, dominant_weight)` in world space.
    Uses a spatial hash grid to find seam vertices between the two meshes and tallies
    co-occurring dominant bones. Falls back to closest weighted bone centroids when
    the meshes do not physically touch.

    Returns `(base_bone, part_bone, method_tag)` where `method_tag` is `"seam"`,
    `"centroid"`, or `"default"`.
    """
    if not base_verts or not part_verts:
        return 0, 0, "default"

    cell_size = max(seam_radius, 1e-4)
    inv_cell = 1.0 / cell_size
    r2 = seam_radius * seam_radius

    grid: Dict[Tuple[int, int, int], List[int]] = defaultdict(list)
    for idx, (x, y, z, bone, weight) in enumerate(base_verts):
        if bone < 0 or weight <= 1e-6:
            continue
        cx = math.floor(x * inv_cell)
        cy = math.floor(y * inv_cell)
        cz = math.floor(z * inv_cell)
        grid[(cx, cy, cz)].append(idx)

    pair_scores: Dict[Tuple[int, int], float] = defaultdict(float)

    for px, py, pz, p_bone, p_weight in part_verts:
        if p_bone < 0 or p_weight <= 1e-6:
            continue
        cx = math.floor(px * inv_cell)
        cy = math.floor(py * inv_cell)
        cz = math.floor(pz * inv_cell)

        best_dist2 = r2
        best_base_bone = -1
        best_base_w = 0.0

        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    bucket = grid.get((cx + dx, cy + dy, cz + dz))
                    if not bucket:
                        continue
                    for b_idx in bucket:
                        bx, by, bz, b_bone, b_weight = base_verts[b_idx]
                        ddx = px - bx
                        ddy = py - by
                        ddz = pz - bz
                        d2 = ddx * ddx + ddy * ddy + ddz * ddz
                        if d2 <= best_dist2:
                            best_dist2 = d2
                            best_base_bone = b_bone
                            best_base_w = b_weight

        if best_base_bone >= 0:
            dist_factor = 1.0 / (1.0 + math.sqrt(best_dist2) / cell_size)
            pair_scores[(best_base_bone, p_bone)] += p_weight * best_base_w * dist_factor

    if pair_scores:
        best_pair = max(pair_scores.items(), key=lambda item: item[1])[0]
        return best_pair[0], best_pair[1], "seam"

    # Fallback: closest weighted bone centroids
    base_centroids = _compute_bone_centroids(base_verts)
    part_centroids = _compute_bone_centroids(part_verts)
    if not base_centroids or not part_centroids:
        return 0, 0, "default"

    best_pair = (0, 0)
    best_d2 = float("inf")
    for b_bone, (bx, by, bz, _) in base_centroids.items():
        for p_bone, (px, py, pz, _) in part_centroids.items():
            d2 = (bx - px) ** 2 + (by - py) ** 2 + (bz - pz) ** 2
            if d2 < best_d2:
                best_d2 = d2
                best_pair = (b_bone, p_bone)
    return best_pair[0], best_pair[1], "centroid"


def _compute_bone_centroids(
    verts: Sequence[Tuple[float, float, float, int, float]],
) -> Dict[int, Tuple[float, float, float, float]]:
    accum: Dict[int, List[float]] = {}
    for x, y, z, bone, weight in verts:
        if bone < 0 or weight <= 1e-6:
            continue
        entry = accum.get(bone)
        if entry is None:
            accum[bone] = [x * weight, y * weight, z * weight, weight]
        else:
            entry[0] += x * weight
            entry[1] += y * weight
            entry[2] += z * weight
            entry[3] += weight
    result: Dict[int, Tuple[float, float, float, float]] = {}
    for bone, (sx, sy, sz, sw) in accum.items():
        if sw > 1e-6:
            result[bone] = (sx / sw, sy / sw, sz / sw, sw)
    return result
