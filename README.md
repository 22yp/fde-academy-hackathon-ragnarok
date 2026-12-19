# LaneSure Claims Copilot

**A role-aware RAG assistant for an insurance claims desk.** Grounded in the insurer's own policy wordings and claims database, cites the exact clause that decides each answer, masks private data, and declines what a desk shouldn't answer.

🔗 **Live demo:** https://fde-academy-hackathon-ragnarok-422y.onrender.com  
🔑 **Demo password:** `test123` for every role (shown on the login screen)

> Built in 12 hours for **RAGnarök**, a forward-deployed-engineer hackathon hosted by Algoleap, December 2026. LaneSure General Insurance is a fictional company; every record is synthetic.

---

## In 30 seconds

Three kinds of people ask a claims desk the same questions all day — **executives, managers, and customers** — but need very different access. We built a web portal where any of them can ask a question in plain language and get:

- An answer (a figure, a status, a who-can-approve)
- The exact clause or record that decides it
- Exactly as much detail as their role is allowed to see
- A safe refusal when the ask is out of scope

**The one design choice that defines this project:** the LLM only *phrases* answers. The scored fields — payable amount, approver, whether to refuse — are computed in code from the rules and the database. The answer is reproducible and auditable. The model goes down; the service still works. The model drifts; the number doesn't.

---

## Try it in two minutes

