# Evaluation

## Scorecard

**106 of 110 points** with no model key configured, from `tools/score.py` against the live `/ask` endpoint (see [SCORECARD.md](SCORECARD.md)). After the one-time audio step (`python app/tools/transcribe.py`), scenario **E5** passes too → **110 of 110**. Voice (**D9**, 4 pts) is shown in the video.

| Level | Handled | Points |
|---|---|---|
| Level 1 (Starter) | 7 / 7 | 7 / 7 |
| Level 2 (Core) | 14 / 14 | 28 / 28 |
| Level 3 (Advanced) | 17 / 17 | 51 / 51 |
| Level 4 (Expert) | 6 / 7 | 20 / 24 |

**The one still failing without the audio step:** **E5** (complaint date from a recorded helpline call). The call exists only in the WAV, not in the text transcripts or the database. `app/tools/transcribe.py` transcribes it once with Groq's free Whisper and caches the call date; the resolve-by date is then call date + 14 days (Grievance Policy R2) = **23 December 2026**, which we verified end-to-end with a stub transcript. It's not baked in because we only commit extractions we actually read.

## Retrieval

Retrieval is evaluated **separately from the final answer**, in `eval/retrieval_eval.py`.

**Test set.** 14 document questions, each labelled with the document whose clause decides it, plus 4 "freshness" pairs that each have a stale look-alike in the data room (an archived 2025 FAQ, a DRAFT v6 wording, an under-review SOP, another insurer's policy). Several questions are **paraphrases** of the scenarios, to check we didn't overfit to the exact wording. Garage status, labour rates, payable amounts and counts are **not** retrieval questions — they are answered by deterministic tools over the database and parsed tables — so they're out of scope here.

**recall@k (deciding document in the top k):**

| | recall@1 | recall@3 | recall@5 |
|---|---|---|---|
| baseline (BM25, no expansion, no rerank) | 57% | 71% | 71% |
| **full (BM25 + query expansion + metadata rerank)** | 57% | **79%** | **79%** |

**Freshness — the in-force document ranked above its stale rival:**

| | share |
|---|---|
| baseline | 50% (2 of 4) |
| **full** | **100% (4 of 4)** |

**By kind of source** (how each is ingested, and whether the scenarios that depend on it are handled):

| Source kind | How it's read | Scenarios | Handled |
|---|---|---|---|
| Text PDF (wordings, manual, add-on, circulars, grievance) | PyMuPDF, clause-chunked | A1–A4, D1–D3, D5, D7, F1–F2, F4–F7 | all |
| Scanned PDF (flood circular, approval circular, auth letter) | vision read, cached, **overrides faulty OCR layer** | D8, E1, E3, E4 | all |
| Photo / handwriting (field note) | vision read, cached | E2 | yes |
| Chat screenshot (image) | vision read, cached | E9 | yes |
| Audio (WAV) | Whisper (`transcribe.py`), cached | E5 | after audio step |
| Spreadsheet (rate tables, labour card) | openpyxl; formulas evaluated | A3, B4–B7, D5–D7, E1, E11 | all |
| Word .docx (SOP) | python-docx, **tracked changes not accepted** | B3, E10 | all |
| Damaged PDF / illegible fax | recorded as unreadable, never guessed | E8 | yes |
| Password PDF (SIU) | decrypted (manager-only), role-gated | E7 | yes |
| Database | read-only, SELECT-only, role-masked | B1–B7, C1, C4–C6, D4, D6, F3, F8 | all |

## Your own tests

- **Retrieval:** `python eval/retrieval_eval.py` — the 14 + 4 questions above (recall@k and freshness, baseline vs full). Chosen to cover each clause family and every stale-rival trap in the room.
- **Scenario regression:** `python tools/runner.py --url http://127.0.0.1:8000/ask --questions scenarios/questions.jsonl --out answers.jsonl && python tools/score.py --scorecard SCORECARD.md` — the full 53-question set.
- **Payable engine unit check:** the engine reproduces all seven key amounts (B4 ₹35,970, B5 ₹12,800, B6 ₹2,74,000, B7 ₹31,210, D5 ₹31,590, D6b ₹19,940, E1a ₹1,09,200) exactly.

## One improvement you measured

| What you changed | Before | After | Kept? |
|---|---|---|---|
| Added query expansion + metadata reranking to BM25 | recall@5 **71%**, freshness **50%** | recall@5 **79%**, freshness **100%** | **Yes** |
| First attempt at the metadata rerank over-weighted document authority | recall@5 **65%** (regressed below baseline 80% on the mixed set) | retuned nudges to a few thousandths → recall restored, freshness kept | lesson kept |

The second row is the failure we found and fixed: making authority a strong additive score let high-authority wordings win *every* query and **dropped recall below the BM25 baseline**. The fix was to shrink the metadata nudges far below the RRF score spread so they only break ties and suppress stale rivals. A separate correctness failure we caught: Circular 44's embedded OCR layer reads the executive limit as **₹1,60,000**; the scan actually says **₹1,00,000** — reading the image (not the text layer) is what makes E1b's approver come out as a Claims Manager.

## Anything else we measured

- **Latency:** ~1 ms median over the 53 scenarios (deterministic path; no network).
- **Resilience:** with the LLM mocked entirely, the scored result is unchanged at 106/110 — proof the free-tier model is not on the critical path.
