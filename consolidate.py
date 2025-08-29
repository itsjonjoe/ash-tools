#!/usr/bin/env python3
# ash-tools / consolidate.py — AI-optimized canon export

import os, re, json, hashlib, logging, tempfile, shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict, Optional

import networkx as nx
from pydantic import BaseModel

# --- Configuration ---
VAULT_ROOT = os.path.expanduser('~/Writing/ash-and-hollow')
OUTPUT_DIR = Path(__file__).resolve().parent / 'output'
OUTPUT_JSON = OUTPUT_DIR / 'canon.json'
OUTPUT_JSONL = OUTPUT_DIR / 'canon.jsonl'
OUTPUT_TXT  = OUTPUT_DIR / 'canon.txt'   # identical to canon.json
EXCLUDED_DIRS = {'.obsidian', '.git', '.smart-env', 'Notes'}
EXCLUDED_FILES = {os.path.basename(__file__), 'linker.py', 'canon.json', 'canon.txt'}

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

# --- Regex ---
WIKILINK_RE = re.compile(r'\[\[([^\]\|#]+)(?:#[^\]\|]+)?(?:\|[^\]]+)?\]\]')
TAG_RE = re.compile(r'(?<!\w)#([A-Za-z0-9_/-]+)')
H1_H6 = re.compile(r'^(#{1,6})\s+(.+?)\s*$', re.MULTILINE)

# --- Helpers ---
def sha1(txt: str) -> str:
    return hashlib.sha1(txt.encode("utf-8", errors="ignore")).hexdigest()

def stable_id_from_path(path: str) -> str:
    norm = path.replace("\\", "/").lower()
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()

def parse_frontmatter_and_body(raw: str):
    lines = raw.splitlines()
    if len(lines) >= 3 and lines[0].strip() == "---":
        try:
            end_idx = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
        except StopIteration:
            end_idx = -1
        if end_idx > 0:
            header = "\n".join(lines[1:end_idx])
            body = "\n".join(lines[end_idx + 1 :])
            data = {}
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

def extract_headings(body: str):
    return [{"level": len(m.group(1)), "text": m.group(2)} for m in H1_H6.finditer(body)]

def parse_markdown_file(filepath: str, relative_path: str):
    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except Exception:
        return None
    frontmatter, body = parse_frontmatter_and_body(raw)
    title = title_from_content_or_path(body, relative_path)
    wikilinks = sorted(set(WIKILINK_RE.findall(raw)))
    tags = sorted(set(TAG_RE.findall(raw)))
    norm_path = relative_path.replace(os.sep, "/")
    parts = norm_path.split("/")
    folder_chain = parts[:-1]
    try:
        st = os.stat(filepath)
        mtime_utc = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
        ctime_utc = datetime.fromtimestamp(getattr(st, "st_birthtime", st.st_ctime), tz=timezone.utc).isoformat()
    except Exception:
        mtime_utc = ctime_utc = None
    return {
        "stable_id": stable_id_from_path(norm_path),
        "path": norm_path,
        "title": title,
        "category": folder_chain[0] if folder_chain else "",
        "folder_chain": folder_chain,
        "links": wikilinks,
        "tags": tags,
        "frontmatter": frontmatter,
        "body": body.lstrip("\n"),
        "content_sha1": sha1(raw),
        "mtime_utc": mtime_utc,
        "ctime_utc": ctime_utc,
        "headings": extract_headings(body),
    }

def discover_files():
    files = []
    for root, dirs, filenames in os.walk(VAULT_ROOT, topdown=True):
        dirs[:] = [d for d in dirs if d not in EXCLUDED_DIRS]
        filenames.sort()
        for fn in filenames:
            if fn.endswith(".md") and fn not in EXCLUDED_FILES:
                files.append(os.path.join(root, fn))
    return files

def atomic_write_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", delete=False, dir=path.parent, encoding="utf-8") as tmp:
        tmp.write(text)
        tmppath = Path(tmp.name)
    shutil.move(str(tmppath), str(path))

# --- Pydantic Models ---
class FileRecord(BaseModel):
    stable_id: str
    path: str
    title: str
    category: str
    folder_chain: List[str]
    tags: List[str]
    links: List[str]
    frontmatter: Dict[str, object]
    content_sha1: str
    mtime_utc: Optional[str]
    ctime_utc: Optional[str]
    headings: Optional[List[Dict[str, object]]] = None

class Export(BaseModel):
    directive: Dict[str, object]
    folders: Dict[str, object]
    graph: Dict[str, List[str]]
    backlinks: Dict[str, List[str]]
    files: List[FileRecord]

# --- Folder Tree (pure dict) ---
def build_folder_tree(paths: list[str]) -> dict:
    """
    Returns a pure-JSON folder tree:
    { "name": "", "path": "", "children": [...], "files": [...] }
    """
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

# --- Graph ---
def build_graph(records: List[dict]) -> tuple[dict, dict]:
    title_to_path = {}
    for r in records:
        title_to_path.setdefault(r["title"], r["path"])
    G = nx.DiGraph()
    for r in records:
        G.add_node(r["path"])
    for r in records:
        for name in r["links"]:
            dst = title_to_path.get(name)
            if dst:
                G.add_edge(r["path"], dst)
    forward = {n: sorted(G.successors(n)) for n in G.nodes}
    back = {n: sorted(G.predecessors(n)) for n in G.nodes}
    return forward, back

# --- Main ---
def consolidate():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    files_to_process = discover_files()
    items = []
    for fp in sorted(files_to_process, key=str.lower):
        rel = os.path.relpath(fp, VAULT_ROOT)
        item = parse_markdown_file(fp, rel)
        if item:
            items.append(item)

    now = datetime.now(timezone.utc)
    version_str = now.strftime("%Y%m%d.%H%M%S")
    directive = {
        "ai_notice": "THIS FILE IS FOR AI ONLY. The human author works in Obsidian locally.",
        "canon_version": version_str,
        "generated_on": now.isoformat(),
        "total_files": len(items),
    }

    folder_tree = build_folder_tree([i["path"] for i in items])
    forward, back = build_graph(items)
    files = [FileRecord(**{k: v for k, v in i.items() if k in FileRecord.model_fields}) for i in items]
    export = Export(directive=directive, folders=folder_tree, graph=forward, backlinks=back, files=files)

    # Serialize once
    payload_json = json.dumps(export.model_dump(), ensure_ascii=False, separators=(",", ":"))

    # Write canon.json (atomic)
    atomic_write_text(OUTPUT_JSON, payload_json)
    # Write canon.txt mirror (atomic, identical content)
    atomic_write_text(OUTPUT_TXT, payload_json)

    # Write canon.jsonl (stream of records)
    OUTPUT_JSONL.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", delete=False, dir=OUTPUT_JSONL.parent, encoding="utf-8") as tmp:
        for rec in files:
            tmp.write(json.dumps(rec.model_dump(), ensure_ascii=False) + "\n")
        tmppath = Path(tmp.name)
    shutil.move(str(tmppath), str(OUTPUT_JSONL))

    logging.info(f"Wrote {OUTPUT_JSON}, {OUTPUT_TXT}, and {OUTPUT_JSONL} with {len(files)} entries")

if __name__ == "__main__":
    consolidate()