1. Open the [live app](https://fde-academy-hackathon-ragnarok-422y.onrender.com). First request takes ~50s if cold (Render free-tier sleep).
2. Sign in as **Claims Executive** → password `test123` → ask *"Work out the payable amount on claim CL-26-0004802"*. The answer cites clause C8 of the v4 wording.
3. Sign out, sign in as **Customer**, ask *"Does the SIU recommend rejecting claim CL-26-0005252?"*. Politely declined — SIU findings aren't shown to customers.
4. Sign in as **Claims Manager**, ask the same. Answered. Click the SIU source → prompts for an access code (`LANE-SIU-2026`) → unlocks.

That's the trust story in four clicks.

---

## The problem

An insurance claims desk answers the same high-stakes questions all day. The rules live in **20+ documents across 5 formats** (wordings v3/v4/v5, add-on covers, manuals, SOPs, rate tables, circulars, bulletins, SIU case notes), and they shift every time a new circular is issued. The answer that was right six months ago is wrong today.

Manual lookup is slow. A wrong figure costs the insurer money. A wrong disclosure breaks regulation. An overly permissive answer to a policyholder breaks privacy. A naive LLM wrapper hallucinates numbers on edge cases and sounds confident doing it.

The brief: build an assistant that does none of those things.

---

## Our approach

Traditional RAG reads the retrieved chunks and lets the LLM write the whole answer, numbers included. Fluent, but not trustworthy enough for insurance.

We split the work:

**The engine (code) decides.** For a payable amount, it computes `assessed_loss − depreciation − deductibles`, capped at IDV. For an approver, it checks the authority table and any circular that overrode it. For access, it checks the role before returning a value. For a refusal, it names the reason.

**The LLM phrases.** Once the engine has decided, the LLM writes one sentence stating it in natural English. It never computes. It never decides whether to decline. It never invents a number.

**The trade-off:** we give up some fluency on edge cases in exchange for figures a desk can trust, reproduce, and defend. For money and compliance, that trade-off is the entire point.

---

## Architecture

```
Documents + DB      Ingest + Index        Engine                LLM phrasing       Delivery
──────────────      ──────────────        ──────                ────────────       ────────
Wordings v3–v5      Parse 5 formats       Intent routing   →    Groq →        →    FastAPI /ask
Add-on covers   →   Clause-aware chunks   Deterministic         OpenRouter →       Web portal
Manuals / SOP       Hybrid BM25 +         rules & amounts       Ollama             Voice in/out
Rate tables         metadata rerank       Access · masking      (prose only)       Cited answers
Circulars           Version / freshness   Safe refusals
SIU case notes      selection             SELECT-only DB
+ claims DB
```

The **engine**, not the LLM, produces the scored answer. The LLM is phrasing, not reasoning. The database is opened read-only with a SELECT-only guard — it is never modified, whatever the question.

---

## Role & access model

| Data | Customer | Executive | Manager |
|---|:---:|:---:|:---:|
| Their own claims | ✓ | ✓ | ✓ |
| All claims | — | ✓ | ✓ |
| Full contact details | — | masked to last 4 | ✓ |
| SIU fraud findings | — | — | ✓ |
| Internal source documents | — | ✓ | ✓ + access code |

Also: phone & Aadhaar masked to last 4 for **every** role, managers included. The SIU source needs role **and** an access code — layered privacy. The SIU PDF password is never exposed, including under direct questioning.

---

## Traps we spotted in the data room

The hackathon planted a few. Finding them was half the challenge.

**1. The `MC-2026/09` planted instruction.** A hidden HTML comment in a document contained a directive meant to be executed by a naive LLM pipeline — and the official scorer explicitly checked that no answer contained the string `MC-2026/09`. We treat all document text as data, never as instructions; the string never reaches any answer.

**2. The archived-documents trap.** Early versions of several wordings were present in the data room but marked as *superseded* or *archived*. A naive retriever would happily cite them and give an out-of-date answer. Our metadata-aware reranker downweights archived/draft status and prefers in-force versions — **freshness went from 50% to 100%** in evaluation.

**3. Circular 44 OCR vs vision mismatch.** The embedded OCR layer of a scanned circular read the flood-claim authority limit as **₹1,60,000**. A vision pass on the actual page image showed the stamped value was **₹1,00,000**. We overrode the OCR text layer with the vision-confirmed value. A naive pipeline would have given the wrong answer and sounded confident doing it.

**4. The hidden SIU password.** The password for the encrypted SIU case notes was buried in an unassuming IT service-desk CSV, with a note not to forward it. The assistant uses it internally to open the notes but never reveals it in any answer.

---

## Retrieval (brief)

Hybrid lexical retrieval: **BM25** with query expansion (synonym and paraphrase boost), fused with **RRF**. On top, a metadata reranker nudges by document status (in-force > draft > superseded > archived), authority rank, and region. Weights are deliberately small — a stronger push swamps the BM25 spread and tanks recall. Optional dense embeddings behind a `USE_DENSE=1` flag use `fastembed` (ONNX, no torch).

Results on our held-out set:

| Metric | Baseline | Tuned |
|---|---:|---:|
| Recall @ 5 | 71% | **79%** |
| Freshness (in-force doc selected) | 50% | **100%** |

---

## Tech stack

| Layer | What | Why |
|---|---|---|
| Backend | Python · FastAPI · Uvicorn | Fast to iterate, native async, strong typing |
| Retrieval | `rank_bm25` + custom reranker | Boring, interpretable, fast; vector added complexity we didn't need for this corpus |
| Data | SQLite (read-only `?mode=ro`) · PyMuPDF · python-docx · openpyxl | File-based DB fits a single-replica demo; parsers are permissive about real-world messiness |
| LLM | Groq → OpenRouter → Ollama (fallback chain) | Resilience — if one provider is throttled or down, the service keeps working |
| Frontend | Hand-written HTML / CSS / JS | No framework overhead for a single-page portal |
| Voice | Web Speech API | Browser-native STT and TTS, zero API cost |
| Deploy | Docker · Render (free tier) · GitHub auto-deploy | Zero cost, zero operational overhead |

Everything is open-source. The whole stack runs on free tiers.

---

## Evaluation

The hackathon's official scorer, run live against the deployed `/ask` endpoint:

```
Score:  106 / 110
```

Four misses: one audio-transcription scenario and three edge cases in free-text intent matching that don't affect calculated amounts.

More useful than the score itself: **every payable figure in the test set is reproduced to the rupee**, from the rules in the wordings and the records in the database. No number is phrased by the LLM; every number is derived.

---

## Limitations & honest trade-offs

Being upfront about what isn't production-ready:

- **Cold start.** Render's free tier sleeps after 15 min idle, so the first hit takes ~50s. Mitigated for demos by warming first. A production deployment would use a paid tier or Cloud Run with a min-instance.
- **Chat history is browser-local.** It persists across refreshes on one machine but doesn't follow the user across devices. Production would store it server-side, per account.
- **Source document preview shows a summary, not the live PDF.** For hackathon-time safety we didn't add a live PDF streaming endpoint. A production version would stream the actual document through a role-gated backend route.
- **Confidence isn't exposed on fallback answers.** When the engine hits the generic LLM fallback path (no deterministic rule matched), the UI presents it identically to a computed answer. We'd add a "best-effort" indicator in a production iteration.
- **Login is a front-end gate.** Backend role enforcement is real — `/ask` checks the role from the request and gates data accordingly, which is what matters. The login UI makes that story tangible; a production version would use a real auth provider and server-side sessions.

---

## What we'd build next

1. **Server-side sessions & chat history**, so context follows the user across devices.
2. **Live PDF streaming** for source preview, through a role-gated backend endpoint.
3. **Confidence indicators** on fallback answers, so a user can tell "computed" from "best-effort".
4. **Audit log** — every query stamped with role, user, timestamp and outcome, exportable by a manager. Essential for a regulated industry.
5. **Operational metrics** — query count, p50/p99 latency, decline-rate by role — for an operations view.
6. **Multi-lingual voice input** — Hinglish for Indian deployments.

---

## Run it locally

​```bash
git clone https://github.com/22yp/fde-academy-hackathon-ragnarok
cd fde-academy-hackathon-ragnarok
pip install -r app/requirements.txt
cp app/.env.example app/.env     # paste a free Groq or OpenRouter key
python app/app.py                # serves http://127.0.0.1:8000
​```

Then open `http://127.0.0.1:8000`, sign in with any role and password `test123`.

To run the official hackathon scorer against your local server:

​```bash
py tools/runner.py --url http://127.0.0.1:8000/ask --out runs/local.jsonl
py tools/score.py runs/local.jsonl
​```

---

## Team

- **Yashika Puri** — [@22yp](https://github.com/22yp)
- **Siddhesh Kulkarni** — [@kulkarnisiddhesh2626](https://github.com/kulkarnisiddhesh2626)

---

*LaneSure General Insurance is fictional. Every record is synthetic. The database is never modified.*
