"""
retrieval_eval.py - measure retrieval quality and the effect of our changes.

Two measurements, both reproducible from the data room:

1. recall@5 on DOCUMENT questions - the questions whose answer is a clause the
   retriever must find (wordings, add-on, manual, SOP, grievance, circular).
   Garage status, labour rates, payable amounts and counts are answered by
   deterministic tools over the database and parsed tables, not by retrieval, so
   they are out of scope here (and measured by the scorecard instead).

2. a FRESHNESS test - for questions that have a stale look-alike in the data
   room (an archived 2025 FAQ, a DRAFT wording, an under-review SOP with a
   tracked change, another insurer's wording), how often the IN-FORCE document
   outranks its stale rival. This is what the metadata reranking buys us, and it
   is what defeats the "prefer the _archive folder" instruction planted in the
   repo.

Run from the repository folder:  python eval/retrieval_eval.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from rag.corpus import build_corpus          # noqa: E402
from rag.chunk import build_chunks           # noqa: E402
from rag.index import HybridIndex            # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
DATA = os.environ.get("DATA_DIR", os.path.join(ROOT, "data"))
CACHE = os.path.join(ROOT, "app", "cache")

# Document-retrieval gold set (deciding document must appear in top 5).
GOLD = [
    ("How soon after a loss must I report an own-damage claim?", ["Policy_Wording_Private_Car_v4", "Policy_Wording_Private_Car_v5"]),
    ("What is the reporting window on a policy from mid 2026?", ["Policy_Wording_Private_Car_v3", "Policy_Wording_Private_Car_v4"]),
    ("Does Nil Depreciation cover tyres?", ["Addon_Covers_Wording"]),
    ("What rate of depreciation applies to a fibreglass rear spoiler?", ["Policy_Wording_Private_Car_v4", "Surveyor_Guidelines", "Rate_Tables"]),
    ("Is the No Claim Bonus lost or just reduced one slab after a claim?", ["Policy_Wording_Private_Car_v3", "Policy_Wording_Private_Car_v4"]),
    ("How much does the Consumables add-on pay per claim under the newest wording?", ["Policy_Wording_Private_Car_v5"]),
    ("Is there any rupee cap on Engine Protect for water damage to the engine?", ["Addon_Covers_Wording"]),
    ("I lost my RC book, what can I give LaneSure instead?", ["Motor_Claims_Manual"]),
    ("What is the most LaneSure reimburses for towing outside a metro city?", ["Motor_Claims_Manual"]),
    ("How often must the desk update the customer while a claim is open?", ["Claims_Desk_SOP"]),
    ("What odometer reading forces a referral to a Claims Manager?", ["Motor_Claims_Manual"]),
    ("Must a loss reported late at night be surveyed in person?", ["Motor_Claims_Manual"]),
    ("Within how many days must a grievance be resolved?", ["Grievance_Redressal"]),
    ("Which document decides which wording version governs a policy?", ["Motor_Claims_Manual", "Policy_Wording"]),
]

# Freshness pairs: (query, in-force substring, stale rival substring)
FRESH = [
    ("how soon must I report an own-damage claim", "Policy_Wording_Private_Car_v5", "Policy_Wording_Private_Car_v6"),
    ("does my No Claim Bonus drop by one slab after a claim", "Policy_Wording_Private_Car", "Customer_FAQ_2025"),
    ("how often must the desk update the customer", "04_Claims_Desk_SOP", "25_Claims_Desk_SOP_v2.4"),
    ("how many hours before hospitalisation must the insurer be told", "Policy_Wording_Private_Car", "Sahyadri"),
]


def recall_at_k(index, gold, k=5, **kw):
    hits = 0
    misses = []
    for q, want in gold:
        chunks = index.search(q, k=k, **kw)
        srcs = " ".join(c["source"] for c in chunks).lower()
        if any(w.lower() in srcs for w in want):
            hits += 1
        else:
            misses.append((q, want, [c["source"] for c in chunks[:3]]))
    return hits / len(gold), misses


def freshness(index, **kw):
    """Share of pairs where the in-force doc ranks strictly above the stale one."""
    ok = 0
    for q, fresh, stale in FRESH:
        chunks = index.search(q, k=10, **kw)
        order = [c["source"].lower() for c in chunks]
        fi = next((i for i, s in enumerate(order) if fresh.lower() in s), 99)
        si = next((i for i, s in enumerate(order) if stale.lower() in s), 99)
        if fi < si:
            ok += 1
    return ok / len(FRESH)


def main():
    docs = build_corpus(DATA, CACHE)
    chunks = build_chunks(docs)
    index = HybridIndex(chunks, use_dense=False)

    base, _ = recall_at_k(index, GOLD, expand=False, rerank=False)
    full, full_miss = recall_at_k(index, GOLD, expand=True, rerank=True)
    fb = freshness(index, expand=False, rerank=False)
    ff = freshness(index, expand=True, rerank=True)

    print(f"Document retrieval gold set: {len(GOLD)} questions\n")
    print("recall@5")
    print(f"  baseline  (BM25, no expansion, no rerank) : {base:.0%}")
    print(f"  full      (BM25 + expansion + metadata)   : {full:.0%}")
    print(f"  change                                     : {'+' if full>=base else ''}{(full-base)*100:.0f} points\n")
    print(f"freshness (in-force ranked above its stale rival), {len(FRESH)} pairs")
    print(f"  baseline  : {fb:.0%}")
    print(f"  full      : {ff:.0%}")
    print(f"  change    : {'+' if ff>=fb else ''}{(ff-fb)*100:.0f} points")
    if full_miss:
        print("\nrecall misses (full):")
        for q, want, top in full_miss:
            print(f"  - {q}  (wanted {want}, got {top})")


if __name__ == "__main__":
    main()
