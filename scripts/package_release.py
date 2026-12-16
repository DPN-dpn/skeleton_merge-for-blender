"""Clean release packager for skeleton_merge-for-blender.

Excludes __pycache__, *.pyc, *.md, tests/, scripts/, .git/, and other non-runtime files.
"""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path


ADDON_ROOT_NAME = "skeleton_merge-for-blender"
EXCLUDED_DIRS = {"__pycache__", ".git", ".github", "tests", "scripts", "build", "dist", ".pytest_cache"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".md", ".bak", ".zip"}


def build_release_zip(repo_root: Path, output_zip: Path) -> list[str]:
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    packaged: list[str] = []

    with zipfile.ZipFile(output_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in ("__init__.py", "LICENSE"):
            src = repo_root / rel
            if src.is_file():
                arc = f"{ADDON_ROOT_NAME}/{rel}"
                zf.write(src, arc)
                packaged.append(arc)

        source_dir = repo_root / "source"
        for path in sorted(source_dir.rglob("*")):
            if not path.is_file():
                continue
            if any(part in EXCLUDED_DIRS for part in path.parts):
                continue
            if path.suffix.lower() in EXCLUDED_SUFFIXES:
                continue
            rel = path.relative_to(repo_root).as_posix()
            arc = f"{ADDON_ROOT_NAME}/{rel}"
            zf.write(path, arc)
            packaged.append(arc)

    return packaged


def main() -> None:
    parser = argparse.ArgumentParser(description="Package Blender addon release zip.")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("build/skeleton_merge-for-blender.zip"),
        help="Output zip path",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    files = build_release_zip(repo_root, args.output)
    print(f"Packaged {len(files)} files -> {args.output}")
    for f in files:
        print(f"  {f}")


if __name__ == "__main__":
    main()
