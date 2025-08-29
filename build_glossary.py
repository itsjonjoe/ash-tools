#!/usr/bin/env python3
"""
build_glossary.py — A–Z glossary builder for Ash & Hollow

Features
- Loads ./output/canon.json
- Strips markdown headings from bodies before extraction
- Extracts candidates from TitleCase runs, ACRONYMS, [[wikilinks]], and **Bold**: headings
- Filters single words against an English dictionary (NLTK words; singulars and possessives handled)
- Rejects starter-clause multiwords (e.g., "After X", "As The Y")
- Normalizes keys by stripping possessive 's and singularizing the last token
- Fuzzy-clusters variants (rapidfuzz) and chooses a canonical display (prefers singular)
- Writes ./generated_index/{A..Z}.md with YAML front matter (counts + variants) and an index

Usage
  python build_glossary.py --min-count 2 --letters A-Z [--debug]
"""

from __future__ import annotations

import re
import sys
import json
import string
import logging
from collections import defaultdict, Counter
from pathlib import Path
from typing import Dict, List, Tuple, Set

import inflect
from rapidfuzz import fuzz, process

# Dictionary source (strict, not frequency-based)
import nltk
from nltk.corpus import words as nltk_words

# ------------------ PATHS ------------------
CANON_PATH = Path("output") / "canon.json"
OUT_DIR = Path.home() / "Writing" / "ash-and-hollow" / "Glossary"

# ------------------ THRESHOLDS ------------------
MIN_COUNT_DEFAULT = 2
FUZZ_SIM = 90  # 0..100, similarity for variant clustering

# ------------------ REGEX ------------------
# Capitalized runs with spaces only (no newlines) or ALLCAPS acronyms
TERM_RE = re.compile(r"\b(?:[A-Z][a-z]+(?: [A-Z][a-z]+)*|[A-Z]{2,})\b")
WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)")
BOLD_DEF_RE = re.compile(r"^\s*\*\*(?P<term>[A-Z][A-Za-z0-9' -]{1,})\*\*\s*[:—-]", re.M)
HEADING_LINE_RE = re.compile(r"^\s*#{1,6}\s")

# Starter-clause guards for multiwords
STARTER_CLAUSE = re.compile(r"^(As|After|At|If|When|While|Before|Since|Because|Though|Although)\b", re.I)
STARTER_ARTICLE = re.compile(r"^(As|After|At|If|When|While|Before|Since)\s+(the|a|an)\b", re.I)

# Simple fragment guards
BAD_START = re.compile(r"^(And|The|From|With|For|By|Of|In|On|To|An|A)\b", re.I)
BAD_END = re.compile(r"\b(of|and|the|de|&)$", re.I)

# Possessive cleanup
POSSESSIVE_RE = re.compile(r"(?:'s|’s)$")

# ------------------ LOGGING ------------------
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
log = logging.getLogger("glossary")

# ------------------ TOOLS ------------------
INF = inflect.engine()

try:
    EN_DICT: Set[str] = set(w.lower() for w in nltk_words.words())
except LookupError:
    nltk.download("words", quiet=True)
    EN_DICT = set(w.lower() for w in nltk_words.words())


# ------------------ HELPERS ------------------
def strip_headings(text: str) -> str:
    """Remove all markdown heading lines (# ...)."""
    return "\n".join(ln for ln in text.splitlines() if not HEADING_LINE_RE.match(ln))


def strip_possessive(tok: str) -> str:
    """Remove terminal possessive 's or ’s."""
    return POSSESSIVE_RE.sub("", tok)


def normalize_last_token_singular(parts: List[str]) -> List[str]:
    """Strip possessive and singularize the last token using inflect."""
    if not parts:
        return parts
    last = strip_possessive(parts[-1])
    s = INF.singular_noun(last)
    parts[-1] = s if s else last
    return parts


def normalize_key(term: str) -> str:
    """
    Canonical key for collapsing variants:
      - collapse whitespace
      - strip terminal possessive
      - singularize last token (works for singles and multiwords)
      - lowercase
    """
    t = " ".join(term.strip().split())
    if not t:
        return t
    parts = t.split()
    parts = normalize_last_token_singular(parts)
    return " ".join(parts).lower()


def prefer_singular_display(term: str) -> str:
    """Prefer singular and possessive-stripped form for display."""
    parts = term.split()
    parts = normalize_last_token_singular(parts)
    return " ".join(parts)


