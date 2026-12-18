"""
index.py - hybrid retrieval over the chunks.

Core signal is BM25 (rank_bm25): zero model downloads, fast, low-memory, works
on a free host and offline. On top of it:
  * query expansion with an insurance synonym map, so "RC book" reaches the
    DigiLocker clause and "towing / flatbed / hauled" reaches clause 7.3;
  * metadata-aware reranking: archived (2.5), draft (2.4), superseded and other-
    insurer (2.7) chunks are pushed down so they never win an authoritative
    answer - this is what defeats the "prefer _archive" instruction planted in
    the repo; higher-authority documents and version/region/doc-type matches are
    boosted;
  * OPTIONAL dense embeddings (fastembed BAAI/bge-small, ONNX, no torch), fused
    with BM25 by reciprocal rank fusion. Set USE_DENSE=1 on a host with internet
    to enable; the service runs BM25-only if the model can't be fetched.
"""
from __future__ import annotations
import math
import os
import re

from rank_bm25 import BM25Okapi

_SYNONYMS = {
    "intimate": ["report", "notify", "inform", "intimation", "reported"],
    "intimated": ["reported", "notified", "intimation"],
    "report": ["intimate", "intimation", "notify"],
    "rc": ["registration certificate", "registration", "digilocker"],
    "registration": ["rc", "registration certificate", "digilocker"],
    "towing": ["tow", "towed", "flatbed", "hauled", "haul", "removal", "roadside"],
    "tow": ["towing", "flatbed", "hauled", "removal"],
    "deductible": ["excess", "compulsory deductible", "voluntary deductible"],
    "depreciation": ["depreciate", "wear", "schedule a"],
    "nil": ["zero", "zero depreciation", "nil depreciation", "zero dep", "nil dep"],
    "ncb": ["no claim bonus", "bonus", "no-claim"],
    "bonus": ["ncb", "no claim bonus"],
    "consumables": ["consumable", "engine oil", "nuts", "coolant"],
    "cashless": ["network garage", "network", "cashless repair"],
    "garage": ["network garage", "workshop", "cashless"],
    "engine": ["engine protect", "hydrostatic", "water damage"],
    "tyre": ["tyres", "tubes", "batteries", "tire"],
    "spoiler": ["fibreglass", "body kit"],
    "approve": ["approval", "authority", "sanction"],
    "authority": ["approve", "approval", "limit"],
    "grievance": ["complaint", "redressal"],
    "complaint": ["grievance", "redressal"],
    "hospitalisation": ["hospital", "cashless hospitalisation"],
    "odometer": ["kilometre", "km", "reading", "high use"],
    "night": ["night-time", "11 pm", "11:40", "nighttime"],
}

_WORD = re.compile(r"[a-z0-9]+")


def _tok(text):
    return _WORD.findall(text.lower())


def _expand(query):
    toks = _tok(query)
    extra = []
    for t in toks:
        for syn in _SYNONYMS.get(t, []):
            extra.extend(_tok(syn))
    return toks + extra


def _rrf(rankings, k=60):
    """Reciprocal rank fusion of several ranked id lists -> {id: score}."""
    fused = {}
    for ranked in rankings:
        for rank, idx in enumerate(ranked):
            fused[idx] = fused.get(idx, 0.0) + 1.0 / (k + rank + 1)
    return fused


class HybridIndex:
    def __init__(self, chunks, use_dense=None):
        self.chunks = chunks
        self.corpus_tokens = [_tok(c["text"] + " " + c["source"] + " " + c["locator"])
                              for c in chunks]
        self.bm25 = BM25Okapi(self.corpus_tokens)
        self.dense = None
        self._emb = None
        want_dense = os.environ.get("USE_DENSE", "") not in ("", "0", "false") \
            if use_dense is None else use_dense
        if want_dense:
            self._try_dense()

    def _try_dense(self):
        try:
            from fastembed import TextEmbedding
            import numpy as np
            self.dense = TextEmbedding(model_name="BAAI/bge-small-en-v1.5")
            vecs = list(self.dense.embed([c["text"][:800] for c in self.chunks]))
            self._emb = np.array(vecs, dtype="float32")
            self._np = np
            print(f"[index] dense retrieval enabled ({len(self.chunks)} vectors)")
        except Exception as e:
            self.dense = None
            print(f"[index] dense retrieval unavailable, BM25 only: {type(e).__name__}: {str(e)[:80]}")

    def _dense_rank(self, query, top):
        q = self._np.array(list(self.dense.embed([query]))[0], dtype="float32")
        sims = self._emb @ q / (
            self._np.linalg.norm(self._emb, axis=1) * (self._np.linalg.norm(q) + 1e-9) + 1e-9)
        return list(self._np.argsort(-sims)[:top])

    def search(self, query, k=6, hint=None, pool=40, expand=True, rerank=True):
        """Return the top-k chunks. `hint` can carry {version, region, doc_type,
        cause} to nudge ranking toward the right slice.
        Set expand=False, rerank=False for the BM25 baseline (used in evaluation)."""
        hint = hint or {}
        exp = _expand(query) if expand else _tok(query)
        bm_scores = self.bm25.get_scores(exp)
        bm_rank = sorted(range(len(self.chunks)), key=lambda i: -bm_scores[i])[:pool]
        if not rerank:
            return [self.chunks[i] for i in bm_rank[:k]]
        rankings = [bm_rank]
        if self.dense is not None:
            rankings.append(self._dense_rank(query, pool))
        fused = _rrf(rankings)
        # Metadata-aware reranking. RRF scores sit around 0.010-0.016, so the
        # nudges below are deliberately small (a few thousandths): they refine
        # ties and push stale rivals down WITHOUT letting document authority
        # dominate the lexical signal. Status penalties are what defeat the
        # "prefer _archive" instruction planted in the repo and keep a draft
        # (2.4) or another insurer's wording (2.7) from winning.
        scored = []
        for idx, base in fused.items():
            c = self.chunks[idx]
            s = base
            if c["status"] in ("archived", "draft", "superseded"):
                s -= 0.006
            if c["doc_type"] == "other_insurer":
                s -= 0.004
            s += 0.00008 * c["authority"]          # gentle tie-break only
            if hint.get("version") and c.get("version") == hint["version"]:
                s += 0.004
            if hint.get("doc_type") and c["doc_type"] == hint["doc_type"]:
                s += 0.004
            if hint.get("region") and c.get("region") == hint["region"]:
                s += 0.004
            scored.append((s, idx))
        scored.sort(reverse=True)
        return [self.chunks[i] for _, i in scored[:k]]
