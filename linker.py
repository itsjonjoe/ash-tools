import os
import re
import string

# =========================
# CONFIG — EDIT THESE PATHS
# =========================
VAULT_ROOT  = os.path.expanduser('~/Writing/ash-and-hollow')
GLOSSARY_DIR = os.path.join(VAULT_ROOT, 'World Building', 'Glossery')

# Directories to ignore while scanning/modifying (besides Glossery which is auto-skipped)
EXCLUDED_DIRS = {
    '.obsidian',
    '.git',
    '.smart-env',
    'Manuscript',
    'Tools',
    'Stratis Archive'   # NEW: skip this folder entirely
}

# Files to skip even if they match criteria
EXCLUDED_FILES = {
    'Kanban.md'         # NEW: skip this file entirely
}

# =========================
# Patterns
# =========================
TERM_H3_RE      = re.compile(r'^\s*###\s*(.+?)\s*$', re.MULTILINE)
ANCHOR_TAG_RE   = re.compile(r'^\s*<a\s+id="([^"]+)">\s*</a>\s*$', re.IGNORECASE)
HEADING_LINE_RE = re.compile(r'^#+\s+.*$', re.MULTILINE)

# purge any [[...]] or [[file#anchor|text]] down to just the display text
PURGE_LINKS_RE  = re.compile(r'\[\[(?:[^\]|]+\|)?([^\]]+)\]\]')

def norm(path: str) -> str:
    return path.replace('\\', '/')

def list_markdown_files(root: str):
    """Yield .md file paths under root, respecting EXCLUDED_DIRS and EXCLUDED_FILES."""
    for r, dirs, files in os.walk(root):
        r_norm = norm(r)
        # filter dirs
        dirs[:] = [
            d for d in dirs
            if os.path.basename(d) not in EXCLUDED_DIRS
        ]
        for fn in files:
            if fn.endswith('.md') and fn not in EXCLUDED_FILES:
                yield os.path.join(r, fn)

def collect_all_notes(vault_root: str):
    """Map note names (case-insensitive) -> canonical name (no extension)."""
    notes = {}
    for p in list_markdown_files(vault_root):
        name = os.path.splitext(os.path.basename(p))[0]
        notes[name.lower()] = name
    return notes

def anchorize(title: str) -> str:
    """
    Match the glossary’s anchor rules:
    - keep letters/numbers, spaces, hyphens, parentheses
    - strip others
    - spaces -> hyphens
    """
    cleaned = re.sub(r"[^A-Za-z0-9 ()\-]", "", title).strip()
    return cleaned.replace(" ", "-")

def charpos_to_lineno(text: str, pos: int) -> int:
    """Convert char position to line index (0-based)."""
    starts, idx = [], 0
    for line in text.splitlines(True):  # keepends
        starts.append(idx)
        idx += len(line)
    last = 0
    for i, s in enumerate(starts):
        if s > pos:
            return max(0, i-1)
        last = i
    return last

def parse_glossary_letter(path: str):
    """
    Return list of (term_title, anchor_id) from a single letter file.
    Prefers explicit <a id="..."> above the H3; derives anchor otherwise.
    """
    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
        text = f.read()

    terms = []
    for m in TERM_H3_RE.finditer(text):
        title = m.group(1).strip()
        # look up a few lines above for anchor tag
        line_idx = charpos_to_lineno(text, m.start())
        lines = text.splitlines()
        anchor_id = None
        for back in range(1, 6):
            ln = line_idx - back
            if ln < 0: break
            a = ANCHOR_TAG_RE.match(lines[ln].strip())
            if a:
                anchor_id = a.group(1).strip()
                break
        if not anchor_id:
            anchor_id = anchorize(title)
        terms.append((title, anchor_id))
    return terms