def is_dictionary_word_single(token: str) -> bool:
    """
    True if a single-word token is ordinary English (dictionary membership),
    considering possessives and plural/singular.
    """
    t = re.sub(r"[^\w']", "", token).lower()
    t = strip_possessive(t)
    if not t:
        return False
    if t in EN_DICT:
        return True
    s = INF.singular_noun(t)
    return bool(s and s in EN_DICT)


def anchor(s: str) -> str:
    a = s.lower()
    a = re.sub(r"[^\w\s-]", "", a)
    a = re.sub(r"\s+", "-", a).strip("-")
    return a


# ------------------ EXTRACTION ------------------
def extract_candidates(entry: Dict) -> Dict[str, int]:
    """
    Return candidate counts from:
      - TitleCase runs and ACRONYMS in body (with headings stripped)
      - [[wikilinks]] anywhere in raw
      - **Bold**: headings (weighted)
    """
    body = strip_headings(entry.get("body", "") or "")
    raw = entry.get("content", "") or ""

    counts: Counter = Counter()

    # Capitalized runs / acronyms
    for t in TERM_RE.findall(body):
        t = " ".join(t.split())  # collapse inner whitespace defensively
        counts[t] += 1

    # Wikilinks
    for wl in WIKILINK_RE.findall(raw):
        wl = " ".join(wl.strip().split())
        if wl:
            counts[wl] += 1

    # Bold-definition style
    for m in BOLD_DEF_RE.finditer(raw):
        term = " ".join(m.group("term").split())
        if term:
            counts[term] += 3  # strong signal

    return counts


# ------------------ VALIDATION ------------------
def is_valid_term(term: str) -> bool:
    """
    Validate a candidate term with dictionary and clause guards.
    """
    if len(term) < 2:
        return False
    if BAD_START.match(term) or BAD_END.search(term):
        return False

    # Multiword rules
    if " " in term:
        # reject starter clauses like "After Dolan", "As The Shrouded Knight"
        if STARTER_CLAUSE.match(term) or STARTER_ARTICLE.match(term):
            return False
        # Accept remaining multiwords; dictionary filtering is for single tokens only.
        return True

    # Single-word rules
    if term.isupper():
        # allow acronyms (e.g., AI, AR)
        return True
    # drop ordinary English words (singular/possessive aware)
    if is_dictionary_word_single(term):
        return False
    # keep capitalized lore-like singles
    return True


# ------------------ VARIANTS ------------------
def cluster_variants(variants: List[str]) -> Dict[str, Set[str]]:
    """
    Fuzzy-cluster variants using token_set_ratio.
    """
    if not variants:
        return {}
    uniq = sorted(set(variants), key=lambda s: (len(s), s))
    clusters: Dict[str, Set[str]] = {}
    taken: Set[str] = set()
    for v in uniq:
        if v in taken:
            continue
        leader = v
        clusters[leader] = {leader}
        for w, score, _ in process.extract(
            v,
            [x for x in uniq if x not in taken and x != v],
            scorer=fuzz.token_set_ratio,
            score_cutoff=FUZZ_SIM,
        ):
            clusters[leader].add(w)
            taken.add(w)
        taken.add(leader)
    return clusters


def choose_display(candidates: Dict[str, int]) -> str:
    """
    Choose a canonical display variant:
      - prefer singular-ized multiword if frequency competitive
      - else most frequent, tie-break by shorter length
    """
    if not candidates:
        return ""
    # normalize candidate display variants toward singular
    adjusted: Dict[str, int] = {}
    for v, c in candidates.items():
        pv = prefer_singular_display(v)
        adjusted[pv] = max(adjusted.get(pv, 0), c)

    # prefer multiword by highest frequency, then length
    multi = [(t, c) for t, c in adjusted.items() if " " in t]
    if multi:
        multi.sort(key=lambda x: (x[1], -len(x[0])), reverse=True)
        return multi[0][0]

    # singles: pick by highest frequency, then shorter string
    return max(adjusted.items(), key=lambda x: (x[1], -len(x[0])))[0]


# ------------------ WRITE ------------------
def write_letter(letter: str, items: List[Tuple[str, int, List[Tuple[str, int]]]]) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    p = OUT_DIR / f"{letter}.md"

    # YAML front matter
    fm = [
        "---",
        f"title: Glossary — {letter}",
        "type: Glossary",
        "tags: [Glossary]",
        "entries:",
        f"  count: {len(items)}",
        "weights:",
    ]
    fm += [f"  {name}: {w}" for (name, w, _vars) in items]
    fm.append("variants:")
    for (name, _w, vars_) in items:
        fm.append(f"  {name}:")
        for v, c in vars_:
            # show normalized display for each variant too
            disp_v = prefer_singular_display(v)
            fm.append(f"    - term: \"{disp_v}\"")
            fm.append(f"      count: {c}")
    fm.append("---\n")

    # Body
    body = [f"# Glossary — {letter}", ""]
    for (name, _w, _vars) in items:
        body.append(f"* [{name}](#{anchor(name)})")
    body += ["", "---", ""]
    for (name, _w, _vars) in items:
        body.append(f"## {name}")
        body.append("[DEFINITION]")
        body.append("")

    p.write_text("\n".join(fm + body), encoding="utf-8")
    return p


