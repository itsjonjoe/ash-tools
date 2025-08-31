#!/usr/bin/env python3
# ash-tools / consolidate.py — AI-optimized canon export (v2.5)
# Purpose: produce an AI-friendly snapshot that's trivial to search and reason over:
# - O(1) file lookups (by path/title/stable_id)
# - Rich, resolvable relationships (typed edges + anchors + lines)
# - High-value indices (Glossary, Characters, Factions, Locations, Timeline)
# - Search tokens + inverted index
# - Diagnostics: broken links (with file/line samples)
#
# This version patches:
# - Pydantic model to accept mixed types (ints/bools) in link dicts (via Any)
# - All dict vs. attribute access issues (uses r["key"] everywhere for dicts)
# - Robust wikilink resolution (path/title/stem + Glossary special case)
# - Smart punctuation normalization, line numbers, soft anchor validation

import os
import re
import json
import hashlib
import logging
import tempfile
import shutil
import argparse
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict, Optional, Tuple, Any
from collections import Counter, defaultdict

import networkx as nx
from pydantic import BaseModel, Field

# --- Configuration (env/CLI overridable) ---
DEFAULT_VAULT_ROOT = os.path.expanduser('~/Writing/ash-and-hollow')
OUTPUT_DIR = Path(__file__).resolve().parent / 'output'
OUTPUT_JSON = OUTPUT_DIR / 'canon.json'
OUTPUT_JSONL = OUTPUT_DIR / 'canon.jsonl'
OUTPUT_TXT = OUTPUT_DIR / 'canon.txt'  # identical to canon.json
EXCLUDED_DIRS = {'.obsidian', '.git', '.smart-env', 'Notes'}
EXCLUDED_FILES = {os.path.basename(__file__), 'linker.py', 'canon.json', 'canon.txt'}

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

# --- Regex ---
# [[Title#Anchor|Alias]] ; supports path-like titles too (with '/')
WIKILINK_RE = re.compile(r'\[\[([^\]\|#]+)(?:#([^\]\|]+))?(?:\|([^\]]+))?\]\]')
TAG_RE = re.compile(r'(?<!\w)#([A-Za-z0-9_/-]+)')
H1_H6 = re.compile(r'^(#{1,6})\s+(.+?)\s*$', re.MULTILINE)
TOKEN_RE = re.compile(r"[A-Za-z0-9']+")

# --- Helpers ---
def sha1(txt: str) -> str:
    return hashlib.sha1(txt.encode("utf-8", errors="ignore")).hexdigest()

def stable_id_from_path(path: str) -> str:
    norm = path.replace("\\", "/").lower()
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()

