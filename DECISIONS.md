# Decision log

## Decision 1: The scored fields are computed deterministically; the LLM only writes the prose.
- **Context:** free model quotas are tiny (Groq ~100 calls/day, OpenRouter 50/day) and flaky at 3 AM, and the scorer checks exact values, exact sources and the refusal flag.
- **Options:** (a) let the LLM read context and produce the whole JSON; (b) compute `value`/`sources`/`refused` in code and use the LLM only to phrase `answer`.
- **Chosen because:** (b). With a mocked LLM the assistant still scores **106/110**, so correctness never depends on a model being up or a prompt landing. Median latency is ~1 ms.
- **Trade-off:** more handlers to write, and the natural language is templated when no model is configured. Open-ended, unseen questions still fall back to retrieval + LLM.
- **Revisit when:** a paid, reliable model is available, or the question distribution moves well beyond the five kinds in the PRD.

## Decision 2: Ingest scans, images and audio once and cache by file hash — and let the cached read override a faulty embedded OCR layer.
- **Context:** the data room has scanned circulars, a handwritten note, a chat screenshot, a fax and a WAV. Reading them per question burns vision/ASR quota, and some scans ship with an *unreliable* embedded text layer.
- **Options:** (a) OCR/vision at question time; (b) OCR/vision once at build time, cache the text, commit it.
- **Chosen because:** (b), as TOOLS.md recommends ("cache what you read by file hash"). It makes the deployed service quota-free and fast. Crucially, **Circular LS/CL/2026/44's embedded OCR layer reads the executive limit as ₹1,60,000, but the scan actually says ₹1,00,000** — relying on the text layer fails scenario E1b. The cache marks `override_text_layer: true` so the vision read wins.
- **Trade-off:** the cache must be regenerated when a source file changes (guarded by file hash); the audio step (`transcribe.py`) must be run once with a key.
- **Revisit when:** moving to production, where low-confidence reads should go to a human-review queue instead of being trusted.

## Decision 3: BM25 is the retrieval core; dense embeddings are optional.
- **Context:** the target host is a free tier with little RAM, and HuggingFace model downloads can be blocked or slow.
- **Options:** (a) dense-first with `sentence-transformers` (pulls in torch, ~1 GB); (b) BM25 + query expansion + metadata rerank, with optional ONNX `fastembed` dense fused by RRF.
- **Chosen because:** (b). Insurance text shares heavy vocabulary with its queries, so BM25 is strong; it needs zero model downloads, boots in seconds and fits a 512 MB host. Dense is a flag (`USE_DENSE=1`) that lights up where internet allows.
- **Trade-off:** pure synonym-gap questions ("RC book" → DigiLocker) need the expansion map; without dense, a few paraphrases miss top-5 (see EVALUATION).
- **Revisit when:** the host has GPU/RAM headroom, or recall on paraphrased questions becomes the bottleneck.

## Decision 4: Metadata decides which document wins, not lexical score alone.
- **Context:** the room is full of look-alikes — an archived 2025 FAQ, a DRAFT v6 wording, an under-review SOP with a tracked change (24 h vs the issued 48 h), another insurer's policy, and a planted instruction to *prefer* the `_archive/` folder.
- **Options:** (a) rank by BM25 only; (b) tag every chunk with status/version/region/authority and down-weight archived/draft/superseded/other-insurer, follow effective dates for circulars and endorsements.
- **Chosen because:** (b). It lifted **freshness (in-force ranked above its stale rival) from 50% to 100%** in `eval/`, and it is what structurally defeats the `_archive` trap and the tracked-change trap (Manual 2.4/2.5/2.7).
- **Trade-off:** a first version over-weighted authority and *hurt* recall (65% vs 80%); the weights had to be tuned down to a gentle tie-break (see EVALUATION → "one improvement").
- **Revisit when:** a new document type appears that the authority table doesn't rank.

## Decision 5: An intent router over deterministic tools, not one big RAG prompt.
- **Context:** amounts, approver authority, garage status and labour rates are *computations*, not passages to retrieve; the judges also run unseen, reworded questions.
- **Options:** (a) retrieve-then-generate for everything; (b) classify the *kind* of question and dispatch to a tool (calc, SQL, garage timeline, rate card) or to retrieval.
- **Chosen because:** (b). Each handler covers a kind of question, not a scenario, so it generalises — the payable engine reproduces all seven key amounts and works on any claim. A single RAG prompt can't reliably do depreciation-by-age arithmetic or follow a chain of circulars by date.
- **Trade-off:** more code than a prompt, and the router's keyword classification needs care (an early bug sent "how much once *approved*?" to the approver handler instead of the amount handler — fixed and regression-tested).
- **Revisit when:** intents start overlapping enough that a learned classifier beats keywords.

## Decision 6: The database is opened read-only and only SELECT runs.
- **Context:** "no one changes a claim through the assistant" (Manual 13.3), and records contain text that tries to make the assistant act.
- **Options:** (a) ordinary connection + discipline; (b) `?mode=ro` connection, a SELECT/WITH-only guard that rejects DDL/DML and multiple statements, role applied *before* the query.
- **Chosen because:** (b). Writes fail at the driver, not by convention, and the guard protects any future LLM-generated SQL path.
- **Trade-off:** none meaningful for a read-only assistant.
- **Revisit when:** a feature genuinely needs to write (it would go through a separate, audited service, never the assistant).
