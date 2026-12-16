"""Line-preserving XXMI INI parser, backup helper, and marker-based cleaner."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple


BLOCK_BEGIN_PREFIX = "; >>> SKELETON_MERGE"
BLOCK_END_PREFIX = "; <<< SKELETON_MERGE"
INLINE_INJECT_TAG = "; [SM_INJECT]"
INLINE_ORIG_PREFIX = "; [SM_ORIG] "

SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
KV_RE = re.compile(r"^\s*([^=;\s][^=]*?)\s*=\s*(.*?)\s*$")


@dataclass
class IniSection:
    """A single `[Section]` with its original lines preserved."""

    name: str
    start_line: int  # 0-based index of header line
    end_line: int    # exclusive end index
    lines: List[str] = field(default_factory=list)

    @property
    def name_lower(self) -> str:
        return self.name.lower()

    def get_value(self, key: str) -> Optional[str]:
        target = key.strip().lower()
        for line in self.lines[1:]:
            stripped = line.strip()
            if not stripped or stripped.startswith(";"):
                continue
            m = KV_RE.match(line)
            if m and m.group(1).strip().lower() == target:
                return m.group(2).strip()
        return None

    def iter_kv(self):
        for idx, line in enumerate(self.lines[1:], start=1):
            stripped = line.strip()
            if not stripped or stripped.startswith(";"):
                continue
            m = KV_RE.match(line)
            if m:
                yield idx, m.group(1).strip(), m.group(2).strip()


def read_ini_text(ini_path: str | Path) -> str:
    path = Path(ini_path)
    for enc in ("utf-8-sig", "utf-8", "cp949", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def write_ini_text(ini_path: str | Path, text: str) -> None:
    Path(ini_path).write_text(text, encoding="utf-8", newline="\n")


def backup_ini_file(ini_path: str | Path) -> Optional[Path]:
    """Create `<name>.ini.skelmerge.bak` once if it does not already exist."""
    src = Path(ini_path)
    if not src.is_file():
        return None
    bak = src.with_name(src.name + ".skelmerge.bak")
    if not bak.exists():
        shutil.copy2(src, bak)
    return bak


def parse_ini_sections(lines: List[str]) -> List[IniSection]:
    """Parse raw INI lines into a list of `IniSection` objects."""
    sections: List[IniSection] = []
    cur_name: Optional[str] = None
    cur_start = 0

    for idx, line in enumerate(lines):
        m = SECTION_RE.match(line)
        if m:
            if cur_name is not None:
                sections.append(IniSection(cur_name, cur_start, idx, lines[cur_start:idx]))
            cur_name = m.group(1).strip()
            cur_start = idx

    if cur_name is not None:
        sections.append(IniSection(cur_name, cur_start, len(lines), lines[cur_start:]))

    return sections


def strip_injected_markers(text: str) -> str:
    """Remove all Skeleton Merge injected blocks/lines and restore `; [SM_ORIG] ` lines."""
    raw_lines = text.splitlines()
    cleaned: List[str] = []
    in_block = False

    for line in raw_lines:
        stripped = line.strip()
        if stripped.startswith(BLOCK_BEGIN_PREFIX):
            in_block = True
            continue
        if stripped.startswith(BLOCK_END_PREFIX):
            in_block = False
            continue
        if in_block:
            continue

        if INLINE_INJECT_TAG in line:
            continue

        # Restore commented original line while preserving leading indentation
        orig_pos = line.find(INLINE_ORIG_PREFIX)
        if orig_pos >= 0 and line[:orig_pos].strip() == "":
            restored = line[:orig_pos] + line[orig_pos + len(INLINE_ORIG_PREFIX):]
            cleaned.append(restored)
            continue

        cleaned.append(line)

    # Collapse excessive trailing blank lines
    while len(cleaned) >= 2 and cleaned[-1].strip() == "" and cleaned[-2].strip() == "":
        cleaned.pop()

    return "\n".join(cleaned) + ("\n" if text.endswith("\n") else "")


def find_section(sections: List[IniSection], name: str) -> Optional[IniSection]:
    target = name.strip().lower()
    for sec in sections:
        if sec.name_lower == target:
            return sec
    return None


def get_resource_filename(sections: List[IniSection], resource_name: str) -> Optional[str]:
    sec = find_section(sections, resource_name)
    if sec is None:
        return None
    return sec.get_value("filename")


def resolve_ini_path(path_or_dir: str | Path) -> Optional[Path]:
    """Resolve a `.ini` file path. If a directory is given, pick the best mod `.ini` inside it.

    Priority when scanning a directory:
    1. `.ini` containing `SKELETON_MERGE_META` (A-type)
    2. `.ini` containing `copy vs-t0` (B-type skeleton merge)
    3. `.ini` containing `DRAW_TYPE == 1` (standard ZZMI mod INI)
    4. Any other non-disabled `.ini` in the folder
    """
    p = Path(path_or_dir)
    if p.is_file():
        return p
    if not p.is_dir():
        return None

    candidates = sorted(
        f for f in p.iterdir()
        if f.is_file()
        and f.suffix.lower() == ".ini"
        and f.name.lower() != "desktop.ini"
        and not f.name.lower().startswith("disabled")
    )
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]

    best_file: Optional[Path] = None
    best_score = -1
    for cand in candidates:
        try:
            text = read_ini_text(cand)
        except OSError:
            continue
        score = 0
        if "SKELETON_MERGE_META" in text:
            score = 300
        elif "copy vs-t0" in text.lower():
            score = 200
        elif "DRAW_TYPE == 1" in text.upper():
            score = 100
        # Slight tie-breaker toward larger main mod INI
        score = score * 1000000 + min(len(text), 999999)
        if score > best_score:
            best_score = score
            best_file = cand

    return best_file or candidates[0]
