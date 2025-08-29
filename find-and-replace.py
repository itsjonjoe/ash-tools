#!/usr/bin/env python3
"""
Vault Text Normalizer (JSON-driven rules, scoped to World Building folder)
--------------------------------------------------------------------------
- Loads find/replace rules from a `rules.json` file in the same directory as the script.
- Only scans the `World Building` folder in your vault.
- Dry-run by default (use --write to apply changes).
- Processes .md, .mdx, .txt files by default.
- Skips .obsidian/, .git/, node_modules/, dist/, build/, venvs.
"""

import argparse
import json
import re
import unicodedata
from pathlib import Path

# Directories to skip
SKIP_DIRS = {".git", ".obsidian", "node_modules", "dist", "build", ".venv", "venv"}
DEFAULT_EXTS = {".md", ".mdx", ".txt"}

def should_skip_dir(path: Path) -> bool:
    return path.name in SKIP_DIRS

def is_target_file(path: Path, exts: set) -> bool:
    return path.suffix.lower() in exts

def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFC", text)

def load_rules_from_json(script_dir: Path):
    json_path = script_dir / "rules.json"
    try:
        with open(json_path, "r", encoding="utf-8") as f:
            rules = json.load(f)
        return [(rule["find"], rule["replace"]) for rule in rules]
    except Exception as e:
        raise RuntimeError(f"Failed to load rules from {json_path}: {e}")

def apply_rules(text: str, rules: list) -> tuple[str, list[tuple[str, int]]]:
    summary = []
    new_text = text
    for pattern, repl in rules:
        matches = list(re.finditer(pattern, new_text))
        count = len(matches)
        if count > 0:
            new_text = re.sub(pattern, repl, new_text)
            summary.append((f"{pattern} -> {repl}", count))
    return new_text, summary

def main():
    parser = argparse.ArgumentParser(description="Normalize text in World Building folder using JSON rules.")
    parser.add_argument("vault_root", type=str, help="Path to vault root folder (the parent of World Building)")
    parser.add_argument("--write", action="store_true", help="Apply changes (otherwise dry-run)")
    parser.add_argument("--ext", nargs="*", default=None, help="File extensions to scan (default: .md .mdx .txt)")
    parser.add_argument("--quiet", action="store_true", help="Only print summary, no per-file detail")
    args = parser.parse_args()

    vault_root = Path(args.vault_root).resolve()
    if not vault_root.is_dir():
        raise RuntimeError(f"Vault path not found: {vault_root}")

    world_building_path = vault_root / "World Building"
    if not world_building_path.is_dir():
        raise RuntimeError(f"World Building folder not found in {vault_root}")

    script_dir = Path(__file__).parent
    rules = load_rules_from_json(script_dir)

    allowed_exts = set(ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in (args.ext or [])) or DEFAULT_EXTS

    total_files = 0
    changed_files = 0
    total_hits = 0
    per_rule_totals = {}

    for path in world_building_path.rglob("*"):
        if path.is_dir():
            if should_skip_dir(path):
                continue
            else:
                continue
        if not is_target_file(path, allowed_exts):
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue

        try:
            raw = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        total_files += 1
        text = normalize_text(raw)
        new_text, summary = apply_rules(text, rules)

        if summary:
            changed_files += 1
            hits_in_file = sum(c for _, c in summary)
            total_hits += hits_in_file

            if not args.quiet:
                rel = path.relative_to(vault_root)
                print(f"\n— {rel}")
                for desc, count in summary:
                    print(f"   {count:>3} × {desc}")

            for desc, count in summary:
                per_rule_totals[desc] = per_rule_totals.get(desc, 0) + count

            if args.write and new_text != raw:
                path.write_text(new_text, encoding="utf-8")

    print("\n==== Summary ====")
    print(f"Files scanned:     {total_files}")
    print(f"Files changed:     {changed_files}{'' if args.write else '  (dry-run)'}")
    print(f"Total replacements:{total_hits}")
    if per_rule_totals:
        print("\nBy rule:")
        for desc, count in sorted(per_rule_totals.items(), key=lambda x: (-x[1], x[0])):
            print(f"  {count:>5} × {desc}")

    if not args.write:
        print("\nNo files were modified (dry-run). Re-run with --write to apply changes.")

if __name__ == "__main__":
    main()
