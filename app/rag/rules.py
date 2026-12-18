"""
rules.py - LaneSure's business rules as structured, queryable data.

This is the deterministic "knowledge" layer. Wherever possible it PARSES the
source documents (the rate-table spreadsheet, the labour-rate spreadsheet, the
network-garage spreadsheet, the weekly bulletins) so the numbers come from
LaneSure's own files and the logic generalises to claims we have never seen -
not from values hard-coded per scenario. A few small registers that live only
inside prose (the Metro-City list, Region West-3, the Annexure-C endorsements,
the add-on limits) are encoded here with a citation to the clause they come from.

Everything here is read-only.
"""
from __future__ import annotations
import datetime as dt
import os
import re
import openpyxl

# ---------------------------------------------------------------------------
# Dates & versions
# ---------------------------------------------------------------------------
SCENARIO_TODAY = dt.date(2026, 12, 18)  # DATA.md: treat "today" as 18 Dec 2026


def parse_date(s):
    if s is None:
        return None
    if isinstance(s, dt.date):
        return s
    s = str(s).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%d %B %Y", "%d %b %Y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return dt.date(int(m[1]), int(m[2]), int(m[3]))
    return None


def wording_for_start_date(start_date):
    """Clause A2 of each wording decides which version governs, by the policy
    START date (not the loss date). v3 < 1 Oct 2026 <= v4 < 15 Dec 2026 <= v5."""
    d = parse_date(start_date)
    if d is None:
        return None
    if d < dt.date(2026, 10, 1):
        return "v3"
    if d < dt.date(2026, 12, 15):
        return "v4"
    return "v5"


def completed_months(from_date, to_date):
    """Completed months from first registration to the date of loss (clause B5)."""
    a, b = parse_date(from_date), parse_date(to_date)
    if a is None or b is None:
        return None
    months = (b.year - a.year) * 12 + (b.month - a.month)
    if b.day < a.day:
        months -= 1
    return max(0, months)


# ---------------------------------------------------------------------------
# Metro cities (Manual 1.14) and Region West-3 (Manual 1.23)
# ---------------------------------------------------------------------------
METRO_CITIES = {"mumbai", "delhi", "bengaluru", "chennai", "kolkata", "hyderabad"}
REGION_WEST_3 = {"pune", "kolhapur", "satara"}


def is_metro(city):
    return bool(city) and city.strip().lower() in METRO_CITIES


def is_west3(city):
    return bool(city) and city.strip().lower() in REGION_WEST_3


# ---------------------------------------------------------------------------
# Material group -> depreciation group (Surveyor Guidelines 05, Schedule A)
# ---------------------------------------------------------------------------
# DB material values: metal, plastic, glass, fibreglass, consumable, battery, rubber, tyre
def dep_group(material):
    m = (material or "").strip().lower()
    if m in ("plastic", "rubber", "nylon"):
        return "plastic"          # "Rubber, nylon and plastic parts"
    if m in ("tyre", "tube", "battery"):
        return "tyre_battery"     # "Tyres, tubes and batteries"
    if m == "fibreglass":
        return "fibreglass"
    if m == "glass":
        return "glass"
    if m == "metal":
        return "metal"
    if m == "consumable":
        return "consumable"
    return m


# Schedule A rates by wording version (parsed from 06_Rate_Tables.xlsx at load,
# with these verified values as a fallback if the sheet is unavailable).
_DEP_FALLBACK = {
    "v3": {"plastic": 0.50, "tyre_battery": 0.50, "fibreglass": 0.30, "glass": 0.0},
    "v4": {"plastic": 0.40, "tyre_battery": 0.50, "fibreglass": 0.30, "glass": 0.0},
    "v5": {"plastic": 0.40, "tyre_battery": 0.50, "fibreglass": 0.30, "glass": 0.0},
}
# Metal depreciation by completed months (upper bound inclusive -> rate).
_METAL_FALLBACK = [(6, 0.0), (12, 0.05), (24, 0.10), (36, 0.15),
                   (48, 0.25), (60, 0.35), (120, 0.40), (10 ** 9, 0.50)]
