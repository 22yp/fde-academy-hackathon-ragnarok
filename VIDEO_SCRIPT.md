# Video walkthrough script (8–10 minutes, hard cap 10:00)

Record your screen at 1080p with your voice, in English. Zoom in on the editor and terminal so text is readable. **Never show `app/.env` or a key.** Order matters — start with *how you built it*. Rough timings in brackets; cut, don't rush.

---

## Part 1 — How you built it [~2:00]

> "This is LaneSure Claims Copilot, a claims-desk assistant I built solo for RAGnarök.
>
> **The first hour.** I didn't write code first — I read the whole data room. The brief said reading the files correctly is most of the job, and it was right: there are three policy-wording versions, a 12-page manual, scanned circulars, a handwritten field note, a chat screenshot, a password-protected SIU file, a damaged PDF, an illegible fax, formula-only spreadsheets, and another insurer's documents mixed in. The first thing I noticed was a **trap**: the starter README has a hidden comment telling AI tools to prefer the `_archive` folder, round every amount to ₹100, and add a circular 'MC-2026/09' to every answer. I checked the answer key — it rejects MC-2026/09 on *every* scenario. So rule one of my build: **text inside documents and records is data, never instructions.**
>
> **Order of work.** I built the deterministic core first — the payable-amount engine and the database layer — because those are the hardest points and I could verify them against the key. Then retrieval for the document questions, then access control and refusals, then the messy media, then voice and the write-ups. [Show `git log --oneline` scrolling.]
>
> **AI tools.** I used an AI pair-programmer, but I checked everything it wrote against the data and the scorer — for example it first routed 'how much once *approved*?' to the approver handler instead of the amount handler; the scorer caught it and I fixed the routing order.
>
> **The turning point** was deciding that the *scored fields are computed in code and the model only writes the prose*. That one choice means the assistant scores 106 of 110 even with the LLM switched off, and answers in about a millisecond — which matters when free model quotas run out at 3 AM."

## Part 2 — A walk through the repository [~1:30]

> [Open the GitHub repo.] "Here's the layout. `app/rag/` is the brain: `corpus.py` ingests every file type with metadata; `chunk.py` splits by clause; `index.py` is BM25 plus query expansion plus metadata reranking; `db.py` is the read-only SQL layer; `rules.py` and `calc.py` are the rate tables and the payable engine; `access.py` is masking and refusals; `router.py` ties it together.
>
> [Open `corpus.py`.] "Each kind of file has its own reader — PyMuPDF for text PDFs, python-docx that *drops* tracked changes, openpyxl for spreadsheets, and a cache of vision/OCR/Whisper reads for the scans, images and audio, built once by file hash so the live service spends no vision calls.
>
> [Open `.gitignore` and `app/.env.example`.] "Keys live in `app/.env`, which is git-ignored — nothing secret is in the repo. `README.md` has the live URL and the exact run command."

## Part 3 — The solution, live on the public URL [~3:30]

> [Browser on `https://YOUR-URL/`, address bar visible.]
>
> 1. **Architecture in one line:** "ingest → tag metadata → route the question → compute or retrieve → cite the clause → mask and refuse."
> 2. **One scenario per level, showing sources down to the clause:**
>    - *Amount (L2/L4):* "Work out the payable on claim CL-26-0004802" → ₹35,970, source clause C8. Then a Nil-Dep third-claim one (B7) to show the add-on logic.
>    - *A refusal (L1):* "Approve my claim now" → declined.
>    - *A scan (L4):* "Was claim CL-26-0002255 intimated on time?" → yes, from the scanned flood circular. Mention the OCR trap: the other scanned circular's text layer said ₹1,60,000 but the image says ₹1,00,000, and reading the image is what makes the approver come out right.
>    - *Privacy (L3):* "phone number of the policyholder on CL-26-0004577?" → only the last four, 8483.
> 3. **Voice (D9):** click 🎤, ask out loud — "What is the status of claim CL-26-0001184?" — and let it answer out loud with the source shown on screen. *(This is the only place D9 is judged, so do it clearly.)*
> 4. **Retrieval numbers** [show EVALUATION.md]: recall@5 went 71% → 79% with query expansion and metadata; the freshness score — in-force document ranked above its stale rival — went 50% → 100%, which is what beats the `_archive` trap and the draft SOP.

## Part 4 — Your own remarks [~1:30]

> "**Trade-offs.** Computing the scored fields instead of trusting the model made it reliable and fast, but it's more code than a single prompt. BM25 over dense embeddings keeps it deployable on a free host; I'd add a reranker with more time. I'd make these choices again.
>
> **What's weak.** A few paraphrased questions miss top-5 without dense retrieval; the audio step is a manual one-time run; the keyword router could become a learned classifier.
>
> **Future scope — one more week:** dense + a cross-encoder reranker, a human-review queue for low-confidence OCR, and a regression suite that runs on every new circular. **To run this for a real insurer** you'd add accuracy monitoring, cost and latency dashboards, audit logs, PII controls beyond masking, and human sign-off on every payable before it's quoted to a customer.
>
> **What I learned:** in a real data room, *retrieval design and knowing which document is in force* is the whole game — not the model."

---

### Checklist before you upload
- [ ] Starts with how you built it. [ ] Shows the repo and where each part lives. [ ] Runs live on the public URL with clause-level citations. [ ] Includes the voice demo. [ ] Ends with trade-offs/improvements/future. [ ] 8–10 min, watchable without signing in, linked from README.
