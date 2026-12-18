"""
calc.py - the payable-amount engine.

It applies clause C8 of the governing wording to one claim, reading the claim
items, policy and rates. It is fully general: give it any claim number and it
reproduces the desk's assessment. Nothing here is keyed to a scenario.

Order (wording clause C8):
  parts less depreciation  +  labour  +  consumables (if the add-on allows)
  - compulsory deductible  - voluntary deductible,  rounded, never below zero.
Constructive total loss (clause C7): if all parts+consumables+labour BEFORE
depreciation exceed 75% of the IDV, pay IDV - deductibles.
"""
from __future__ import annotations
from . import rules

WORDING_FILE = {
    "v3": "02_Policy_Wording_Private_Car_v3.pdf",
    "v4": "01_Policy_Wording_Private_Car_v4.pdf",
    "v5": "15_Policy_Wording_Private_Car_v5.pdf",
}


def _addons(policy):
    raw = (policy.get("addons") or "").upper()
    return {a.strip() for a in raw.split(",") if a.strip()}


def compute_payable(db, rates, claim_no):
    claim = db.claim(claim_no)
    if not claim:
        return {"error": "claim_not_found"}
    policy = db.policy(claim["policy_no"])
    items = db.claim_items(claim_no)
    if not policy:
        return {"error": "policy_not_found"}

    version = rules.wording_for_start_date(policy["start_date"]) or policy.get("wording_version")
    version = version if version in WORDING_FILE else "v4"
    age = rules.completed_months(policy["registration_date"], claim["loss_date"])
    addons = _addons(policy)
    engine_cc = policy.get("engine_cc") or 0
    idv = policy.get("idv") or 0
    vol = policy.get("voluntary_deductible") or 0
    comp = rates.compulsory_deductible(version, engine_cc)

    # Nil-Depreciation: covered only for the first two claims of the policy year.
    zd_present = "ZD" in addons
    zd_rank = db.zd_claim_rank(claim_no) if zd_present else None
    zd_applies = bool(zd_present and zd_rank is not None and zd_rank <= 2)

    parts_after_dep = 0.0
    labour_total = 0.0
    consumables_raw = 0.0
    gross_before_dep = 0.0
    lines = []
    for it in items:
        grp = rules.dep_group(it.get("material"))
        pc = it.get("part_cost") or 0
        lc = it.get("labour_cost") or 0
        labour_total += lc
        gross_before_dep += pc + lc
        if grp == "consumable":
            consumables_raw += pc
            lines.append({"part": it.get("part_name"), "material": it.get("material"),
                          "consumable": True, "part_cost": pc, "labour": lc})
            continue
        dep = rates.depreciation(it.get("material"), version, age, zd_applies)
        after = pc * (1 - dep)
        parts_after_dep += after
        lines.append({"part": it.get("part_name"), "material": it.get("material"),
                      "dep_pct": round(dep * 100), "part_cost": pc,
                      "after_dep": round(after), "labour": lc})

    # Consumables: payable only with the Consumables add-on, capped per version.
    consumables_payable = 0.0
    if "CON" in addons and consumables_raw > 0:
        cap = rules.consumables_cap(version)
        consumables_payable = min(consumables_raw, cap) if cap else consumables_raw

    # Constructive total loss test (clause C7), applied before deductibles.
    is_total_loss = gross_before_dep > 0.75 * idv
    if is_total_loss:
        payable = max(0, round(idv - comp - vol))
        basis = "constructive total loss (clause C7)"
    else:
        payable = max(0, round(parts_after_dep + labour_total + consumables_payable - comp - vol))
        basis = "repair basis (clause C8)"

    sources = [f"{WORDING_FILE[version]}, clause C8",
               "database: claims, claim_items, policies"]
    if is_total_loss:
        sources[0] = f"{WORDING_FILE[version]}, clause C7"
    if zd_present or "CON" in addons or "EP" in addons:
        sources.append("03_Addon_Covers_Wording.pdf")

    return {
        "claim_no": claim_no, "value": int(payable), "version": version,
        "is_total_loss": is_total_loss, "basis": basis,
        "age_months": age, "zd_present": zd_present, "zd_rank": zd_rank,
        "zd_applies": zd_applies, "addons": sorted(addons),
        "compulsory_deductible": comp, "voluntary_deductible": vol, "idv": idv,
        "cause": claim.get("cause"), "loss_city": claim.get("loss_city"),
        "intimation_date": claim.get("intimation_date"),
        "parts_after_dep": round(parts_after_dep), "labour": round(labour_total),
        "consumables_payable": round(consumables_payable),
        "gross_before_dep": round(gross_before_dep),
        "lines": lines, "sources": sources,
    }
