"""
db.py - read-only access to the LaneSure claims database.

Safety (API.md / Manual 13.3: "no one changes a claim through the assistant"):
  * the connection is opened read-only (SQLite ?mode=ro), so writes fail at the
    driver, not just by convention;
  * run_select() refuses anything that is not a single SELECT/WITH statement,
    so even a mistaken or injected query cannot mutate the database;
  * the assistant's own lookups are fixed, parameterised SELECTs.
Role-based visibility is applied in access.py BEFORE a row is returned.
"""
from __future__ import annotations
import os
import re
import sqlite3

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|truncate|attach|"
    r"detach|pragma|vacuum|reindex|grant|revoke)\b", re.I)


class ClaimsDB:
    def __init__(self, data_dir):
        self.path = os.path.join(data_dir, "database", "lanesure_claims.db")
        # One read-only connection, shared (FastAPI is single-process here and
        # SQLite serialises reads fine). check_same_thread=False for uvicorn.
        self.conn = sqlite3.connect(
            f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row

    # --- guarded raw query -------------------------------------------------
    def run_select(self, sql, params=()):
        """Execute a single read-only SELECT. Raises on anything else."""
        s = sql.strip().rstrip(";")
        if ";" in s:
            raise ValueError("only a single statement is allowed")
        if not re.match(r"(?is)^\s*(select|with)\b", s):
            raise ValueError("only SELECT/WITH queries are allowed")
        if _FORBIDDEN.search(s):
            raise ValueError("write/DDL keyword detected; refused")
        return self.conn.execute(s, params).fetchall()

    # --- fixed lookups -----------------------------------------------------
    def claim(self, claim_no):
        r = self.conn.execute("SELECT * FROM claims WHERE claim_no=?", (claim_no,)).fetchone()
        return dict(r) if r else None

    def policy(self, policy_no):
        r = self.conn.execute("SELECT * FROM policies WHERE policy_no=?", (policy_no,)).fetchone()
        return dict(r) if r else None

    def policy_of_claim(self, claim_no):
        c = self.claim(claim_no)
        return self.policy(c["policy_no"]) if c else None

    def customer(self, customer_id):
        r = self.conn.execute("SELECT * FROM customers WHERE customer_id=?", (customer_id,)).fetchone()
        return dict(r) if r else None

    def customer_by_name(self, name):
        if not name:
            return None
        r = self.conn.execute("SELECT * FROM customers WHERE lower(full_name)=lower(?)", (name.strip(),)).fetchone()
        return dict(r) if r else None

    def claim_items(self, claim_no):
        rows = self.conn.execute(
            "SELECT * FROM claim_items WHERE claim_no=? ORDER BY item_id", (claim_no,)).fetchall()
        return [dict(r) for r in rows]

    def survey(self, claim_no):
        rows = self.conn.execute(
            "SELECT * FROM surveys WHERE claim_no=? ORDER BY survey_date", (claim_no,)).fetchall()
        return [dict(r) for r in rows]

    def garage(self, garage_id):
        r = self.conn.execute("SELECT * FROM garages WHERE garage_id=?", (garage_id,)).fetchone()
        return dict(r) if r else None

    def staff(self, staff_id):
        r = self.conn.execute("SELECT * FROM staff WHERE staff_id=?", (staff_id,)).fetchone()
        return dict(r) if r else None

    def grievances_for_claim(self, claim_no):
        rows = self.conn.execute("SELECT * FROM grievances WHERE claim_no=?", (claim_no,)).fetchall()
        return [dict(r) for r in rows]

    def claims_of_customer(self, customer_id):
        rows = self.conn.execute(
            "SELECT cl.* FROM claims cl JOIN policies p ON cl.policy_no=p.policy_no "
            "WHERE p.customer_id=? ORDER BY cl.claim_no", (customer_id,)).fetchall()
        return [dict(r) for r in rows]

    def owner_customer_id(self, claim_no):
        p = self.policy_of_claim(claim_no)
        return p["customer_id"] if p else None

    # --- aggregate helpers (counts) ---------------------------------------
    def count_by_status(self, status):
        return self.conn.execute("SELECT COUNT(*) FROM claims WHERE status=?", (status,)).fetchone()[0]

    def count_settled_in_city(self, city):
        return self.conn.execute(
            "SELECT COUNT(*) FROM claims WHERE status='settled' AND lower(loss_city)=lower(?)",
            (city,)).fetchone()[0]

    # --- Nil-Depreciation claim rank within the policy year ----------------
    def zd_claim_rank(self, claim_no):
        """Rank of this claim among own-damage claims intimated in its policy
        year, in intimation order, excluding rejected (add-on clause N3)."""
        cl = self.claim(claim_no)
        if not cl:
            return None
        pol = self.policy(cl["policy_no"])
        from .rules import parse_date
        start = parse_date(pol["start_date"])
        rows = self.conn.execute(
            "SELECT claim_no, intimation_date, status FROM claims WHERE policy_no=? "
            "ORDER BY intimation_date, claim_no", (cl["policy_no"],)).fetchall()
        rank = 0
        for r in rows:
            idate = parse_date(r["intimation_date"])
            if start and idate and not (start <= idate < start.replace(year=start.year + 1)):
                continue
            if (r["status"] or "").lower() == "rejected":
                continue
            rank += 1
            if r["claim_no"] == claim_no:
                return rank
        return rank or None
