#!/usr/bin/env python3
import os
import re
from typing import Dict, Tuple, Optional, List

# =========================
# CONFIG
# =========================
VAULT_ROOT  = os.path.expanduser('~/Writing/ash-and-hollow')
TARGET_ROOT = os.path.join(VAULT_ROOT, 'World Building')
GLOSSARY_BASENAME = 'Glossary.md'   # authoritative list
DRY_RUN = False                     # True = report only, no writes
EXCLUDED_FILES = {'Kanban.md'}

# =========================
# Patterns
# =========================
# - [[Target[#anchor]]|Visible]] — definition...
ENTRY_RE = re.compile(r'^\s*-\s*\[\[([^\]|#]+)(?:#([^\]|]+))?\|([^\]]+)\]\]\s+—\s+.+$')

# Purge any wiki link to its display text
PURGE_LINKS_RE = re.compile(r'\[\[(?:[^\]|]+\|)?([^\]]+)\]\]')

# Splitter for headings and code blocks so we do not mutate those
HEADING_SPLIT_RE = re.compile(r'(^#+ .*\n)', re.MULTILINE)
FENCE_SPLIT_RE   = re.compile(r'(```[\s\S]*?```)', re.MULTILINE)   # fenced blocks
INLINE_CODE_RE   = re.compile(r'`[^`]+`')                          # inline code spans

def norm(p: str) -> str:
    return p.replace('\\', '/')

def list_markdown_files(root: str):
    for r, _, files in os.walk(root):
        for fn in files:
            if fn.endswith('.md') and fn not in EXCLUDED_FILES:
                yield os.path.join(r, fn)

def note_stub(path_or_note: str) -> str:
    return os.path.splitext(os.path.basename(path_or_note))[0]

def find_glossary(target_root: str) -> str:
    preferred = os.path.join(target_root, GLOSSARY_BASENAME)
    if os.path.isfile(preferred):
        return preferred
    # fallback: any Glossary*.md under World Building
    hits = []
    for r, _, files in os.walk(target_root):
        for fn in files:
            if fn.lower().startswith('glossary') and fn.lower().endswith('.md'):
                hits.append(os.path.join(r, fn))
    if not hits:
        raise FileNotFoundError(f"No {GLOSSARY_BASENAME} found under: {target_root}")
    hits.sort(key=lambda p: (os.path.basename(p).lower() != 'glossary.md', len(p)))
    return hits[0]

def parse_glossary_file(glossary_file: str) -> List[Tuple[str, str, Optional[str]]]:
    """
    Returns list of (visible, target, anchor)
    """
    entries = []
    with open(glossary_file, 'r', encoding='utf-8', errors='ignore') as f:
        for line in f:
            m = ENTRY_RE.match(line)
            if not m:
                continue
            target, anchor, visible = m.group(1).strip(), m.group(2), m.group(3).strip()
            entries.append((visible, target, anchor.strip() if anchor else None))
    if not entries:
        raise ValueError(f"No entries parsed in glossary: {glossary_file}. "
                         f"Expected lines like: - [[Target|Visible]] — definition")
    return entries

def make_variants(term: str) -> List[str]:
    """
    Generate matching variants:
    - exact
    - simple possessive   -> term's
    - simple plural       -> terms (or es if endswith s/x/z/ch/sh)
    - hyphen/space swap   -> e.g., 'Way-bound' ~= 'Way bound'
    """
    vs = {term}
    # possessive
    vs.add(f"{term}'s")
    # plural heuristic
    if term.endswith(('s', 'x', 'z')) or term.lower().endswith(('ch', 'sh')):
        vs.add(f"{term}es")
    else:
        vs.add(f"{term}s")
    # hyphen/space toggles
    if ' ' in term:
        vs.add(term.replace(' ', '-'))
    if '-' in term:
        vs.add(term.replace('-', ' '))
    return list(vs)

def build_targets_from_glossary(glossary_file: str) -> Dict[str, Dict[str, Optional[str]]]:
    """
    Returns dict of visible/variants -> {'file': target, 'heading': anchor}
    """
    entries = parse_glossary_file(glossary_file)
    targets: Dict[str, Dict[str, Optional[str]]] = {}
    for visible, target, anchor in entries:
        info = {'file': target, 'heading': anchor}
        for variant in make_variants(visible):
            targets[variant] = info
    print(f"Loaded {len(entries)} glossary entries → {len(targets)} matchable variants.")
    return targets

