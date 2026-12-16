"""HLSL compute shader generators for ZZMI Skeleton Merge."""

from __future__ import annotations

from typing import List, Sequence, Tuple

from ...core.schema import PartConfig


def build_merge_bones_hlsl(
    active_parts: Sequence[PartConfig],
    skinned_secondary_indices: Sequence[int],
) -> str:
    """Generate a single-dispatch, zero-IniParams N-part ZZMI MergeBones.hlsl.

    - `t0 .. t<N-1>`: captured `vs-t0` bone buffers for each active part.
    - `u0`: merged skeleton in Base (part 0) coordinate frame.
    - `u1 .. u<M>`: merged skeleton in each skinned secondary part's coordinate frame.
    """
    n_parts = len(active_parts)
    if n_parts < 2:
        raise ValueError("MergeBones.hlsl 생성에는 최소 2개 파츠가 필요합니다.")

    total_rows = sum(p.row_count for p in active_parts)

    lines: List[str] = [
        "// Skeleton Merge for Blender - ZZMI Single-Dispatch Bone Matrix Merger",
    ]
    for i in range(n_parts):
        lines.append(f"Buffer<float4> t{i} : register(t{i});")
    lines.append("RWBuffer<float4> u0 : register(u0);")
    for u_slot, _p_idx in enumerate(skinned_secondary_indices, start=1):
        lines.append(f"RWBuffer<float4> u{u_slot} : register(u{u_slot});")

    lines.extend([
        "",
        "float3x3 Inverse3x3(float3x3 m)",
        "{",
        "    float a = m[0][0], b = m[0][1], c = m[0][2];",
        "    float d = m[1][0], e = m[1][1], f = m[1][2];",
        "    float g = m[2][0], h = m[2][1], i = m[2][2];",
        "    float det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g);",
        "    if (abs(det) < 1e-8)",
        "        return float3x3(1, 0, 0, 0, 1, 0, 0, 0, 1);",
        "    float inv = rcp(det);",
        "    return float3x3(",
        "        (e * i - f * h) * inv, (c * h - b * i) * inv, (b * f - c * e) * inv,",
        "        (f * g - d * i) * inv, (a * i - c * g) * inv, (c * d - a * f) * inv,",
        "        (d * h - e * g) * inv, (b * g - a * h) * inv, (a * e - b * d) * inv",
        "    );",
        "}",
        "",
        "float4 Rebase(",
        "    float4 s0, float4 s1, float4 s2,",
        "    float4 g0, float4 g1, float4 g2,",
        "    float4 b0, float4 b1, float4 b2,",
        "    uint row)",
        "{",
        "    float3x3 c = mul(float3x3(g0.xyz, g1.xyz, g2.xyz), Inverse3x3(float3x3(s0.xyz, s1.xyz, s2.xyz)));",
        "    float3x3 fr = mul(c, float3x3(b0.xyz, b1.xyz, b2.xyz));",
        "    float3 ft = mul(c, float3(b0.w, b1.w, b2.w) - float3(s0.w, s1.w, s2.w)) + float3(g0.w, g1.w, g2.w);",
        "    if (row == 0) return float4(fr[0], ft.x);",
        "    if (row == 1) return float4(fr[1], ft.y);",
        "    return float4(fr[2], ft.z);",
        "}",
        "",
        "float4 MergedRow(uint id)",
        "{",
    ])

    for i, part in enumerate(active_parts):
        r_start = part.row_offset
        r_end = r_start + part.row_count
        if i == 0:
            lines.extend([
                f"    if (id < {r_end})",
                "    {",
                f"        return t0[id - {r_start}];",
                "    }",
            ])
        else:
            s_row = part.anchor_self_bone * 3
            g_row = part.anchor_base_bone * 3
            lines.extend([
                f"    if (id < {r_end})",
                "    {",
                f"        uint local_row = id - {r_start};",
                "        uint base = local_row - local_row % 3;",
                f"        return Rebase(t{i}[{s_row}], t{i}[{s_row + 1}], t{i}[{s_row + 2}],",
                f"                      t0[{g_row}], t0[{g_row + 1}], t0[{g_row + 2}],",
                f"                      t{i}[base], t{i}[base + 1], t{i}[base + 2], local_row % 3);",
                "    }",
            ])

    lines.extend([
        "    return float4(0, 0, 0, 0);",
        "}",
        "",
        "[numthreads(64, 1, 1)]",
        "void main(uint3 dispatchThreadID : SV_DispatchThreadID)",
        "{",
        "    uint id = dispatchThreadID.x;",
        f"    if (id >= {total_rows}) return;",
        "    u0[id] = MergedRow(id);",
    ])

    if skinned_secondary_indices:
        lines.extend([
            "    uint row = id % 3;",
            "    uint base = id - row;",
            "    float4 m0 = MergedRow(base);",
            "    float4 m1 = MergedRow(base + 1);",
            "    float4 m2 = MergedRow(base + 2);",
        ])
        for u_slot, p_idx in enumerate(skinned_secondary_indices, start=1):
            part = active_parts[p_idx]
            r_start = part.row_offset
            r_end = r_start + part.row_count
            s_row = part.anchor_self_bone * 3
            g_row = part.anchor_base_bone * 3
            lines.extend([
                f"    if (id >= {r_start} && id < {r_end})",
                f"        u{u_slot}[id] = t{p_idx}[id - {r_start}];",
                "    else",
                f"        u{u_slot}[id] = Rebase(t0[{g_row}], t0[{g_row + 1}], t0[{g_row + 2}],",
                f"                               t{p_idx}[{s_row}], t{p_idx}[{s_row + 1}], t{p_idx}[{s_row + 2}],",
                "                               m0, m1, m2, row);",
            ])

    lines.append("}")
    return "\n".join(lines) + "\n"