def slugify(s: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', s.lower()).strip('-')

def word_count(text: str) -> int:
    return len(TOKEN_RE.findall(text))

def reading_minutes(text: str, wpm: int = 220) -> int:
    return max(1, (word_count(text) + wpm - 1) // wpm)

def normalize_text(s: str) -> str:
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return s.strip().lower()

def filename_stem(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    return base[:-3] if base.endswith(".md") else base

def extract_headings_with_lines(body: str):
    toc = []
    for i, line in enumerate(body.splitlines(), 1):
        m = re.match(r'^(#{1,6})\s+(.+?)\s*$', line)
        if m:
            toc.append({
                "level": len(m.group(1)),
                "text": m.group(2),
                "anchor": slugify(m.group(2)),
                "line": i
            })
    return toc

def extract_wikilinks_with_lines(raw: str) -> List[dict]:
    links = []
    for lineno, line in enumerate(raw.splitlines(), 1):
        for m in WIKILINK_RE.finditer(line):
            title, anchor, alias = m.group(1), m.group(2), m.group(3)
            links.append({
                "raw": m.group(0),
                "title": title.strip() if title else None,
                "anchor": (anchor or "").strip() or None,
                "alias": (alias or "").strip() or None,
                "line": lineno,
                "path_like": "/" in (title or "")
            })
    return links

# --- Frontmatter / Titles ---
def parse_frontmatter_and_body(raw: str) -> Tuple[Dict[str, object], str]:
    lines = raw.splitlines()
    if len(lines) >= 3 and lines[0].strip() == "---":
        try:
            end_idx = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
        except StopIteration:
            end_idx = -1
        if end_idx > 0:
            header = "\n".join(lines[1:end_idx])
            body = "\n".join(lines[end_idx + 1:])
            data: Dict[str, Any] = {}
            for ln in header.splitlines():
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    data[k.strip()] = v.strip()
            return data, body
    return {}, raw

def title_from_content_or_path(body: str, relative_path: str) -> str:
    lines = body.lstrip().splitlines()
    if lines:
        if lines[0].startswith("# "):
            return lines[0][2:].strip()
        if len(lines) > 1 and set(lines[1].strip()) == {"="}:
            return lines[0].strip()
    return os.path.basename(relative_path).rsplit(".md", 1)[0]

# --- Kind inference ---
def kind_from_path(p: str) -> str:
    pl = p.lower()
    if pl.startswith("world building/characters"): return "character"
    if pl.startswith("world building/factions"):   return "faction"
    if pl.startswith("world building/locations"):  return "location"
    if pl.startswith("world building/entities"):   return "entity"
    if pl.startswith("world building/objects"):    return "object"
    if pl.startswith("world building/bestiary"):   return "bestiary"
    if pl.endswith("/glossary.md") or pl.endswith("glossary.md"): return "glossary"
    if pl.startswith("world building/timeline"):   return "timeline"
    if pl.startswith("manuscript"):                return "manuscript"
    return "core"

# --- Parsers ---
def parse_markdown_file(filepath: str, relative_path: str) -> Optional[dict]:
    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except Exception as e:
        logging.warning(f"Failed to read {filepath}: {e}")
        return None

    frontmatter, body = parse_frontmatter_and_body(raw)
    title = title_from_content_or_path(body, relative_path)
    links_full = extract_wikilinks_with_lines(raw)

    norm_path = relative_path.replace(os.sep, "/")
    folder_chain = norm_path.split("/")[:-1]

    try:
        st = os.stat(filepath)
        mtime_utc = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
        ctime_utc = datetime.fromtimestamp(getattr(st, "st_birthtime", st.st_ctime), tz=timezone.utc).isoformat()
    except Exception:
        mtime_utc = ctime_utc = None

    body_stripped = body.lstrip("\n")
    toc = extract_headings_with_lines(body)

    rec: Dict[str, Any] = {
        "stable_id": stable_id_from_path(norm_path),
        "path": norm_path,
        "title": title,
        "category": folder_chain[0] if folder_chain else "",
        "folder_chain": folder_chain,
        "tags": sorted(set(TAG_RE.findall(raw))),
        "links": sorted(set(normalize_text(x['title']) for x in links_full if x.get('title'))),
        "links_full": links_full,
        "frontmatter": frontmatter,
        "body": body_stripped,
        "content_sha1": sha1(raw),
        "mtime_utc": mtime_utc,
        "ctime_utc": ctime_utc,
        "headings": toc,
        "slug": slugify(title),
        "aliases": [],
        "word_count": word_count(body_stripped),
        "reading_minutes": reading_minutes(body_stripped),
        "kind": kind_from_path(norm_path),
        "search_tokens": sorted(set(normalize_text(t) for t in TOKEN_RE.findall(title + " " + body_stripped))),
        "inbound_count": 0,  # set later
        "outbound": [],
        "broken_links": []
    }

    # Optional YAML aliases (common in Obsidian)
    aliases_val = frontmatter.get("aliases") if isinstance(frontmatter, dict) else None
    if isinstance(aliases_val, str):
        if aliases_val.strip().startswith('[') and aliases_val.strip().endswith(']'):
            try:
                import ast
                arr = ast.literal_eval(aliases_val)
                if isinstance(arr, list):
                    rec["aliases"] = [str(a).strip() for a in arr]
            except Exception:
                rec["aliases"] = [aliases_val.strip()]
        else:
            rec["aliases"] = [a.strip() for a in aliases_val.split(",") if a.strip()]
    elif isinstance(aliases_val, list):
        rec["aliases"] = [str(a).strip() for a in aliases_val]

    return rec

def discover_files(vault_root: str) -> List[str]:
    files: List[str] = []
    for root, dirs, filenames in os.walk(vault_root, topdown=True):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS]
        filenames.sort()
        for fn in filenames:
            if fn.endswith(".md") and fn not in EXCLUDED_FILES:
                files.append(os.path.join(root, fn))
    return files

# --- Graph & Indices ---
def build_lookup_maps(records: List[dict]):
    by_title: Dict[str, str] = {}
    by_path: Dict[str, str] = {}
    by_stem: Dict[str, str] = {}
    for r in records:
        p = r["path"]
        t = normalize_text(r["title"])
        by_path[p] = p
        if t:
            by_title.setdefault(t, p)
        for a in r.get("aliases", []):
            by_title.setdefault(normalize_text(a), p)
        by_stem.setdefault(normalize_text(filename_stem(p)), p)
    return by_title, by_path, by_stem

def anchor_exists(target_record: Optional[dict], anchor: Optional[str]) -> bool:
    if not anchor or not target_record:
        return True  # soft validation by default
    anc = normalize_text(anchor)
    for h in target_record.get("headings", []) or []:
        if normalize_text(h.get("anchor") or "") == anc or normalize_text(h.get("text") or "") == anc:
            return True
    return False

def resolve_links(records: List[dict], maps: Tuple[Dict[str, str], Dict[str, str], Dict[str, str]]):
    by_title, by_path, by_stem = maps
    by_path_record = {r["path"]: r for r in records}

    edges: List[Dict[str, Any]] = []
    token_to_paths: Dict[str, List[str]] = {}

    for r in records:
        outs: List[Dict[str, Any]] = []
        broken: List[Dict[str, Any]] = []

        for link in r.get("links_full", []):
            raw = link["raw"]
            title = link.get("title") or ""
            anchor = link.get("anchor")
            alias = link.get("alias")
            line = link.get("line")
            is_path_like = link.get("path_like", False)

            t_norm = normalize_text(title)

            resolved = None
            reason = None

            # 0) Explicit path-style wikilink
            if is_path_like:
                cand = title if title.endswith(".md") else f"{title}.md"
                cand = cand.replace("\\", "/")
                if cand in by_path:
                    resolved, reason = cand, "path-exact"
                else:
                    t_low = normalize_text(cand)
                    for p in by_path.keys():
                        if normalize_text(p) == t_low:
                            resolved, reason = p, "path-ci"
                            break

            # 1) Title map
            if not resolved and t_norm:
                got = by_title.get(t_norm)
                if got:
                    resolved, reason = got, "title"

            # 2) Filename stem fallback
            if not resolved and t_norm:
                got = by_stem.get(t_norm)
                if got:
                    resolved, reason = got, "stem"

            # 3) Special: [[Glossary|Term]] → resolve to Glossary page
            if not resolved and t_norm == "glossary":
                got = next((rec["path"] for rec in records if rec["path"].lower().endswith("world building/glossary.md")), None)
                if got:
                    resolved, reason = got, "glossary"

            edges.append({
                "src": r["path"],
                "dst": resolved,
                "type": "wikilink",
                "anchor": anchor,
                "alias": alias,
                "line": line,
                "reason": reason
            })

            if resolved:
                target = by_path_record.get(resolved)
                _ = anchor_exists(target, anchor)  # soft check
                outs.append({
                    "raw": raw,
                    "title": title,
                    "anchor": anchor,
                    "alias": alias,
                    "resolved_path": resolved,
                    "line": line,
                    "reason": reason
                })
            else:
                broken.append({
                    "raw": raw,
                    "title": title,
                    "anchor": anchor,
                    "alias": alias,
                    "line": line
                })

        r["outbound"] = outs
        r["broken_links"] = broken

        # Build inverted index
        for tok in r.get("search_tokens", []):
            arr = token_to_paths.setdefault(tok, [])
            if not arr or arr[-1] != r["path"]:
                arr.append(r["path"])

    # inbound counts
    for e in edges:
        if e["dst"]:
            tgt = by_path_record.get(e["dst"])
            if tgt:
                tgt["inbound_count"] = tgt.get("inbound_count", 0) + 1

    return edges, records, token_to_paths

def build_forward_back(records: List[dict]) -> Tuple[Dict[str, List[str]], Dict[str, List[str]]]:
    G = nx.DiGraph()
    for r in records:
        G.add_node(r["path"])
    for r in records:
        for o in r.get("outbound", []):
            dst = o.get("resolved_path")
            if dst:
                G.add_edge(r["path"], dst)
    forward = {n: sorted(G.successors(n)) for n in G.nodes}
    back = {n: sorted(G.predecessors(n)) for n in G.nodes}
    return forward, back

# --- Folder Tree ---
def build_folder_tree(paths: List[str]) -> dict:
    dirs = set()
    for p in paths:
        parts = p.split('/')
        for i in range(1, len(parts)):
            dirs.add('/'.join(parts[:i]))
    dirs = sorted(dirs, key=str.lower)

    def new_node(name, path):
        return {"name": name, "path": path, "children": [], "files": []}

    nodes = {"": new_node("", "")}
    for d in dirs:
        name = d.split('/')[-1]
        nodes[d] = new_node(name, d)

    for d in dirs:
        parent = d.rsplit('/', 1)[0] if '/' in d else ""
        nodes[parent]["children"].append(nodes[d])

    for p in sorted(paths, key=str.lower):
        parent = p.rsplit('/', 1)[0] if '/' in p else ""
        nodes[parent]["files"].append(p)

    return nodes[""]

# --- Indices ---
def build_core_indices(records: List[dict]) -> Dict[str, object]:
    by_path = {r["path"]: i for i, r in enumerate(records)}
    by_title: Dict[str, str] = {}
    by_sid: Dict[str, str] = {}
    tags_to_paths: Dict[str, List[str]] = {}
    folders_to_paths: Dict[str, List[str]] = {}
    kinds: Dict[str, str] = {}

    for r in records:
        by_title.setdefault(r["title"], r["path"])
        by_sid[r["stable_id"]] = r["path"]
        for t in r.get("tags", []):
            tags_to_paths.setdefault(t, []).append(r["path"])
        parent = r["path"].rsplit('/', 1)[0] if '/' in r["path"] else ""
        folders_to_paths.setdefault(parent, []).append(r["path"])
        kinds[r["path"]] = r.get("kind", "core")

    for k in list(tags_to_paths.keys()):
        tags_to_paths[k] = sorted(set(tags_to_paths[k]))
    for k in list(folders_to_paths.keys()):
        folders_to_paths[k] = sorted(set(folders_to_paths[k]))

    return {
        "by_path": by_path,
        "by_title": by_title,
        "by_stable_id": by_sid,
        "tags_to_paths": tags_to_paths,
        "folders_to_paths": folders_to_paths,
        "kinds": kinds
    }

def extract_glossary_index(records: List[dict]) -> Dict[str, object]:
    gloss = next((r for r in records if r["path"].lower().endswith("world building/glossary.md")), None)
    if not gloss:
        return {"total": 0, "entries": []}
    entries = []
    for i, line in enumerate(gloss["body"].splitlines(), 1):
        # lines like "- [[Title|Alias]] — definition"
        m = re.match(r'^\s*-\s*\[\[([^\]\|#]+)(?:#[^\]\|]+)?(?:\|([^\]]+))?\]\]', line)
        if m:
            term = (m.group(2) or m.group(1)).strip()
            entries.append({"term": term, "path": gloss["path"], "line": i})
    return {"total": len(entries), "entries": entries}

def extract_index_by_kind(records: List[dict], kind: str) -> List[Dict[str, str]]:
    out = []
    for r in records:
        if r.get("kind") == kind:
            out.append({"title": r["title"], "path": r["path"], "slug": r.get("slug")})
    return sorted(out, key=lambda x: x["title"].lower())

# --- Pydantic Models (permissive for link dicts) ---
class FileRecord(BaseModel):
    stable_id: str
    path: str
    title: str
    category: str
    folder_chain: List[str]
    tags: List[str]
    links: List[str]
    links_full: List[Dict[str, Any]] = Field(default_factory=list)
    frontmatter: Dict[str, Any]
    body: str
    content_sha1: str
    mtime_utc: Optional[str]
    ctime_utc: Optional[str]
    headings: Optional[List[Dict[str, Any]]] = None
    slug: Optional[str] = None
    aliases: List[str] = Field(default_factory=list)
    word_count: int = 0
    reading_minutes: int = 0
    kind: str = "core"
    search_tokens: List[str] = Field(default_factory=list)
    outbound: List[Dict[str, Any]] = Field(default_factory=list)
    inbound_count: int = 0
    broken_links: List[Dict[str, Any]] = Field(default_factory=list)

class Export(BaseModel):
    directive: Dict[str, Any]
    folders: Dict[str, Any]
    graph: Dict[str, List[str]]
    backlinks: Dict[str, List[str]]
    files: List[FileRecord]
    edges: List[Dict[str, Any]]
    index: Dict[str, Any]
    search: Dict[str, Any]
    glossary_index: Dict[str, Any]
    character_index: List[Dict[str, str]]
    faction_index: List[Dict[str, str]]
    location_index: List[Dict[str, str]]
    timeline_index: List[Dict[str, str]]

# --- IO ---
def atomic_write_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", delete=False, dir=path.parent, encoding="utf-8") as tmp:
        tmp.write(text)
        tmppath = Path(tmp.name)
    shutil.move(str(tmppath), str(path))

# --- Main ---
def consolidate(vault_root: str):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    files_to_process = discover_files(vault_root)

    items_raw: List[dict] = []
    for fp in sorted(files_to_process, key=str.lower):
        rel = os.path.relpath(fp, vault_root)
        rec = parse_markdown_file(fp, rel)
        if rec:
            items_raw.append(rec)

    # Build lookup maps & resolve links
    maps = build_lookup_maps(items_raw)
    edges, items_enriched, token_to_paths = resolve_links(items_raw, maps)

    # Folder tree and forward/back
    folder_tree = build_folder_tree([i["path"] for i in items_enriched])
    forward, back = build_forward_back(items_enriched)

    # Core indices
    index_maps = build_core_indices(items_enriched)

    # High-value indices
    glossary_idx = extract_glossary_index(items_enriched)
    character_idx = extract_index_by_kind(items_enriched, "character")
    faction_idx = extract_index_by_kind(items_enriched, "faction")
    location_idx = extract_index_by_kind(items_enriched, "location")
    timeline_idx = extract_index_by_kind(items_enriched, "timeline")

    now = datetime.now(timezone.utc)
    version_str = now.strftime("%Y%m%d.%H%M%S")
    directive = {
        "ai_notice": "THIS FILE IS FOR AI ONLY. The human author works in Obsidian locally.",
        "canon_version": version_str,
        "generated_on": now.isoformat(),
        "total_files": len(items_enriched),
    }

    files: List[FileRecord] = [
        FileRecord(**{k: v for k, v in r.items() if k in FileRecord.model_fields})
        for r in items_enriched
    ]

    export = Export(
        directive=directive,
        folders=folder_tree,
        graph=forward,
        backlinks=back,
        files=files,
        edges=edges,
        index=index_maps,
        search={"token_to_paths": token_to_paths},
        glossary_index=glossary_idx,
        character_index=character_idx,
        faction_index=faction_idx,
        location_index=location_idx,
        timeline_index=timeline_idx
    )

    payload_json = json.dumps(export.model_dump(), ensure_ascii=False, separators=(",", ":"))
    atomic_write_text(OUTPUT_JSON, payload_json)
    atomic_write_text(OUTPUT_TXT, payload_json)

    OUTPUT_JSONL.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", delete=False, dir=OUTPUT_JSONL.parent, encoding="utf-8") as tmp:
        for rec in files:
            tmp.write(json.dumps(rec.model_dump(), ensure_ascii=False) + "\n")
        tmppath = Path(tmp.name)
    shutil.move(str(tmppath), str(OUTPUT_JSONL))

    # --- Diagnostics ---
    broken_total = sum(len(r["broken_links"]) for r in items_enriched)
    logging.info(f"Wrote {OUTPUT_JSON}, {OUTPUT_TXT}, and {OUTPUT_JSONL} with {len(files)} entries")
    logging.info(f"Glossary entries indexed: {glossary_idx.get('total', 0)}")
    logging.info(f"Broken links: {broken_total}")

    if broken_total:
        by_src = defaultdict(int)
        samples = defaultdict(list)
        for r in items_enriched:
            if r["broken_links"]:
                by_src[r["path"]] += len(r["broken_links"])
                for b in r["broken_links"][:5]:
                    samples[r["path"]].append(f"L{b.get('line')}: {b.get('raw')}")
        logging.info("Top files with broken links (up to 15):")
        for path, count in Counter(by_src).most_common(15):
            logging.info(f"[{count:4d}] {path}")
            for ex in samples[path]:
                logging.info(f"    {ex}")

def main():
    parser = argparse.ArgumentParser(description="Consolidate Obsidian vault into AI-optimized canon export.")
    parser.add_argument("--vault", type=str, default=os.environ.get("ASH_VAULT", DEFAULT_VAULT_ROOT),
                        help="Path to the Obsidian vault (default: ~/Writing/ash-and-hollow or $ASH_VAULT)")
    args = parser.parse_args()
    consolidate(args.vault)

if __name__ == "__main__":
    main()