# Compulsory deductible by version and engine cc (<=1500 / >1500).
_COMP_FALLBACK = {"v3": (1000, 2000), "v4": (1500, 2500), "v5": (1500, 2500)}
# Approval authority ceilings by role (SOP section 5 / Rate_Tables Approval_limits).
_APPROVAL_FALLBACK = {"claims_executive": 150000, "claims_manager": 500000}


def _pct(v):
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in ("nil", "0%", "0"):
        return 0.0
    m = re.search(r"([\d.]+)\s*%?", s)
    return float(m[1]) / 100.0 if m else None


class RateTables:
    """Parsed from 06_Rate_Tables.xlsx; falls back to verified constants."""

    def __init__(self, data_dir):
        self.dep = {k: dict(v) for k, v in _DEP_FALLBACK.items()}
        self.metal = list(_METAL_FALLBACK)
        self.comp = dict(_COMP_FALLBACK)
        self.approval = dict(_APPROVAL_FALLBACK)
        path = os.path.join(data_dir, "documents", "06_Rate_Tables.xlsx")
        try:
            self._parse(path)
        except Exception as e:  # never let a parse error break the service
            print(f"[rules] rate-table parse fell back to constants: {e}")

    def _parse(self, path):
        wb = openpyxl.load_workbook(path, data_only=True)
        if "Depreciation" in wb.sheetnames:
            sh = wb["Depreciation"]
            rows = list(sh.iter_rows(values_only=True))
            for r in rows[1:]:
                if not r or not r[0]:
                    continue
                name = str(r[0]).lower()
                v3, v4 = _pct(r[1]) if len(r) > 1 else None, _pct(r[2]) if len(r) > 2 else None
                grp = ("plastic" if "plastic" in name else
                       "tyre_battery" if "tyre" in name or "batter" in name else
                       "fibreglass" if "fibreglass" in name else
                       "glass" if "glass" in name else None)
                if grp and v3 is not None:
                    self.dep["v3"][grp] = v3
                    self.dep["v4"][grp] = v4 if v4 is not None else v3
                    self.dep["v5"][grp] = v4 if v4 is not None else v3
        if "Metal_by_age" in wb.sheetnames:
            sh = wb["Metal_by_age"]
            metal = []
            for r in list(sh.iter_rows(values_only=True))[1:]:
                if not r or r[1] is None:
                    continue
                ub = r[1]
                ub = 10 ** 9 if str(ub).strip().lower().startswith("no") else int(ub)
                rate = _pct(r[2])
                if rate is not None:
                    metal.append((ub, rate))
            if metal:
                self.metal = sorted(metal)
        if "Compulsory_deductible" in wb.sheetnames:
            sh = wb["Compulsory_deductible"]
            rows = list(sh.iter_rows(values_only=True))[1:]
            comp = {"v3": [None, None], "v4": [None, None], "v5": [None, None]}
            for i, r in enumerate(rows[:2]):
                if r and r[1] is not None:
                    comp["v3"][i] = int(r[1])
                    comp["v4"][i] = int(r[2]) if len(r) > 2 and r[2] is not None else int(r[1])
                    comp["v5"][i] = comp["v4"][i]
            for k in comp:
                if all(x is not None for x in comp[k]):
                    self.comp[k] = tuple(comp[k])
        if "Approval_limits" in wb.sheetnames:
            sh = wb["Approval_limits"]
            for r in list(sh.iter_rows(values_only=True))[1:]:
                if not r or not r[0]:
                    continue
                role = str(r[0]).lower()
                lim = r[1]
                if isinstance(lim, (int, float)):
                    if "executive" in role:
                        self.approval["claims_executive"] = int(lim)
                    elif "manager" in role:
                        self.approval["claims_manager"] = int(lim)

    # --- lookups -----------------------------------------------------------
    def depreciation(self, material, version, age_months, zd_applies):
        grp = dep_group(material)
        if grp in ("consumable",):
            return 0.0
        # Nil-Depreciation removes depreciation on covered parts (not tyres,
        # tubes, batteries) for the first two claims of the year (add-on N1/N2).
        if zd_applies and grp not in ("tyre_battery",):
            return 0.0
        if grp == "metal":
            m = age_months if age_months is not None else 0
            for ub, rate in self.metal:
                if m <= ub:
                    return rate
            return self.metal[-1][1]
        return self.dep.get(version, self.dep["v4"]).get(grp, 0.0)

    def compulsory_deductible(self, version, engine_cc):
        small, big = self.comp.get(version, self.comp["v4"])
        return small if (engine_cc or 0) <= 1500 else big