SKINNING_HLSL = """\
// Skeleton Merge for Blender - ZZMI Linear Blend Skinning
// IniParams[0].x = vertex_count

Texture1D<float4> IniParams : register(t120);
Buffer<float4> t0 : register(t0);
Buffer<float> t1 : register(t1);
Buffer<float> t2 : register(t2);
RWBuffer<float> u0 : register(u0);

[numthreads(64, 1, 1)]
void main(uint3 thread_id : SV_DispatchThreadID)
{
    uint id = thread_id.x;
    uint vertex_count = (uint)(IniParams[0].x + 0.5);
    if (id >= vertex_count)
        return;

    uint base10 = id * 10;
    float3 position = float3(t1[base10], t1[base10 + 1], t1[base10 + 2]);
    float3 normal   = float3(t1[base10 + 3], t1[base10 + 4], t1[base10 + 5]);
    float4 tangent  = float4(t1[base10 + 6], t1[base10 + 7], t1[base10 + 8], t1[base10 + 9]);

    uint base8 = id * 8;
    float4 weights = float4(t2[base8], t2[base8 + 1], t2[base8 + 2], t2[base8 + 3]);
    int4 indices = int4(
        asint(t2[base8 + 4]),
        asint(t2[base8 + 5]),
        asint(t2[base8 + 6]),
        asint(t2[base8 + 7])
    );

    int4 row0_idx = indices * 3;
    float4 row0 = weights.x * t0.Load(row0_idx.x)
                + weights.y * t0.Load(row0_idx.y)
                + weights.z * t0.Load(row0_idx.z)
                + weights.w * t0.Load(row0_idx.w);

    float4 row1 = weights.x * t0.Load(row0_idx.x + 1)
                + weights.y * t0.Load(row0_idx.y + 1)
                + weights.z * t0.Load(row0_idx.z + 1)
                + weights.w * t0.Load(row0_idx.w + 1);

    float4 row2 = weights.x * t0.Load(row0_idx.x + 2)
                + weights.y * t0.Load(row0_idx.y + 2)
                + weights.z * t0.Load(row0_idx.z + 2)
                + weights.w * t0.Load(row0_idx.w + 2);

    float4 p = float4(position, 1.0);
    float3 out_pos = float3(dot(p, row0), dot(p, row1), dot(p, row2));
    float3 out_nrm = float3(dot(normal, row0.xyz), dot(normal, row1.xyz), dot(normal, row2.xyz));
    float3 out_tan = float3(dot(tangent.xyz, row0.xyz), dot(tangent.xyz, row1.xyz), dot(tangent.xyz, row2.xyz));

    u0[base10]     = out_pos.x;
    u0[base10 + 1] = out_pos.y;
    u0[base10 + 2] = out_pos.z;
    u0[base10 + 3] = out_nrm.x;
    u0[base10 + 4] = out_nrm.y;
    u0[base10 + 5] = out_nrm.z;
    u0[base10 + 6] = out_tan.x;
    u0[base10 + 7] = out_tan.y;
    u0[base10 + 8] = out_tan.z;
    u0[base10 + 9] = tangent.w;
}
"""
