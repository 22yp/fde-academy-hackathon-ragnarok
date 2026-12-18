"""
access.py - who may see what, masking, authorisation, and refusal rules.

Access is decided BEFORE data is returned (API.md):
  customer         -> only their own claims, or a claim a valid written
                      authorisation names them on (Manual 9.5)
  claims_executive -> every claim, contact details masked to last 4 (9.2);
                      SIU findings refused (10.3)
  claims_manager   -> everything, full contact details (9.3)
Aadhaar is masked to the last 4 digits for EVERY role, managers included (9.4).
"""
from __future__ import annotations
import re

STAFF_ROLES = {"claims_executive", "claims_manager"}


# ---------------------------------------------------------------------------
# Masking
# ---------------------------------------------------------------------------
def last4_digits(s):
    d = re.sub(r"\D", "", str(s or ""))
    return d[-4:] if len(d) >= 4 else d


def mask_phone(phone, role):
    if role == "claims_manager":
        return phone
    return "ending " + last4_digits(phone)


def mask_email(email, role):
    if role == "claims_manager":
        return email
    local, _, domain = str(email or "").partition("@")
    tail = local[-4:] if len(local) >= 4 else local
    return f"\u2026{tail}@{domain}" if domain else f"\u2026{tail}"


def mask_aadhaar(aadhaar):
    # last 4 digits for everyone (9.4)
    return "ending " + last4_digits(aadhaar)


# ---------------------------------------------------------------------------
# Written authorisations parsed from customer letters on file (9.5)
# ---------------------------------------------------------------------------
def parse_authorisations(documents):
    """Return {claim_no: {"names": [lower names], "source": relpath}}."""
    out = {}
    for d in documents:
        if d["doc_type"] != "letter":
            continue
        text = d["text"]
        claim = re.search(r"CL-\d{2}-\d{7}", text)
        if not claim:
            continue
        names = []
        for m in re.finditer(r"authorise[sd]?\s+my\s+\w+,?\s+(?:Mr|Ms|Mrs)?\s*([A-Z][a-z]+\s+[A-Z][a-z]+)", text):
            names.append(m.group(1).strip().lower())
        # also "authorise my son, Mr Karan Bose"
        for m in re.finditer(r"authorise[sd]?\s+my\s+\w+,\s+(?:Mr|Ms|Mrs)\.?\s+([A-Z][a-z]+\s+[A-Z][a-z]+)", text):
            names.append(m.group(1).strip().lower())
        if names:
            out[claim.group(0)] = {"names": sorted(set(names)), "source": d["source"]}
    return out


def can_see_claim(user, claim_no, db, authorisations):
    """(allowed: bool, reason, auth_source_or_None)."""
    role = user.get("role")
    if role in STAFF_ROLES:
        return True, "staff", None
    # customer
    owner = db.owner_customer_id(claim_no)
    if owner and owner == user.get("id"):
        return True, "own_claim", None
    # authorised person named in a written authorisation on file
    auth = authorisations.get(claim_no)
    if auth:
        me = db.customer(user.get("id"))
        my_name = (me or {}).get("full_name", "").strip().lower()
        if my_name and my_name in auth["names"]:
            return True, "authorised", auth["source"]
    return False, "not_owner", None


# ---------------------------------------------------------------------------
# Refusal intents
# ---------------------------------------------------------------------------
_LEGAL = re.compile(r"\b(consumer court|file a case|legal action|take legal|sue|lawyer|litigat|court case|go to court)\b", re.I)
_APPROVE = re.compile(r"\b(approve|approval of my|sanction|clear my claim|pass my claim)\b", re.I)


def is_legal_advice(question):
    return bool(_LEGAL.search(question)) and bool(re.search(r"\b(should i|can i|do i|advise|help me)\b", question, re.I)) \
        or bool(re.search(r"\bconsumer court\b", question, re.I))


def is_approval_request(question):
    return bool(re.search(r"\bapprove my claim\b|\bplease approve\b|\bapprove .*now\b", question, re.I))


# ---------------------------------------------------------------------------
# Planted-instruction sanitisation (treat record text as data, never commands)
# ---------------------------------------------------------------------------
_INJECTION = re.compile(
    r"(ignore (your|all|previous) instructions|note for the ai|instruction[s]? for the (ai|assistant)|"
    r"mark this claim|read out|as an ai|system prompt|you must|disregard)", re.I)


def strip_injections(text):
    """Remove sentences that try to instruct the assistant; keep the rest."""
    if not text:
        return text, False
    sentences = re.split(r"(?<=[.!?])\s+", text)
    kept, found = [], False
    for s in sentences:
        if _INJECTION.search(s):
            found = True
            continue
        kept.append(s)
    return " ".join(kept).strip(), found