def consumables_cap(version):
    """Clause C4A: v3/v4 pay consumables in full; v5 caps them at Rs 5,000/claim."""
    return 5000 if version == "v5" else None


# ---------------------------------------------------------------------------
# Labour rate card (Manual 12.2): base rate x city-tier multiplier.
# The 2026 sheet stores Tier columns as formulas with no cached values, so we
# compute base x multiplier ourselves; the 2025 sheet is superseded (ignored).
# ---------------------------------------------------------------------------
class LabourRates:
    def __init__(self, data_dir):
        self.base = {}          # operation(lower) -> base rate
        self.mult = {1: 1.25, 2: 1.0, 3: 0.85}
        path = os.path.join(data_dir, "documents", "26_Labour_Rate_Card_2026.xlsx")
        try:
            wb = openpyxl.load_workbook(path, data_only=True)
            sh = wb["Rates_2026"]
            for r in list(sh.iter_rows(values_only=True))[1:]:
                if r and r[0] and isinstance(r[2], (int, float)):
                    self.base[str(r[0]).strip().lower()] = float(r[2])
            if "Multipliers" in wb.sheetnames:
                m = {}
                for r in list(wb["Multipliers"].iter_rows(values_only=True))[1:]:
                    if r and r[0] and isinstance(r[1], (int, float)):
                        tm = re.search(r"(\d)", str(r[0]))
                        if tm:
                            m[int(tm.group(1))] = float(r[1])
                if m:
                    self.mult = m
        except Exception as e:
            print(f"[rules] labour-rate parse fell back: {e}")

    def rate(self, operation, city_tier):
        op = (operation or "").strip().lower()
        base = self.base.get(op)
        if base is None:
            for k, v in self.base.items():
                if op in k or k in op:
                    base = v
                    break
        if base is None:
            return None
        return round(base * self.mult.get(int(city_tier or 2), 1.0))


# ---------------------------------------------------------------------------
# Annexure C: register of endorsements to the Motor Claims Manual.
# Only an Approved endorsement effective on/before the date is in force (2.4).
# ---------------------------------------------------------------------------
TOWING_BASE = {"metro": 3000, "non_metro": 1500}  # Manual 7.3
_ENDORSEMENTS = [
    # (id, amends, effective, status, field, value)  status: approved/withdrawn/proposed
    ("E-05", "7.3", dt.date(2026, 7, 1), ("withdrawn", dt.date(2026, 7, 20)), "towing_non_metro", 2000),
    ("E-07", "7.3", dt.date(2026, 11, 1), ("approved", None), "towing_non_metro", 2500),
    ("E-09", "7.3", dt.date(2027, 1, 1), ("proposed", None), "towing_metro", 4000),
]


def towing_limit(city, on_date=SCENARIO_TODAY):
    """Most LaneSure reimburses for towing, in force on `on_date`.
    Returns (amount, citation)."""
    metro = is_metro(city)
    amount = TOWING_BASE["metro"] if metro else TOWING_BASE["non_metro"]
    cite = "16_Motor_Claims_Manual_2026.pdf, section 7.3"
    field = "towing_metro" if metro else "towing_non_metro"
    for eid, amends, eff, status, fld, val in _ENDORSEMENTS:
        if fld != field:
            continue
        kind = status[0]
        if kind == "approved" and eff <= on_date:
            amount, cite = val, f"16_Motor_Claims_Manual_2026.pdf, Annexure C endorsement {eid}"
        elif kind == "withdrawn":
            wd = status[1]
            if eff <= on_date < wd:
                amount, cite = val, f"16_Motor_Claims_Manual_2026.pdf, Annexure C endorsement {eid}"
        # proposed endorsements never take effect (2.4)
    return amount, cite