def build_targets_from_glossary(glossary_dir: str, all_notes: dict):
    """
    Build linking targets **only** from the split glossary A–Z.
    Returns dict: { visible_term: {'file': 'A', 'heading': 'Abaddon'} or {'file': NoteName, 'heading': None} }
    """
    glossary_dir_n = norm(glossary_dir)
    targets = {}
    total = 0

    # A–Z files
    for letter in string.ascii_uppercase:
        p = os.path.join(glossary_dir_n, f"{letter}.md")
        if not os.path.exists(p):
            continue
        file_stub = os.path.splitext(os.path.basename(p))[0]  # e.g., 'A'
        for title, anchor_id in parse_glossary_letter(p):
            total += 1
            # Prefer a real note if it exists with the same name
            if title.lower() in all_notes:
                targets[title] = {'file': all_notes[title.lower()], 'heading': None}
            else:
                targets[title] = {'file': file_stub, 'heading': anchor_id}
            # simple inflections
            if not title.endswith('s'):
                targets[f"{title}s"]  = targets[title]
            targets[f"{title}'s"] = targets[title]

    print(f"Built targets from glossary: {total} base terms → {len(targets)} variants.")
    return targets

def purge_and_rebuild(vault_root: str, glossary_dir: str, targets: dict):
    """
    Purge all wikilinks and rebuild them from glossary targets.
    Skips modifying the glossary directory itself.
    """
    if not targets:
        print("No glossary targets found. Aborting.")
        return

    glossary_dir_n = norm(glossary_dir)
    lower_map = {k.lower(): (k, v) for k, v in targets.items()}
    # longest first to avoid partial matches eating longer terms
    sorted_terms = sorted(targets.keys(), key=len, reverse=True)
    master = re.compile(r'\b(' + '|'.join(re.escape(t) for t in sorted_terms) + r')\b', re.IGNORECASE)

    files_modified = 0
    links_created = 0
    print("\nStep 2: Purge all wikilinks and rebuild from glossary…")

    for path in list_markdown_files(vault_root):
        # Never touch the glossary files themselves
        if norm(path).startswith(glossary_dir_n):
            continue

        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            original = f.read()

        # Purge all existing links to plain text
        purged = PURGE_LINKS_RE.sub(r'\1', original)

        # Skip headings when rebuilding
        parts = re.split(r'(^#+ .*\n)', purged, flags=re.MULTILINE)
        file_links = 0

        def repl(m):
            nonlocal file_links
            text = m.group(1)
            hit = lower_map.get(text.lower())
            if not hit:
                return text
            _, info = hit
            # avoid self-link
            filestub = os.path.splitext(os.path.basename(path))[0]
            if info['file'] == filestub:
                return text
            file_links += 1
            if info['heading']:
                return f"[[{info['file']}#{info['heading']}|{text}]]"
            return f"[[{info['file']}|{text}]]"

        rebuilt_chunks = []
        for i, chunk in enumerate(parts):
            if i % 2 == 1:  # heading line
                rebuilt_chunks.append(chunk)
            else:
                rebuilt_chunks.append(master.sub(repl, chunk))

        new_content = ''.join(rebuilt_chunks)

        if new_content != original:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(new_content)
            files_modified += 1
            if file_links > 0:
                print(f"  - Updated {os.path.basename(path)}: +{file_links} links")
                links_created += file_links
            else:
                print(f"  - Cleaned {os.path.basename(path)} (purged links)")

    print(f"\n✅ Done. Modified {files_modified} files; created {links_created} links.")

# =========================
# Main
# =========================
if __name__ == '__main__':
    print("--- Ash & Hollow Linker (Glossary-Driven Purge & Rebuild) ---")
    print("WARNING: This will REMOVE all existing wikilinks, then rebuild from the split glossary only.")
    print(">>> Ensure you have a backup of your vault before continuing. <<<")
    if input("Proceed? (y/n): ").strip().lower() != 'y':
        print("Cancelled.")
        raise SystemExit

    # Step 1: map notes & build glossary targets
    print("Step 1: Mapping notes and collecting glossary terms…")
    notes = collect_all_notes(VAULT_ROOT)
    if not os.path.isdir(GLOSSARY_DIR):
        print(f"❌ ERROR: glossary directory not found: {GLOSSARY_DIR}")
        raise SystemExit
    targets = build_targets_from_glossary(GLOSSARY_DIR, notes)

    # Step 2: purge & rebuild across vault (excluding glossary files)
    purge_and_rebuild(VAULT_ROOT, GLOSSARY_DIR, targets)
