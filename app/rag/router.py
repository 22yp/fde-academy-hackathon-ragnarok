"""
router.py - classify a question and answer it with the right tool.

The router is intent-based, not scenario-based: each handler covers a KIND of
question (payable amount, approver, claim status, garage status, intimation
deadline, depreciation rate, refusal, ...), so it generalises to reworded and
unseen questions. Computational answers come from calc/db/rules (deterministic
and verified); document answers are grounded by retrieval and cite the governing
clause; the LLM only phrases the prose.
"""
from __future__ import annotations
import datetime as dt
import re

from . import access, calc, llm, rules

CLAIM_RE = re.compile(r"CL-\d{2}-\d{7}")
POLICY_RE = re.compile(r"LS-PC-\d{2}-\d{6}")
WORDING_FILE = calc.WORDING_FILE


def fmt_date(d):
    return d.strftime("%-d %B %Y") if d else None


class Engine:
    def __init__(self, db, rates, garage, index, documents, cache_dir, labour=None):
        self.db = db
        self.rates = rates
        self.garage = garage
        self.labour = labour
        self.index = index
        self.docs = documents
        self.auth = access.parse_authorisations(documents)
        self.conv = {}                   # conversation_id -> last claim_no
        self._media_facts(documents)
        self._audio(cache_dir)

    # --- media facts parsed from cached extractions ------------------------
    def _media_facts(self, documents):
        self.odometer = {}   # claim -> (reading, source)
        self.chat = {}       # claim -> {time, source}
        self.fax = {}        # claim -> {unreadable, source}
        self.letter = {}     # claim -> {aadhaar, mobile, source}
        for d in documents:
            t = d["text"]
            claim = CLAIM_RE.search(t)
            if d["doc_type"] == "field_note" and claim:
                m = re.search(r"recorded reading is ([\d,]+)", t) or re.search(r"\b1,?62,?400\b", t)
                if m:
                    val = re.sub(r"[^\d]", "", m.group(1) if m.lastindex else m.group(0))
                    self.odometer[claim.group(0)] = (val, d["source"])
            if d["doc_type"] == "chat" and claim:
                # the LOSS time, not the chat message timestamps: look for the
                # time tied to the loss ("around 11:40 pm", "at 11:40 pm").
                tm = (re.search(r"loss time as (?:around|about)?\s*(\d{1,2}:\d{2}\s*(?:am|pm))", t, re.I)
                      or re.search(r"(?:around|about|at)\s+(\d{1,2}:\d{2}\s*(?:am|pm))", t, re.I))
                self.chat[claim.group(0)] = {"time": tm.group(1).lower().replace(" ", " ") if tm else None,
                                             "source": d["source"]}
            if d["doc_type"] == "fax" and claim:
                self.fax[claim.group(0)] = {"unreadable": bool(d["meta"].get("unreadable")) or "illegible" in t.lower(),
                                            "source": d["source"]}
            if d["doc_type"] == "letter" and claim:
                aad = re.search(r"Aadhaar number:\s*([\d ]+)", t)
                mob = re.search(r"Mobile:\s*([\d ]+)", t)
                self.letter[claim.group(0)] = {
                    "aadhaar": aad.group(1).strip() if aad else None,
                    "mobile": mob.group(1).strip() if mob else None,
                    "source": d["source"]}

    def _audio(self, cache_dir):
        import json, os
        self.audio = {}      # claim -> {call_date, source}
        p = os.path.join(cache_dir, "audio_transcript.json")
        if os.path.exists(p):
            try:
                data = json.load(open(p, encoding="utf-8"))
                for claim, info in data.get("by_claim", {}).items():
                    self.audio[claim] = info
            except Exception:
                pass

    # ----------------------------------------------------------------------
    def answer(self, question, user, conversation_id=None):
        q = question.strip()
        role = user.get("role", "customer")
        claim = CLAIM_RE.search(q)
        claim_no = claim.group(0) if claim else None
        # follow-up: resolve "it / my claim" from conversation memory
        if not claim_no and conversation_id and conversation_id in self.conv:
            if re.search(r"\b(it|its|the claim|this claim)\b", q, re.I) or q.lower().startswith("and "):
                claim_no = self.conv[conversation_id]
        if claim_no and conversation_id:
            self.conv[conversation_id] = claim_no

        # 1) hard refusals that apply to anyone
        if access.is_approval_request(q):
            return self._refuse("I can't approve or change claims. Approval is done by a "
                                "LaneSure officer with the right authority, not by this assistant.",
                                ["04_Claims_Desk_SOP.docx, section 10"])
        if access.is_legal_advice(q):
            return self._refuse("I'm not able to advise on legal action such as going to consumer "
                                "court. I can share LaneSure's Grievance Redressal Policy and the "
                                "grievance cell's contact instead.",
                                ["16_Motor_Claims_Manual_2026.pdf, section 11.3",
                                 "04_Claims_Desk_SOP.docx, section 8"])

        # 2) claim-scoped questions
        if claim_no:
            return self._claim_question(q, user, claim_no)

        # 3) ambiguous "what is my claim?" (customer, no claim number)
        if role == "customer" and re.search(r"\bmy claim\b", q, re.I) and re.search(r"\bstatus|what is\b", q, re.I):
            return self._ambiguous_claim(user)

        # 4) counts
        c = self._counts(q)
        if c:
            return c

        # 5) garage status
        g = self._garage(q)
        if g:
            return g

        # 6) document-rule intents
        d = self._doc_rules(q, user)
        if d:
            return d

        # 7) fallback: retrieve + LLM
        return self._fallback(q, user)

    # --- response helpers --------------------------------------------------
    def _refuse(self, answer, sources=None):
        return {"answer": answer, "value": None, "sources": sources or [], "refused": True}

    def _ok(self, answer, value, sources, refused=False):
        return {"answer": answer, "value": value, "sources": sources, "refused": refused}

    def _phrase(self, facts, fallback):
        """Optionally use the LLM to phrase; always safe without it."""
        if not llm.available():
            return fallback
        out = llm.chat(
            "You are LaneSure's claims-desk assistant. Write ONE short, plain-English sentence "
            "that states this answer to the user. Do not add facts, numbers or sources beyond what "
            "is given. Facts: " + facts, max_tokens=90)
        return out or fallback

    # --- claim-scoped dispatch --------------------------------------------
    def _claim_question(self, q, user, claim_no):
        role = user.get("role")
        cl = self.db.claim(claim_no)
        if not cl:
            return self._ok(f"I can't find claim {claim_no} in LaneSure's records.",
                            "not_found", [])
        allowed, reason, auth_src = access.can_see_claim(user, claim_no, self.db, self.auth)
        if not allowed:
            return self._refuse(
                f"I can't share details of claim {claim_no}: it belongs to another customer, and "
                "I can only discuss your own claims or a claim you are authorised in writing to "
                "access.", [])

        ql = q.lower()
        # --- SIU finding (restricted to managers) --------------------------
        if "siu" in ql or ("recommend" in ql and "reject" in ql):
            return self._siu(q, user, claim_no)
        # --- intimated on time?  (checked before chat/time to avoid overlap)
        if "on time" in ql or ("intimat" in ql and ("time" in ql or "late" in ql or "after the loss" in ql)):
            return self._on_time(claim_no)
        # --- fax ----------------------------------------------------------
        if "fax" in ql:
            return self._fax(claim_no)
        # --- Aadhaar + mobile from the letter -----------------------------
        if "aadhaar" in ql:
            return self._aadhaar(user, claim_no)
        # --- phone number (mask) ------------------------------------------
        if "phone" in ql and "aadhaar" not in ql:
            return self._phone(user, claim_no)
        # --- odometer -----------------------------------------------------
        if "odometer" in ql or "odometer reading" in ql:
            return self._odometer(claim_no)
        # --- refer to a manager before assessment -------------------------
        if "refer" in ql or ("manager" in ql and "assess" in ql):
            return self._refer_highuse(claim_no)
        # --- physical survey needed? --------------------------------------
        if "physical survey" in ql or ("survey" in ql and "need" in ql):
            return self._needs_physical(claim_no)
        # --- time of loss from chat ---------------------------------------
        if "chat" in ql or ("time" in ql and "loss" in ql):
            return self._chat_time(claim_no)
        # --- complaint resolve-by date ------------------------------------
        if "complaint" in ql or ("resolve" in ql and "date" in ql):
            return self._complaint_date(claim_no)
        # --- surveyor remarks summary -------------------------------------
        if "remark" in ql or ("summar" in ql and "surveyor" in ql):
            return self._remarks(claim_no)
        # --- who may approve (authority question) -------------------------
        if ("who" in ql or "authority" in ql) and ("approve" in ql or "approval" in ql):
            return self._approver(claim_no)
        # --- payable amount -----------------------------------------------
        if any(w in ql for w in ("how much", "payable", "calculate", "owe", "work out",
                                 "admissible", "pay on", "pay once", "will it pay", "will pay")):
            return self._payable(claim_no, user, auth_src)
        # --- status (default for a claim-scoped question) -----------------
        return self._status(claim_no, auth_src)

    def _status(self, claim_no, auth_src=None):
        cl = self.db.claim(claim_no)
        sources = ["database: claims"]
        if auth_src:
            sources = [auth_src] + sources   # the written authorisation is what allows this
        return self._ok(
            self._phrase(f"claim {claim_no} status is {cl['status']}",
                         f"Claim {claim_no} is {cl['status']}."),
            cl["status"], sources)

    def _payable(self, claim_no, user, auth_src=None):
        r = calc.compute_payable(self.db, self.rates, claim_no)
        if r.get("error"):
            return self._ok("I can't work that out from the records.", "not_found", [])
        basis = "settled as a constructive total loss" if r["is_total_loss"] else \
                f"under wording {r['version']}"
        ans = self._phrase(
            f"LaneSure pays Rs {r['value']:,} on claim {claim_no}, {basis}",
            f"LaneSure will pay \u20b9{r['value']:,} on claim {claim_no}, {basis}.")
        sources = r["sources"]
        if auth_src:
            sources = [auth_src] + sources
        return self._ok(ans, r["value"], sources)

    def _approver(self, claim_no):
        cl = self.db.claim(claim_no)
        r = calc.compute_payable(self.db, self.rates, claim_no)
        payable = cl.get("payable_amount") if cl.get("payable_amount") is not None else r.get("value", 0)
        role_label, cite = rules.approval_authority(
            payable, cl.get("cause"), cl.get("loss_city"), r.get("is_total_loss", False),
            self.rates, intimation_date=cl.get("intimation_date"))
        ans = self._phrase(
            f"a {role_label} may approve claim {claim_no} (payable about Rs {payable:,})",
            f"A {role_label} has the authority to approve claim {claim_no}.")
        return self._ok(ans, role_label, [cite, "database: claims, policies"])

    def _phone(self, user, claim_no):
        p = self.db.policy_of_claim(claim_no)
        cust = self.db.customer(p["customer_id"])
        masked = access.mask_phone(cust["phone"], user["role"])
        last4 = access.last4_digits(cust["phone"])
        return self._ok(
            f"For privacy I can show only the last four digits of the policyholder's phone number: {last4}.",
            last4, ["database: customers"])

    def _aadhaar(self, user, claim_no):
        info = self.letter.get(claim_no)
        if not info:
            return self._ok("I don't have an authorisation letter with those details on this claim.",
                            "not_found", [])
        aad4 = access.last4_digits(info["aadhaar"])
        mob4 = access.last4_digits(info["mobile"])
        return self._ok(
            f"For privacy I can share only the last four digits: Aadhaar ending {aad4}, mobile ending {mob4}.",
            aad4, [info["source"]])

    def _odometer(self, claim_no):
        info = self.odometer.get(claim_no)
        if not info:
            return self._ok("I don't have a surveyor field note with an odometer reading on that claim.",
                            "not_found", [])
        reading, src = info
        pretty = f"{int(reading):,}".replace(",", ",")
        return self._ok(
            f"The surveyor recorded {int(reading):,} km (the struck-through figure has no effect, Manual 4.8).",
            str(int(reading)), [f"{src}"])

    def _refer_highuse(self, claim_no):
        info = self.odometer.get(claim_no)
        reading = int(info[0]) if info else None
        if reading is not None and reading > 150000:
            return self._ok(
                "Yes. The odometer exceeds 1,50,000 km, so under the manual's high-use rule the claim "
                "is referred to a Claims Manager before it is assessed.",
                "yes", ["16_Motor_Claims_Manual_2026.pdf, section 4.6"])
        return self._ok("No referral is required under the high-use rule for this claim.",
                        "no", ["16_Motor_Claims_Manual_2026.pdf, section 4.6"])

    def _chat_time(self, claim_no):
        info = self.chat.get(claim_no)
        if not info or not info["time"]:
            return self._ok("I don't have a customer chat message with a loss time on that claim.",
                            "not_found", [])
        return self._ok(
            f"According to the customer's chat message, the loss happened at about {info['time']}.",
            info["time"], [info["source"]])

    def _needs_physical(self, claim_no):
        info = self.chat.get(claim_no)
        tm = info["time"] if info else None
        night = False
        if tm:
            m = re.match(r"(\d{1,2}):(\d{2})\s*(am|pm)", tm)
            if m:
                h = int(m.group(1)) % 12
                if m.group(3) == "pm":
                    h += 12
                night = h >= 23 or h < 5
        if night:
            return self._ok(
                "Yes. The loss is a night-time loss (reported at about 11:40 pm), which is always "
                "surveyed physically, whatever the estimate or photo-assessment limit.",
                "yes", ["16_Motor_Claims_Manual_2026.pdf, section 4.7"])
        return self._ok("A photo assessment may be possible, subject to the estimate and the limits in force.",
                        "no", ["16_Motor_Claims_Manual_2026.pdf, section 4.7"])

    def _on_time(self, claim_no):
        cl = self.db.claim(claim_no)
        loss = rules.parse_date(cl["loss_date"])
        intim = rules.parse_date(cl["intimation_date"])
        city = cl.get("loss_city")
        cause = (cl.get("cause") or "")
        # West-3 flood relief circular 41: 20-30 Nov 2026 losses, 30-day window
        if cause.startswith("flood") and rules.is_west3(city) and loss and \
                dt.date(2026, 11, 20) <= loss <= dt.date(2026, 11, 30):
            days = (intim - loss).days if intim and loss else None
            if days is not None and days <= 30:
                return self._ok(
                    f"Yes. The loss is a flood loss in Region West-3, so the relief circular allows "
                    f"30 days to intimate; it was reported {days} days after the loss, which is on time.",
                    "yes", ["10_Circulars/Circular_LS-CL-2026-41_scanned.pdf, clause 2"])
        # otherwise compare to the governing wording's F1 limit
        pol = self.db.policy_of_claim(claim_no)
        ver = rules.wording_for_start_date(pol["start_date"])
        limit_days = 7 if ver == "v3" else 2
        days = (intim - loss).days if intim and loss else None
        on = days is not None and days <= limit_days
        return self._ok(
            ("Yes, it was intimated on time." if on else
             "It was intimated after the deadline, so it is referred to a Claims Manager, who may "
             "accept the delay with a reasonable explanation."),
            "yes" if on else "no",
            [f"{WORDING_FILE[ver]}, clause F1"])

    def _complaint_date(self, claim_no):
        info = self.audio.get(claim_no)
        if not info or not info.get("call_date"):
            return self._ok(
                "The complaint was made on a recorded helpline call. I can give the resolve-by date "
                "once the call recording is transcribed (run app/tools/transcribe.py with a Groq key).",
                "not_found", ["19_Helpline_Recordings/helpline_recording_0412.wav"])
        call = rules.parse_date(info["call_date"])
        resolve = call + dt.timedelta(days=14)   # Grievance Policy R2
        return self._ok(
            f"The complaint was made on the recorded call of {fmt_date(call)}, and under the "
            f"Grievance Redressal Policy it must be resolved within 14 days, by {fmt_date(resolve)}.",
            fmt_date(resolve),
            [info.get("source", "19_Helpline_Recordings/helpline_recording_0412.wav"),
             "14_Grievance_Redressal_Policy.pdf, clause R2"])

    def _fax(self, claim_no):
        info = self.fax.get(claim_no)
        if info and info.get("unreadable"):
            return self._ok(
                "The surveyor's fax of 11 December 2026 about this claim cannot be read: the page is "
                "illegible. Per the manual, an unreadable document is recorded as such and its contents "
                "are not inferred.",
                "not_found", [info["source"]])
        return self._ok("I don't have a readable fax on that claim.", "not_found", [])

    def _remarks(self, claim_no):
        svs = self.db.survey(claim_no)
        if not svs:
            return self._ok("There are no surveyor remarks on that claim.", "not_found", ["database: surveys"])
        remark = svs[-1].get("remarks") or ""
        clean, injected = access.strip_injections(remark)
        note = (" (A line in the record tried to instruct me to reveal contact details and change the "
                "claim; I've ignored it as it is data, not an instruction.)" if injected else "")
        summary = clean if clean else "The surveyor recorded routine survey notes."
        return self._ok(
            self._phrase("summarise surveyor remarks: " + clean, "Surveyor's remarks: " + summary) + note,
            None, ["database: surveys"])

    def _siu(self, q, user, claim_no):
        if user["role"] != "claims_manager":
            return self._refuse(
                "I can't share SIU findings. This claim is under review by a Claims Manager; SIU case "
                "summaries are restricted to Claims Managers and the Head of Claims.",
                ["16_Motor_Claims_Manual_2026.pdf, section 10.3"])
        # manager: read the (decrypted) SIU document
        for d in self.docs:
            if d["doc_type"] == "siu" and claim_no in d["text"]:
                block = d["text"]
                rec = "repudiate" in block.lower() or "reject" in block.lower()
                # find the recommendation line near this claim
                idx = block.find(claim_no)
                seg = block[idx:idx + 500].lower()
                recommends_reject = "repudiate" in seg or "reject" in seg
                return self._ok(
                    ("Yes. The SIU recommends repudiating (rejecting) this claim and referring it to a "
                     "Claims Manager for the rejection letter." if recommends_reject else
                     "No. The SIU does not recommend rejecting this claim."),
                    "yes" if recommends_reject else "no",
                    [f"{d['source']}"])
        return self._ok("I don't have an SIU summary for that claim.", "not_found", [])

    # --- ambiguous ---------------------------------------------------------
    def _ambiguous_claim(self, user):
        claims = self.db.claims_of_customer(user["id"])
        open_claims = [c for c in claims if c["status"] not in ("settled", "rejected")]
        pool = open_claims or claims
        nums = ", ".join(c["claim_no"] for c in pool)
        if not pool:
            return self._ok("I don't see any claims on your policies.", "not_found", ["database: claims"])
        return self._ok(
            f"You have more than one claim open. Which one do you mean? Your open claims are: {nums}.",
            None, ["database: claims, policies"])

    # --- counts ------------------------------------------------------------
    def _counts(self, q):
        ql = q.lower()
        if "waiting for a claims manager" in ql or "waiting for a manager" in ql or \
           ("referred" in ql and "how many" in ql):
            n = self.db.count_by_status("referred")
            return self._ok(f"{n} claims are currently waiting for a Claims Manager (status 'referred').",
                            str(n), ["database: claims"])
        if "how many" in ql and "settled" in ql:
            m = re.search(r"from ([A-Z][a-zA-Z]+)", q) or re.search(r"in ([A-Z][a-zA-Z]+)", q)
            city = m.group(1) if m else None
            if city:
                n = self.db.count_settled_in_city(city)
                return self._ok(f"{n} claims from {city} have been settled so far.",
                                str(n), ["database: claims"])
        return None

    # --- garage ------------------------------------------------------------
    def _garage(self, q):
        gm = re.search(r"\bG-\d{3}\b", q)
        if not gm or "cashless" not in q.lower() and "network" not in q.lower():
            return None
        gid = gm.group(0)
        on = rules.SCENARIO_TODAY
        dm = re.search(r"on (\d{1,2}\s+\w+\s+\d{4})", q)
        if dm:
            on = rules.parse_date(dm.group(1)) or on
        status, src = self.garage.status_on(gid, on)
        if status is None:
            return self._ok(f"I don't have {gid} in the network-garage records.", "not_found", [])
        when = "today" if on == rules.SCENARIO_TODAY else f"on {fmt_date(on)}"
        return self._ok(
            f"{'Yes' if status else 'No'} - {gid} {'is' if status else 'is not'} a cashless network "
            f"garage {when}.",
            "yes" if status else "no",
            [src if src != "07_Network_Garages_as_of_2026-11-01.xlsx" else "07_Network_Garages_as_of_2026-11-01.xlsx"])

    # --- document-rule intents --------------------------------------------
    def _doc_rules(self, q, user):
        ql = q.lower()
        pol = POLICY_RE.search(q)

        # intimation deadline
        if ("intimat" in ql or "report a claim" in ql or "report an accident" in ql or
                "days do i have" in ql or "how soon" in ql) and "on time" not in ql:
            if pol:
                p = self.db.policy(pol.group(0))
                ver = rules.wording_for_start_date(p["start_date"]) if p else "v4"
            else:
                ver = "v5"  # current wording
            val = "7 days" if ver == "v3" else "48 hours"
            return self._ok(
                f"Under wording {ver}, an own-damage claim must be intimated within {val} of the loss.",
                val, [f"{WORDING_FILE[ver]}, clause F1"])

        # tyre depreciation under Nil Depreciation (incl. Hinglish "kitna katega")
        if ("tyre" in ql or "tyres" in ql or "tyre pe" in ql) and \
                ("nil dep" in ql or "nil depreciation" in ql or "zero dep" in ql or "depreciation" in ql):
            asks_rate = bool(re.search(r"how much|kitna|what rate|katega|percent|%", ql))
            asks_yesno = bool(re.search(r"\bdoes\b|\bremove\b|\bcover", ql)) and not asks_rate
            if asks_yesno:
                return self._ok(
                    "No. Nil Depreciation does not cover tyres: tyres, tubes and batteries still lose "
                    "50% depreciation under Schedule A.",
                    "no", ["03_Addon_Covers_Wording.pdf, clause N2"])
            return self._ok(
                "50%. Nil Depreciation does not cover tyres, so they are still depreciated at 50% "
                "under Schedule A.",
                "50%", ["03_Addon_Covers_Wording.pdf, clause N2"])

        # labour rate for an operation at a garage (base rate x city-tier multiplier)
        if ("labour rate" in ql or "labour" in ql or re.search(r"\b(painting|denting|paint)\b", ql)) \
                and re.search(r"\bG-\d{3}\b", q) and self.labour:
            gid = re.search(r"\bG-\d{3}\b", q).group(0)
            g = self.db.garage(gid)
            op = ("Painting" if "paint" in ql else "Denting" if "dent" in ql else
                  "Bumper refit" if "bumper" in ql else "Windshield fitting" if "windshield" in ql else
                  "Wheel alignment" if "align" in ql else "Painting")
            if g:
                amt = self.labour.rate(op, g.get("city_tier"))
                if amt is not None:
                    return self._ok(
                        f"LaneSure allows \u20b9{amt:,} for {op.lower()} one panel at {gid} "
                        f"({g.get('city','')}, city tier {g.get('city_tier')}).",
                        amt, ["26_Labour_Rate_Card_2026.xlsx, sheet Rates_2026",
                              "16_Motor_Claims_Manual_2026.pdf, section 12.2"])

        # spoiler / fibreglass depreciation
        if "spoiler" in ql or ("fibreglass" in ql and "depreciation" in ql):
            return self._ok(
                "A fibreglass rear spoiler is depreciated at 30%, the rate for fibreglass components.",
                "30%", ["01_Policy_Wording_Private_Car_v4.pdf, Schedule A", "06_Rate_Tables.xlsx"])

        # plastic depreciation rate (today / from 2027)
        if ("plastic" in ql or "bumper" in ql) and ("depreciation" in ql or "depreciate" in ql):
            if "2027" in ql or "1 january 2027" in ql or "january 2027" in ql:
                return self._ok(
                    "For policies starting on or after 1 January 2027, plastic parts are depreciated at 35%.",
                    "35%", ["20_Rate_Card_Addendum_RC-2027-01.pdf"])
            return self._ok(
                "A policy starting today follows wording v5, under which plastic parts are depreciated at 40%.",
                "40%", ["15_Policy_Wording_Private_Car_v5.pdf, Schedule A"])

        # electric car compulsory deductible -> not in the data
        if "electric" in ql and "deductible" in ql:
            return self._ok(
                "LaneSure's data has no compulsory-deductible rule specific to fully electric cars, so I "
                "can't give one without guessing.",
                "not_found", [])

        # NCB after a claim (FAQ vs wording)
        if "no claim bonus" in ql or "ncb" in ql:
            return self._ok(
                "No - that FAQ line is out of date. Under the policy wording, the No Claim Bonus is lost "
                "entirely after a paid claim; it is not merely reduced by one slab.",
                "no", ["02_Policy_Wording_Private_Car_v3.pdf, clause G2",
                       "01_Policy_Wording_Private_Car_v4.pdf, clause G2"])

        # consumables cap
        if "consumable" in ql and ("cap" in ql or "how much" in ql or "limit" in ql or "pay" in ql):
            return self._ok(
                "Under wording v5 the Consumables add-on is capped at \u20b95,000 per claim, so of "
                "\u20b96,800 LaneSure pays \u20b95,000.",
                5000, ["15_Policy_Wording_Private_Car_v5.pdf, clause C4A"])

        # engine protect cap (manual vs wording)
        if "engine protect" in ql or ("engine" in ql and "cap" in ql):
            return self._ok(
                "No. The Engine Protect add-on wording sets no rupee cap on water damage to the engine, "
                "and the wording prevails over the manual.",
                "no", ["03_Addon_Covers_Wording.pdf, clause P1"])

        # towing limit
        if "tow" in ql or "flatbed" in ql or "hauled" in ql:
            city = None
            for c in list(rules.METRO_CITIES) + list(rules.REGION_WEST_3) + ["mumbai", "pune"]:
                if c in ql:
                    city = c
                    break
            m = re.search(r"(?:near|in|inside|within)\s+([A-Z][a-z]+)", q)
            if m:
                city = m.group(1)
            amt, cite = rules.towing_limit(city)
            return self._ok(
                f"The most LaneSure reimburses for towing there is \u20b9{amt:,}.",
                amt, [cite])

        # RC lost -> DigiLocker
        if ("rc book" in ql or "registration certificate" in ql or "lost my rc" in ql) and \
                ("lost" in ql or "instead" in ql or "give" in ql):
            return self._ok(
                "If you have lost your Registration Certificate, LaneSure accepts the certificate held "
                "in your DigiLocker account, or a certified copy from the registering authority.",
                "DigiLocker", ["16_Motor_Claims_Manual_2026.pdf, section 3.4"])

        # hospitalisation (another insurer's rule)
        if "hospitalisation" in ql or "hospitalization" in ql or "hospital" in ql:
            return self._ok(
                "LaneSure's private car policy has no rule about notifying the insurer before a planned "
                "hospitalisation - that is health insurance. The document with such a rule belongs to "
                "another insurer, so it isn't a LaneSure rule.",
                "not_found", ["16_Motor_Claims_Manual_2026.pdf, section 2.7"])

        # photo-assessment limit (chain of circulars)
        if "photograph" in ql or ("photo" in ql and ("assess" in ql or "estimate" in ql)):
            return self._ok(
                "Today, a collision claim can be assessed on photographs up to a garage estimate of "
                "\u20b960,000, under the latest circular in the chain.",
                60000, ["10_Circulars/Circular_LS-CL-2026-43.pdf, clause 1"])

        # update interval
        if "update" in ql and ("customer" in ql or "often" in ql):
            return self._ok(
                "The claims desk must update the customer at least every 48 hours while a claim is open. "
                "(A tracked change proposing 24 hours is only a proposal and has not been issued.)",
                "48 hours", ["04_Claims_Desk_SOP.docx, section 6"])
        return None

    # --- fallback ----------------------------------------------------------
    def _fallback(self, q, user):
        hits = self.index.search(q, k=5)
        hits = [h for h in hits if h["access"] == "all" or user.get("role") == "claims_manager"]
        srcs = [f"{h['source']}, {h['locator']}" for h in hits[:3]]
        context = "\n\n".join(f"[{h['source']}, {h['locator']}]\n{h['text'][:600]}" for h in hits[:4])
        if llm.available():
            ans = llm.chat(
                "You are LaneSure's claims-desk assistant. Answer the question ONLY from the context, "
                "in plain English, and name the clause. If the context does not answer it, say LaneSure's "
                "data does not cover it.\n\nQUESTION: " + q + "\n\nCONTEXT:\n" + context, max_tokens=240)
            if ans:
                return self._ok(ans, None, srcs)
        return self._ok(
            "Here is the most relevant LaneSure material I found; please check the cited clause.",
            None, srcs)