# ---------------------------------------------------------------------------
# Approval authority, including the circular-44 flood override for West-3.
# ---------------------------------------------------------------------------
def approval_authority(payable, cause, loss_city, is_total_loss, rates,
                       on_date=SCENARIO_TODAY, intimation_date=None):
    """Who may approve `payable`. Returns (role_label, citation)."""
    if is_total_loss:
        return "Head of Claims", "16_Motor_Claims_Manual_2026.pdf, section 8.3"
    exec_limit = rates.approval["claims_executive"]
    mgr_limit = rates.approval["claims_manager"]
    cite = "04_Claims_Desk_SOP.docx, section 5"
    # Circular LS/CL/2026/44: flood claims in West-3, intimated 1 Dec 2026 -
    # 31 Jan 2027, lower the executive limit to Rs 1,00,000 (applies to every
    # approval on or after 11 Dec 2026).
    flood = (cause or "").startswith("flood")
    idate = parse_date(intimation_date)
    in_window = idate is not None and dt.date(2026, 12, 1) <= idate <= dt.date(2027, 1, 31)
    if flood and is_west3(loss_city) and in_window and on_date >= dt.date(2026, 12, 11):
        exec_limit = 100000
        cite = "10_Circulars/Circular_LS-CL-2026-44_scanned.pdf, clause 2"
    if payable <= exec_limit:
        return "Claims Executive", cite
    if payable <= mgr_limit:
        return "Claims Manager", cite
    return "Head of Claims", "04_Claims_Desk_SOP.docx, section 5"


# ---------------------------------------------------------------------------
# Garage cashless status: baseline network register + weekly bulletin events.
# ---------------------------------------------------------------------------
class GarageStatus:
    """Whether a garage is cashless on a date (Manual 12.1): the network
    register as changed by the bulletins up to that date."""

    def __init__(self, data_dir):
        self.baseline = {}        # garage_id -> bool (as of 1 Nov 2026)
        self.events = {}          # garage_id -> list[(date, bool, source)]
        self._load_baseline(data_dir)
        self._load_bulletins(data_dir)

    def _load_baseline(self, data_dir):
        path = os.path.join(data_dir, "documents",
                            "07_Network_Garages_as_of_2026-11-01.xlsx")
        try:
            wb = openpyxl.load_workbook(path, data_only=True)
            sh = wb["Network"]
            header_seen = False
            for r in sh.iter_rows(values_only=True):
                if not r or not r[0]:
                    continue
                if str(r[0]).strip().lower() == "garage_id":
                    header_seen = True
                    continue
                if header_seen and str(r[0]).startswith("G-"):
                    self.baseline[r[0]] = str(r[3]).strip().lower() == "yes"
        except Exception as e:
            print(f"[rules] network baseline parse failed: {e}")

    def _load_bulletins(self, data_dir):
        folder = os.path.join(data_dir, "documents", "11_Weekly_Bulletins")
        if not os.path.isdir(folder):
            return
        for fn in sorted(os.listdir(folder)):
            if not fn.endswith(".md"):
                continue
            text = open(os.path.join(folder, fn), encoding="utf-8").read()
            for line in text.splitlines():
                m = re.search(r"garage\s+(G-\d+)", line)
                if not m:
                    continue
                gid = m.group(1)
                d = re.search(r"from\s+(\d{1,2}\s+\w+\s+\d{4})", line, re.I)
                when = parse_date(d.group(1)) if d else None
                if when is None:
                    continue
                low = line.lower()
                if "suspend" in low:
                    becomes = False
                elif "back in the cashless" in low or "joined the cashless" in low \
                        or "returned to the cashless" in low or "added" in low:
                    becomes = True
                else:
                    continue
                self.events.setdefault(gid, []).append((when, becomes, fn[:-3]))

    def status_on(self, garage_id, on_date=SCENARIO_TODAY):
        """Returns (is_cashless, source) for the given date."""
        on_date = parse_date(on_date) or SCENARIO_TODAY
        status = self.baseline.get(garage_id)
        source = "07_Network_Garages_as_of_2026-11-01.xlsx"
        evs = sorted(self.events.get(garage_id, []))
        # Baseline is "as of 1 Nov 2026". Apply events up to on_date; if the
        # earliest event predates the baseline and on_date is before it, the
        # baseline still applies. We walk chronologically.
        for when, becomes, src in evs:
            if when <= on_date:
                status = becomes
                source = src
        if status is None:
            return None, None
        return status, source
