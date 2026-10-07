"""Vectorized Wavefront OBJ loader for the offline fit analyses (numpy only, no geometry libraries).

Reads positions, UVs and faces (fan-triangulated) with their `g` group. Every numeric block is
parsed in one numpy call; token counts per line are checked so a malformed record is an error
instead of a silently shifted array. Normals are counted for reference validation but not loaded.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import warnings

import numpy as np

MAX_BYTES = 512 * 1024 * 1024
WHITESPACE = (32, 9, 11, 12)


@dataclass
class ObjMesh:
    path: str
    vertices: np.ndarray        # (V, 3) float64
    uvs: np.ndarray             # (U, 2) float64, U may be 0
    tri_v: np.ndarray           # (T, 3) int64 position indices
    tri_vt: np.ndarray | None   # (T, 3) int64 UV indices, None when faces carry no UVs
    tri_group: np.ndarray       # (T,) int32 index into group_names
    group_names: list[str]
    normal_count: int

    def group_index(self, name: str) -> int | None:
        return self.group_names.index(name) if name in self.group_names else None

    def group_face_counts(self) -> dict[str, int]:
        counts = np.bincount(self.tri_group, minlength=len(self.group_names))
        return {name: int(count) for name, count in zip(self.group_names, counts)}


def _line_starts(buffer: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    ends = np.flatnonzero(buffer == 10)
    if not len(buffer) or buffer[-1] != 10:
        ends = np.append(ends, len(buffer))
    starts = np.concatenate(([0], ends[:-1] + 1))
    return starts, ends


def _char_at(buffer: np.ndarray, positions: np.ndarray, ends: np.ndarray) -> np.ndarray:
    """Byte at each position, 10 (newline) where the position is at or past the line end."""
    inside = positions < ends
    out = np.full(len(positions), 10, dtype=np.uint8)
    out[inside] = buffer[positions[inside]]
    return out


def _token_counts(blob: bytes, lines: int) -> np.ndarray:
    """Whitespace-separated token count per newline-terminated line of blob."""
    data = np.frombuffer(blob, dtype=np.uint8)
    word = ~np.isin(data, (32, 9, 10, 13, 11, 12))
    starts = word & ~np.concatenate(([False], word[:-1]))
    line_of = np.cumsum(data == 10) - (data == 10)
    return np.bincount(line_of[starts], minlength=lines)[:lines]


def _numbers(blob: bytes, dtype, expected: int, what: str) -> np.ndarray:
    with warnings.catch_warnings():
        # np.fromstring warns (instead of raising) when it stops at unparsable text; the length check
        # below turns that into an error.
        warnings.simplefilter("ignore", DeprecationWarning)
        values = np.fromstring(blob, dtype=dtype, sep=" ") if blob else np.zeros(0, dtype=dtype)
    if len(values) != expected:
        raise ValueError(f"malformed OBJ {what} records (parsed {len(values)} of {expected} numbers)")
    return values


def _block(lines: list[bytes], skip: int) -> bytes:
    """Join record remainders (tag stripped) into one newline-separated blob; inline comments removed."""
    blob = b"\n".join(line[skip:] for line in lines) + b"\n"
    if b"#" in blob:
        blob = b"\n".join(line.split(b"#", 1)[0] for line in blob.split(b"\n")[:-1]) + b"\n"
    return blob


def _vectors(lines: list[bytes], skip: int, width: int, min_count: int, what: str) -> np.ndarray:
    if not lines:
        return np.zeros((0, width))
    blob = _block(lines, skip)
    counts = _token_counts(blob, len(lines))
    if counts.min() < min_count:
        raise ValueError(f"OBJ {what} record with fewer than {min_count} values")
    values = _numbers(blob, np.float64, int(counts.sum()), what)
    if not np.isfinite(values).all():
        raise ValueError(f"nonfinite OBJ {what} coordinate")
    offsets = np.concatenate(([0], np.cumsum(counts)[:-1]))
    take = np.minimum(np.arange(width)[None, :], counts[:, None] - 1)
    out = values[offsets[:, None] + take]
    if width == 2:
        out[counts < 2, 1] = 0.0
    elif width == 3:
        homogeneous = (counts == 4) | (counts == 7)
        if homogeneous.any():
            w = values[offsets[homogeneous] + 3]
            if (w == 0).any():
                raise ValueError("homogeneous OBJ vertex has zero w")
            out[homogeneous] /= w[:, None]
    return out


def _resolve(raw: np.ndarray, defined_before: np.ndarray, total: int, what: str) -> np.ndarray:
    if (raw == 0).any():
        raise ValueError(f"OBJ {what} index must not be zero")
    index = np.where(raw > 0, raw - 1, defined_before + raw)
    if (index < 0).any() or (index >= total).any():
        raise ValueError(f"OBJ {what} index out of range")
    return index


def _faces(lines: list[bytes], face_lines: np.ndarray, kind_lines: dict, totals: dict):
    blob = _block(lines, 1)
    corners = _token_counts(blob, len(lines))
    if corners.min() < 3:
        raise ValueError("OBJ face with fewer than three corners")
    first = blob.split(None, 1)[0]
    slashes, double = first.count(b"/"), b"//" in first
    fields = 2 if double else slashes + 1
    if fields > 3 or blob.count(b"/") != int(corners.sum()) * slashes or (double and blob.count(b"//") != int(corners.sum())):
        raise ValueError("OBJ faces mix corner formats (v, v/vt, v/vt/vn, v//vn); unsupported")
    flat = blob.replace(b"//", b" ").replace(b"/", b" ")
    values = _numbers(flat, np.int64, int(corners.sum()) * fields, "face").reshape(-1, fields)
    face_of_corner = np.repeat(np.arange(len(lines)), corners)
    before = {key: np.searchsorted(kind_lines[key], face_lines)[face_of_corner] for key in ("v", "vt", "vn")}
    v = _resolve(values[:, 0], before["v"], totals["v"], "vertex")
    vt = _resolve(values[:, 1], before["vt"], totals["vt"], "UV") if fields >= 2 and not double else None
    normal_column = 1 if double else 2 if fields == 3 else None
    if normal_column is not None:
        _resolve(values[:, normal_column], before["vn"], totals["vn"], "normal")
    # Fan triangulation (c0, ci, ci+1) of every polygon.
    fans = corners - 2
    face_of_tri = np.repeat(np.arange(len(lines)), fans)
    start = np.concatenate(([0], np.cumsum(corners)[:-1]))[face_of_tri]
    local = np.arange(int(fans.sum())) - np.repeat(np.concatenate(([0], np.cumsum(fans)[:-1])), fans)
    picks = np.stack([start, start + local + 1, start + local + 2], axis=1)
    return v[picks], (vt[picks] if vt is not None else None), face_of_tri


def read_obj(path) -> ObjMesh:
    path = Path(path).expanduser().resolve()
    if path.suffix.lower() != ".obj" or not path.is_file():
        raise ValueError(f"not an OBJ file: {path}")
    size = path.stat().st_size
    if not 0 < size <= MAX_BYTES:
        raise ValueError("OBJ must be nonempty and at most 512 MiB")
    data = path.read_bytes().replace(b"\r", b"")
    if b"\\\n" in data:
        raise ValueError("continued OBJ records are unsupported")
    buffer = np.frombuffer(data, dtype=np.uint8)
    starts, ends = _line_starts(buffer)
    if np.isin(_char_at(buffer, starts, ends), WHITESPACE).any():
        data = b"\n".join(line.lstrip() for line in data.split(b"\n"))
        buffer = np.frombuffer(data, dtype=np.uint8)
        starts, ends = _line_starts(buffer)
    c0, c1, c2 = (_char_at(buffer, starts + k, ends) for k in range(3))
    space1, space2 = np.isin(c1, WHITESPACE), np.isin(c2, WHITESPACE)
    kinds = {
        "v": (c0 == ord("v")) & space1,
        "vt": (c0 == ord("v")) & (c1 == ord("t")) & space2,
        "vn": (c0 == ord("v")) & (c1 == ord("n")) & space2,
        "f": (c0 == ord("f")) & space1,
        "g": (c0 == ord("g")) & (space1 | (c1 == 10)),
    }
    lines = data.split(b"\n")
    kind_lines = {key: np.flatnonzero(mask) for key, mask in kinds.items()}
    totals = {key: len(kind_lines[key]) for key in ("v", "vt", "vn")}
    vertices = _vectors([lines[i] for i in kind_lines["v"]], 1, 3, 3, "vertex")
    uvs = _vectors([lines[i] for i in kind_lines["vt"]], 2, 2, 1, "UV")
    face_lines = kind_lines["f"]
    if not len(vertices) or not len(face_lines):
        raise ValueError("OBJ contains no mesh (vertices and faces required)")
    tri_v, tri_vt, face_of_tri = _faces([lines[i] for i in face_lines], face_lines, kind_lines, totals)
    raw_names = [lines[i][1:].split(b"#", 1)[0].strip().decode("utf-8", "replace") or "(default)" for i in kind_lines["g"]]
    group_names = list(dict.fromkeys(["(default)"] + raw_names))
    lookup = np.array([group_names.index(name) for name in raw_names] or [0], dtype=np.int32)
    slot = np.searchsorted(kind_lines["g"], face_lines) - 1
    face_group = np.where(slot >= 0, lookup[np.maximum(slot, 0)], 0).astype(np.int32)
    tri_group = face_group[face_of_tri]
    used = np.unique(tri_group)
    # Drop the implicit default group when every face sits in a named group.
    if 0 not in used:
        group_names = group_names[1:]
        tri_group = tri_group - 1
    return ObjMesh(str(path), vertices, uvs, tri_v, tri_vt, tri_group, group_names, totals["vn"])


def connected_labels(pairs: np.ndarray, count: int) -> np.ndarray:
    """Connected-component label (smallest member index) per node for an undirected edge list.

    Vectorized hook-and-compress: every root hooks to the smallest neighbouring root, then pointer
    jumping flattens the forest; repeats until no edge joins two roots."""
    parent = np.arange(count)
    pairs = np.asarray(pairs, dtype=np.int64).reshape(-1, 2)
    while True:
        while True:
            jumped = parent[parent]
            if np.array_equal(jumped, parent):
                break
            parent = jumped
        a, b = parent[pairs[:, 0]], parent[pairs[:, 1]]
        differ = a != b
        if not differ.any():
            return parent
        low, high = np.minimum(a[differ], b[differ]), np.maximum(a[differ], b[differ])
        np.minimum.at(parent, high, low)
