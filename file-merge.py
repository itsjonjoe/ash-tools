#!/usr/bin/env python3
"""
file-merge.py

Two ways to use:

1) HERE MODE (default)
   - cd into a leaf folder (contains .md files) and run:
       python ../../Tools/file-merge.py --type Character --write
     -> creates ../<FolderName>.md

2) BATCH MODE
   - run once from anywhere:
       python Tools/file-merge.py --batch "World Building/Characters" --type Character --write
     -> finds every leaf folder under the batch root that has .md files at depth=1
        and creates a sibling <FolderName>.md for each.

Notes:
- Headings are the exact filenames (minus .md); numbering preserved.
- Frontmatter includes title, type, tags, sections, source_dir (relative to project root),
  canon_version (from canon_compilation.txt), compiled_on.
- By default it's a dry run; add --write to actually save files.
"""

from __future__ import annotations
import argparse
import datetime as dt
import re
from pathlib import Path
from typing import List


# ---------- Helpers ----------

def natural_key(s: str):
    """Sort strings in natural order: 1, 2, 10 instead of 1, 10, 2."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def strip_frontmatter_and_h1(text: str) -> str:
    """Strip YAML frontmatter at top and a single leading H1."""
    # Remove YAML frontmatter if present
    if text.startswith("---"):
        parts = text.splitlines()
        try:
            # find closing '---' after the first line
            end_idx = parts[1:].index("---") + 1
            parts = parts[end_idx + 1 :]
            text = "\n".join(parts)
        except ValueError:
            pass  # malformed or no closing ---; leave as-is

    # Drop a single leading H1 line like '# Title' (but not '##')
    lines = text.splitlines()
    if lines and re.match(r"^#[^#].*$", lines[0].strip()):
        lines = lines[1:]
    return "\n".join(lines).lstrip("\n")


def find_project_root(start: Path) -> Path:
    """Climb upward until a 'Tools' directory is found; default to start if not."""
    p = start
    while p != p.parent:
        if (p / "Tools").exists():
            return p
        p = p.parent
    return start


def read_canon_version(project_root: Path) -> str:
    canon = project_root / "canon_compilation.txt"
    if not canon.is_file():
        return "unknown"
    try:
        txt = canon.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return "unknown"
    m = re.search(r'"canon_version"\s*:\s*"([^"]+)"', txt)
    return m.group(1) if m else "unknown"


def list_md_files_one_level(folder: Path) -> List[Path]:
    return sorted(
        [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".md" and not p.name.startswith(".")],
        key=lambda p: natural_key(p.name),
    )


def build_frontmatter(title: str, kind: str, tags: List[str], canon_version: str, sections: List[str], source_dir_rel: str) -> str:
    lines = [
        "---",
        f"title: {title}",
        f"type: {kind}",
        f"tags: [{', '.join(tags)}]",
        f"canon_version: {canon_version}",
        "sections:",
    ]
    lines += [f'  - "{s}"' for s in sections]
    lines.append(f'source_dir: "{source_dir_rel}"')
    compiled_on = dt.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    lines.append(f'compiled_on: "{compiled_on}"')
    lines.append("---")
    lines.append("")  # blank line after frontmatter
    return "\n".join(lines)


def merge_folder(folder: Path, project_root: Path, default_type: str, write: bool) -> Path | None:
    """Merge all .md files in a folder into a sibling <FolderName>.md. Return output path if merged."""
    files = list_md_files_one_level(folder)
    if not files:
        return None

    item = folder.name
    out_path = folder.parent / f"{item}.md"
    sections = [f.stem for f in files]

    # Determine type & tags
    kind = default_type  # e.g., "Character"
    tags = [kind]

    canon_version = read_canon_version(project_root)
    # source_dir relative to project root
    try:
        src_rel = folder.relative_to(project_root).as_posix()
    except ValueError:
        src_rel = folder.as_posix()  # fallback

    front = build_frontmatter(item, kind, tags, canon_version, sections, src_rel)

    if not write:
        print(f"[DRY RUN] Merge {len(files)} files -> {out_path}")
        return out_path

    parts = [front]
    for f in files:
        heading = f.stem
        parts.append(f"## {heading}\n")
        raw = f.read_text(encoding="utf-8", errors="replace")
        cleaned = strip_frontmatter_and_h1(raw).rstrip() + "\n"
        parts.append(cleaned)
        parts.append("")  # blank line between sections

    merged = "\n".join(parts).rstrip() + "\n"
    out_path.write_text(merged, encoding="utf-8")
    print(f"Merged {len(files)} files -> {out_path}")
    return out_path


def is_leaf_folder(folder: Path) -> bool:
    """A 'leaf' is any directory that has .md files at depth=1 (regardless of subfolders)."""
    return any(p.is_file() and p.suffix.lower() == ".md" for p in folder.iterdir())


# ---------- CLI ----------

def main():
    ap = argparse.ArgumentParser(description="Merge numbered subfiles into single markdown files.")
    ap.add_argument("--batch", type=str, help="Batch root (e.g., 'World Building/Characters'). If omitted, run in HERE mode.")
    ap.add_argument("--type", type=str, default="Location", help="Frontmatter 'type' (e.g., 'Character'). Default: Location")
    ap.add_argument("--write", action="store_true", help="Actually write merged files (default is dry run).")
    args = ap.parse_args()

    # Determine project root
    start = Path(".").resolve()
    project_root = find_project_root(start)

    if args.batch:
        root = (project_root / args.batch).resolve() if not Path(args.batch).is_absolute() else Path(args.batch)
        if not root.exists():
            raise SystemExit(f"Batch root not found: {root}")
        # Walk one or more levels deep; merge any folder that has md files
        merged_count = 0
        for d in sorted(root.rglob("*"), key=lambda p: natural_key(p.as_posix())):
            if d.is_dir() and is_leaf_folder(d):
                out = merge_folder(d, project_root, args.type, args.write)
                if out:
                    merged_count += 1
        if not args.write:
            print(f"\n[DRY RUN] Found {merged_count} candidate merges under: {root}")
        else:
            print(f"\nMerged {merged_count} folders under: {root}")
    else:
        # HERE mode
        folder = start
        if not is_leaf_folder(folder):
            raise SystemExit(f"No .md files at depth=1 in {folder}. cd into a leaf folder and try again.")
        merge_folder(folder, project_root, args.type, args.write)
        if not args.write:
            print("\n[DRY RUN] Re-run with --write to save the merged file.")

if __name__ == "__main__":
    main()