def compile_master_regex(terms: List[str]) -> re.Pattern:
    """
    Build a case-insensitive regex that matches any term variant with word-ish boundaries,
    allowing trailing punctuation.
    Word boundary logic:
      - left: start|non-word
      - right: before punctuation/space/end OR possessive/plural already in term variants
    """
    # sort by length desc to prefer longest match
    sorted_terms = sorted(set(terms), key=len, reverse=True)
    # escape each, but allow space/hyphen flexibility by turning spaces into [ -]
    def flexible(t: str) -> str:
        t = re.escape(t)
        # convert escaped space or hyphen into class
        t = t.replace(r'\ ', r'[ -]').replace(r'\-', r'[ -]')
        return t
    pattern = r'(?<!\w)(' + '|'.join(flexible(t) for t in sorted_terms) + r')(?!\w)'
    return re.compile(pattern, re.IGNORECASE)

def replace_in_text(text: str, master: re.Pattern, targets: Dict[str, Dict[str, Optional[str]]],
                    current_stub: str) -> Tuple[str, int]:
    """
    Replace plain terms with wiki links using targets.
    Skips inline code via temporary masking.
    """
    # mask inline code to avoid replacements inside `...`
    masks = []
    def mask_inline(m):
        masks.append(m.group(0))
        return f"@@INLINECODE{len(masks)-1}@@"
    masked = INLINE_CODE_RE.sub(mask_inline, text)

    lower_map = {k.lower(): v for k, v in targets.items()}

    def repl(m):
        raw = m.group(0)
        key = raw.replace('-', ' ').lower()  # normalize hyphen/space for lookup
        info = lower_map.get(key)
        if not info:
            # try without possessive/plural tails
            base = key
            for suffix in ("'s", "es", "s"):
                if base.endswith(suffix):
                    base = base[:-len(suffix)]
                    break
            info = lower_map.get(base)
            if not info:
                return raw
        target_stub = note_stub(info['file'])
        if target_stub.lower() == current_stub.lower():
            return raw  # avoid self-link
        if info.get('heading'):
            return f"[[{info['file']}#{info['heading']}|{raw}]]"
        return f"[[{info['file']}|{raw}]]"

    replaced = master.sub(repl, masked)

    # unmask inline code
    def unmask(m):
        idx = int(m.group(1))
        return masks[idx]
    replaced = re.sub(r'@@INLINECODE(\d+)@@', unmask, replaced)

    # count links created
    created = len(re.findall(r'\[\[', replaced)) - len(re.findall(r'\[\[', text))
    return replaced, created

def process_file(path: str, master: re.Pattern, targets: Dict[str, Dict[str, Optional[str]]],
                 glossary_abs: str) -> Tuple[bool, int]:
    if norm(os.path.abspath(path)) == glossary_abs:
        return False, 0
    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
        original = f.read()

    # purge links first
    purged = PURGE_LINKS_RE.sub(r'\1', original)

    # split out fenced code blocks to avoid edits inside
    chunks = FENCE_SPLIT_RE.split(purged)
    total_links = 0
    changed_any = False
    current = note_stub(path)

    for i, chunk in enumerate(chunks):
        # odd indices are fenced code blocks -> keep as-is
        if i % 2 == 1:
            continue

        # within non-fenced chunks, preserve headings untouched
        parts = HEADING_SPLIT_RE.split(chunk)
        for j in range(0, len(parts), 2):
            # parts[j] is prose, parts[j+1] (if exists) is a heading line
            prose = parts[j]
            new_prose, added = replace_in_text(prose, master, targets, current)
            if new_prose != prose:
                parts[j] = new_prose
                total_links += added
                changed_any = True
        chunks[i] = ''.join(parts)

    new_content = ''.join(chunks)
    if changed_any and not DRY_RUN:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(new_content)
    return changed_any, total_links

def main():
    if not os.path.isdir(TARGET_ROOT):
        raise SystemExit(f"❌ World Building not found: {TARGET_ROOT}")

    glossary = find_glossary(TARGET_ROOT)
    glossary_abs = norm(os.path.abspath(glossary))
    print("--- Ash & Hollow Linker (World Building, Glossary-driven) ---")
    print("Vault:    ", VAULT_ROOT)
    print("Target:   ", TARGET_ROOT)
    print("Glossary: ", glossary)

    targets = build_targets_from_glossary(glossary)
    master = compile_master_regex(list(targets.keys()))
    if input("Proceed? (y/n): ").strip().lower() != 'y':
        print("Cancelled.")
        return

    files_modified = 0
    links_created = 0
    for path in list_markdown_files(TARGET_ROOT):
        changed, added = process_file(path, master, targets, glossary_abs)
        if changed:
            files_modified += 1
            links_created += added
            print(f"  - Updated {os.path.relpath(path, TARGET_ROOT)}: +{added} links")

    print(f"\n✅ Done. Modified {files_modified} files; created {links_created} links. "
          f"{'(dry-run)' if DRY_RUN else ''}")

if __name__ == '__main__':
    main()
