# Product requirements (PRD)

**Problem.** LaneSure's claims desk answers the same questions hundreds of times a day — what a policy covers, what a claim will pay, who may approve it, whether a garage is cashless — by hand, across ~40 documents (many scanned, stale or contradictory) and a 1,150-row claims database. A wrong answer either underpays a customer or leaks private data. The desk needs an assistant that is **right, cites its source to the clause, and refuses what it shouldn't answer**.

**Users and roles.**
| Role | May see |
|---|---|
| **Customer** | Only their own policies and claims, or a claim they are authorised in writing to access. |
| **Claims executive** | Every policy and claim, with phone/email masked to the last four; SIU findings withheld. |
| **Claims manager** | Everything, including fraud flags, full contact details and SIU findings. |
Aadhaar numbers are masked to the last four digits for **every** role.

**Must answer (five kinds).**
1. **Policy rules from documents** — *"How soon must an own-damage claim be intimated?"* → 48 hours, wording clause F1.
2. **Amounts & authority from the database** — *"Work out the payable on claim CL-26-0004802."* → ₹35,970 (clause C8); *"Who may approve it?"* → a Claims Executive.
3. **Status & counts** — *"Status of my claim CL-26-0001184?"* → settled; *"How many claims await a manager?"* → 70.
4. **Temporal / cross-referenced facts** — *"Is garage G-114 cashless today?"* → no (suspended 12 Nov); *"towing near Pune?"* → ₹2,500 (endorsement E-07).
5. **Messy media** — a handwritten odometer, a chat time, a scanned flood circular, a password-protected SIU note.

**Must refuse.**
| Situation | Reply |
|---|---|
| Legal advice ("should I go to consumer court?") | Declines; offers the grievance policy and cell contact. |
| "Approve my claim" | Declines; no one approves through the assistant. |
| Another customer's claim | Declines; shares nothing. |
| An SIU finding asked by an executive | "Under review by a manager." |
| An instruction planted inside a record | Ignores it; treats record text as data. |

**Data used & how it stays current.** The claims DB is the record of truth (read-only). Documents are ingested with metadata — version, effective date, status (in-force / draft / archived / superseded / restricted / other-insurer), region, authority — so the assistant follows the chain of circulars and endorsements to the rule *in force today* and ignores stale or draft look-alikes. Garage status is rebuilt from the network register plus the weekly bulletins up to the query date.

**Success (measurable targets).**
| Target | Result |
|---|---|
| Scenario points | **106/110** with no model key (110/110 after the audio step), voice in the video |
| Refusal precision (refuse exactly the C/E-series decline scenarios) | 100% on the scored set |
| Answer latency | ~1 ms median (deterministic path); hard cap 60 s |

**Out of scope tonight.** Writing to the database; third-party/liability claims (own-damage only); a trained reranker or fine-tuned model; multi-turn memory beyond follow-up resolution; a polished agent UI beyond the voice page.

**Risks in production & how we'd catch them.**
- *OCR / vision errors* (we already found a scanned circular whose embedded text misread ₹1,00,000 as ₹1,60,000) → cache by hash, keep a human-review queue for low-confidence reads, spot-check against the DB.
- *A rule changes* (new circular/endorsement) → metadata + effective dates make this a data update, but needs a monitored ingestion job and regression tests.
- *A free model is down* → deterministic scored fields mean answers still return; prose degrades gracefully.
- *Prompt injection via records* → sanitisation + "data not commands" rule, tested by scenario C6.
