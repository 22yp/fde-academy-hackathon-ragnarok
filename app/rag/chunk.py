"""
chunk.py - split documents into clause/section chunks that can be cited.

Insurance text is already structured by clause (F1, C8, N2, 4.6, 7.3, R2, S1...).
We split on those markers so every chunk knows the clause that decides it, which
is what lets a citation name the clause, not just the file.
"""
from __future__ import annotations
import re

# clause markers that appear at the start of a line in each doc type
_PATTERNS = [
    (re.compile(r"^(?P<id>[A-G]\d+[A-Z]?)\s*$"), "clause"),        # wording: F1, C8, C4A
    (re.compile(r"^(?P<id>[NKP]\d+)\s*$"), "clause"),              # add-on: N1, K2, P1
    (re.compile(r"^(?P<id>R\d+)\s*$"), "clause"),                  # grievance: R2
    (re.compile(r"^(?P<id>S\d+)\s*$"), "clause"),                  # surveyor: S1
    (re.compile(r"^(?P<id>\d{1,2}\.\d{1,2})\b"), "section"),       # manual: 4.6, 7.3
    (re.compile(r"^(?P<id>\d{1,2})\.\s+[A-Z]"), "section"),        # SOP: "5. Approval authority"
]


def _locator_for(line):
    for pat, kind in _PATTERNS:
        m = pat.match(line.strip())
        if m:
            return kind, m.group("id")
    return None, None


def chunk_document(doc, max_chars=1200):
    """Yield chunk dicts for one corpus document."""
    text = doc["text"] or ""
    source = doc["source"]
    base = {k: doc[k] for k in ("source", "relpath", "doc_type", "version",
                                "status", "region", "access", "authority", "meta")}

    # Spreadsheets: one chunk per sheet.
    if doc["doc_type"] in ("rate_table", "garage_register"):
        for block in re.split(r"(?=\[sheet: )", text):
            block = block.strip()
            if not block:
                continue
            sm = re.match(r"\[sheet: ([^\]]+)\]", block)
            loc = f"sheet {sm.group(1)}" if sm else "sheet"
            yield {**base, "locator": loc, "text": block}
        return

    # Clause-structured documents: split on clause markers.
    lines = text.splitlines()
    has_markers = any(_locator_for(ln)[0] for ln in lines)
    if has_markers and doc["doc_type"] in ("wording", "addon_wording", "manual",
                                           "sop", "grievance", "surveyor_guide"):
        cur_loc, cur_kind, buf = None, None, []
        chunks = []

        def emit():
            if buf and "\n".join(buf).strip():
                loc = f"{cur_kind} {cur_loc}" if cur_loc else "preamble"
                chunks.append({**base, "locator": loc, "text": "\n".join(buf).strip()})

        for ln in lines:
            kind, cid = _locator_for(ln)
            if cid:
                emit()
                cur_loc, cur_kind, buf = cid, kind, [ln]
            else:
                buf.append(ln)
        emit()
        for ch in chunks:
            yield ch
        return

    # Everything else (circulars, bulletins, memos, letters, FAQ, csv...):
    # keep whole if short, else split into ~max_chars windows by paragraph.
    paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    buf, size = [], 0
    idx = 1
    for p in paras:
        if size + len(p) > max_chars and buf:
            yield {**base, "locator": f"para {idx}", "text": "\n\n".join(buf).strip()}
            idx += 1
            buf, size = [], 0
        buf.append(p)
        size += len(p)
    if buf:
        yield {**base, "locator": f"para {idx}" if idx > 1 else "full", "text": "\n\n".join(buf).strip()}


def build_chunks(documents):
    chunks = []
    for doc in documents:
        for ch in chunk_document(doc):
            if ch["text"].strip():
                chunks.append(ch)
    return chunks