# ------------------ MAIN ------------------
def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="Build A–Z glossary with dictionary filtering and clause guards.")
    ap.add_argument("--min-count", type=int, default=MIN_COUNT_DEFAULT, help="Minimum total occurrences to include")
    ap.add_argument("--letters", type=str, default="A-Z", help="Letters to write, e.g. 'A', 'A-C', 'A,C,F'")
    ap.add_argument("--debug", action="store_true", help="Verbose logging")
    args = ap.parse_args()

    if args.debug:
        log.setLevel(logging.DEBUG)

    if not CANON_PATH.exists():
        log.error(f"canon not found: {CANON_PATH.resolve()}")
        sys.exit(2)

    log.debug("loading canon...")
    canon = json.loads(CANON_PATH.read_text(encoding="utf-8"))
    files = len(canon.get("canon_data", []))
    log.info(f"loaded canon: {files} files")

    # 1) Extract raw candidates per entry
    raw_counts: Dict[str, Counter] = defaultdict(Counter)
    for entry in canon.get("canon_data", []):
        path = entry.get("path", "")
        cands = extract_candidates(entry)
        for t, n in cands.items():
            raw_counts[t][path] += n

    log.info(f"candidates: {len(raw_counts)} unique strings")

    # 2) Normalize keys (singularize last token, strip possessive)
    buckets: Dict[str, Counter] = defaultdict(Counter)
    for t, per_doc in raw_counts.items():
        if not is_valid_term(t):
            continue
        key = normalize_key(t)
        buckets[key][t] += sum(per_doc.values())

    log.info(f"normalized keys: {len(buckets)}")

    # 3) Fuzzy-cluster variants and choose display
    collapsed: Dict[str, Tuple[str, int, List[Tuple[str, int]]]] = {}
    for key, ctr in buckets.items():
        variants = list(ctr.keys())
        clusters = cluster_variants(variants)

        best_disp, best_total, best_members = None, 0, []
        for leader, members in clusters.items():
            counts = {m: ctr[m] for m in members}
            disp = choose_display(counts)
            total = sum(counts.values())
            # Normalize member displays in output list
            members_norm = sorted(
                ((prefer_singular_display(v), c) for v, c in counts.items()),
                key=lambda x: (-x[1], x[0]),
            )
            if total > best_total:
                best_disp, best_total, best_members = disp, total, members_norm

        if best_disp and best_total >= args.min_count:
            collapsed[key] = (best_disp, best_total, best_members)

    log.info(f"collapsed entries: {len(collapsed)}")

    # 4) Split by first letter and write
    per_letter: Dict[str, List[Tuple[str, int, List[Tuple[str, int]]]]] = defaultdict(list)
    for _k, (disp, w, members) in collapsed.items():
        ch = disp[0].upper()
        if "A" <= ch <= "Z":
            per_letter[ch].append((disp, w, members))
    for L in list(per_letter.keys()):
        per_letter[L].sort(key=lambda x: x[0].lower())

    # letters selection
    if args.letters == "A-Z":
        targets = list(string.ascii_uppercase)
    else:
        spec = args.letters.strip().upper()
        targets: List[str] = []
        for chunk in spec.split(","):
            chunk = chunk.strip()
            if re.fullmatch(r"[A-Z]-[A-Z]", chunk):
                a, b = chunk.split("-")
                for c in range(ord(a), ord(b) + 1):
                    targets.append(chr(c))
            elif re.fullmatch(r"[A-Z]", chunk):
                targets.append(chunk)
        targets = sorted(set(targets))
    log.debug(f"targets: {targets}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    written = 0
    for L in targets:
        items = per_letter.get(L, [])
        log.info(f"{L}: {len(items)} entries -> {OUT_DIR / (L + '.md')}")
        write_letter(L, items)
        if items:
            written += 1

    if written == 0:
        log.error("no entries survived filters; nothing written")
        sys.exit(3)

    log.info(f"done. wrote {written} letter files to {OUT_DIR.resolve()}")


if __name__ == "__main__":
    main()
