"""Keep only chosen groups of an exported OBJ and renumber its vertices, UVs and normals (no MD imports).

MD 2026.1.219 ignores ImportExportOption.patternList (live A/B export, 2026-10-07: identical OBJ/FBX), so export.obj
`patterns` is applied to the staged OBJ: MD writes one group per pattern ("g <pattern name>"), trims such as buttons are
further groups, and internal shapes are free-form curve groups ("curv u0 u1 v1 v2 ...").
"""
from pathlib import Path


class ObjSubsetError(ValueError):
    def __init__(self, message):
        super().__init__(message)
        self.code = "invalid_arguments"


def _absolute(token, count):
    value = int(token)
    if value == 0 or abs(value) > count:
        raise ObjSubsetError("OBJ index out of range: " + token)
    return value if value > 0 else count + value + 1


def filter_groups(path, keep, keep_other_groups=False, pattern_groups=()):
    """Rewrite `path` with the groups in `keep` (plus non-pattern groups when keep_other_groups). Returns a summary."""
    path, keep, pattern_groups = Path(path), set(keep), set(pattern_groups)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    pools = {"v": [], "vt": [], "vn": []}
    header, segments, current = [], [], None
    for line in lines:
        head = line.split(None, 1)[0] if line.strip() else ""
        if head in pools:
            pools[head].append(line)
            continue
        if head == "g":
            current = (line[2:].strip(), [])
            segments.append(current)
            current[1].append(line)
        elif current is None:
            header.append(line)
        else:
            # Element lines carry absolute indices at this point of the file: resolve relative ones now.
            current[1].append(_resolve(line, head, {name: len(pool) for name, pool in pools.items()}))
    names = [name for name, _ in segments]
    missing = sorted(keep - set(names))
    if missing:
        raise ObjSubsetError("Patterns without a group in the exported OBJ: " + ", ".join(missing))
    kept = [(name, body) for name, body in segments
            if name in keep or (keep_other_groups and name not in pattern_groups)]
    used = {"v": set(), "vt": set(), "vn": set()}
    for _, body in kept:
        for line in body:
            for kind, index in _references(line):
                used[kind].add(index)
    remap = {kind: {old: new for new, old in enumerate(sorted(used[kind]), 1)} for kind in used}
    out = list(header)
    for kind in ("v", "vt", "vn"):
        out += [pools[kind][old - 1] for old in sorted(used[kind])]
    for _, body in kept:
        out += [_renumber(line, remap) for line in body]
    path.write_text("".join(out), encoding="utf-8")
    return {"groups_kept": [name for name, _ in kept], "groups_dropped": [name for name in names if name not in {n for n, _ in kept}],
            "vertices_before": len(pools["v"]), "vertices_after": len(used["v"]),
            "faces_after": sum(1 for _, body in kept for line in body if line.startswith("f "))}


def _fields(line):
    return line.split()


def _resolve(line, head, counts):
    """Turn relative (negative) indices of f/l/p/curv lines into absolute ones."""
    if head not in ("f", "l", "p", "curv"):
        return line
    parts = _fields(line)
    out = [parts[0]]
    for position, token in enumerate(parts[1:], 1):
        if head == "curv" and position <= 2:
            out.append(token)
            continue
        pieces = token.split("/")
        resolved = [str(_absolute(piece, counts[kind])) if piece else "" for piece, kind in zip(pieces, ("v", "vt", "vn"))]
        out.append("/".join(resolved))
    return " ".join(out) + "\n"


def _references(line):
    head = line.split(None, 1)[0] if line.strip() else ""
    if head not in ("f", "l", "p", "curv"):
        return
    parts = _fields(line)[1:]
    if head == "curv":
        parts = parts[2:]
    for token in parts:
        for piece, kind in zip(token.split("/"), ("v", "vt", "vn")):
            if piece:
                yield kind, int(piece)


def _renumber(line, remap):
    head = line.split(None, 1)[0] if line.strip() else ""
    if head not in ("f", "l", "p", "curv"):
        return line
    parts = _fields(line)
    out = [parts[0]]
    for position, token in enumerate(parts[1:], 1):
        if head == "curv" and position <= 2:
            out.append(token)
            continue
        out.append("/".join(str(remap[kind][int(piece)]) if piece else "" for piece, kind in zip(token.split("/"), ("v", "vt", "vn"))))
    return " ".join(out) + "\n"
