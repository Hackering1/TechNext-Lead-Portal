"""Track the commercial outcome and follow-up of a lead."""
import re
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import security
import store

STAGES = ("qualified", "in_conversation", "proposal", "won", "lost")
CLOSED_STAGES = ("won", "lost")
CURRENCIES = {
    "INR": 2, "USD": 2, "AED": 2, "EUR": 2, "GBP": 2, "HKD": 2,
    "KWD": 3, "SAR": 2, "TZS": 2,
}
_JOIN = """
    SELECT s.id AS lead_id, s.company, s.requirement, s.url AS source_url,
           s.status AS lead_status, o.*
    FROM signals s {join} sales_opportunities o ON o.signal_id=s.id
"""


class Conflict(ValueError):
    pass


def today():
    return datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()


def owners(actor):
    return sorted(set(security.accounts()) | {actor})


def amount_text(value, currency):
    if value is None:
        return ""
    digits = CURRENCIES[currency]
    return f"{Decimal(value).scaleb(-digits):.{digits}f}"


def view(row):
    item = dict(row)
    item["stage"] = item["stage"] or "qualified"
    item["version"] = item["version"] or 0
    currency = item["currency"] or ""
    for source, key in (("estimate_minor", "estimate"), ("won_minor", "won_value")):
        item[key] = amount_text(item.pop(source), currency)
    return item


def list_opportunities():
    rows = store.rows(_JOIN.format(join="JOIN") + " ORDER BY o.updated_at DESC, s.id DESC")
    business_date = today()
    summary = {"active": 0, "followups_due": 0, "unassigned": 0, "won": 0, "lost": 0}
    values = {}
    for row in rows:
        stage = row["stage"]
        if stage in CLOSED_STAGES:
            summary[stage] += 1
        else:
            summary["active"] += 1
            summary["followups_due"] += int(bool(row["follow_up_on"] and row["follow_up_on"] <= business_date))
            summary["unassigned"] += int(not row["owner"])
        currency = row["currency"]
        amount = row["won_minor"] if stage == "won" else row["estimate_minor"] if stage not in CLOSED_STAGES else None
        if currency and amount is not None:
            group = values.setdefault(currency, {"pipeline": 0, "won": 0})
            group["won" if stage == "won" else "pipeline"] += amount
    summary["values"] = [
        {"currency": currency, **{key: amount_text(amount, currency) for key, amount in group.items()}}
        for currency, group in sorted(values.items())
    ]
    return {"items": [view(row) for row in rows], "summary": summary, "today": business_date}


def get_opportunity(lead_id):
    row = store.one(_JOIN.format(join="LEFT JOIN") + " WHERE s.id=?", (lead_id,))
    return view(row) if row else None


def _text(body, field, length):
    value = body.get(field, "")
    if not isinstance(value, str) or len(value.strip()) > length:
        raise ValueError(f"Check the {field.replace('_', ' ')} field.")
    return value.strip()


def _amount(body, field, currency):
    value = _text(body, field, 20)
    if not value:
        return None
    if currency not in CURRENCIES:
        raise ValueError("Choose a currency for the deal value.")
    digits = CURRENCIES[currency]
    if not re.fullmatch(rf"\d{{1,9}}(?:\.\d{{1,{digits}}})?", value, re.ASCII):
        raise ValueError(f"Enter a positive amount with up to {digits} decimal places.")
    minor = int(Decimal(value).scaleb(digits))
    if minor <= 0:
        raise ValueError("Enter a positive amount or leave the value blank.")
    return minor


def save(lead_id, body, actor):
    if not isinstance(body, dict) or type(body.get("version")) is not int or body["version"] < 0:
        raise ValueError("Reload the opportunity before saving.")
    stage = _text(body, "stage", 24)
    if stage not in STAGES:
        raise ValueError("Choose a valid sales stage.")
    owner = _text(body, "owner", 100)
    action = _text(body, "next_action", 300)
    note = _text(body, "outcome_note", 500)
    follow_up = _text(body, "follow_up_on", 10)
    if follow_up:
        try:
            if date.fromisoformat(follow_up).isoformat() != follow_up:
                raise ValueError
        except ValueError:
            raise ValueError("Enter a valid follow-up date.") from None
    currency = _text(body, "currency", 3)
    if currency and currency not in CURRENCIES:
        raise ValueError("Choose a supported currency.")
    estimate = _amount(body, "estimate", currency)
    won = _amount(body, "won_value", currency) if stage == "won" else None
    with store.transaction() as c:
        lead = c.execute("SELECT status FROM signals WHERE id=?", (lead_id,)).fetchone()
        if not lead or lead["status"].startswith("deleted:"):
            raise LookupError("Lead not found.")
        existing = c.execute("SELECT * FROM sales_opportunities WHERE signal_id=?", (lead_id,)).fetchone()
        if body["version"] != (existing["version"] if existing else 0):
            raise Conflict("Someone else updated this opportunity. Reopen it before saving.")
        if not existing and lead["status"] == "ignored":
            raise Conflict("Reopen the lead before tracking it as a sales opportunity.")
        if owner and owner not in owners(actor) and (not existing or owner != existing["owner"]):
            raise ValueError("Choose an existing portal user as the owner.")
        if stage not in CLOSED_STAGES and lead["status"] == "ignored":
            raise Conflict("Reopen the lead before moving the opportunity to an active stage.")
        closed_on = None
        if stage in CLOSED_STAGES:
            closed_on = existing["closed_on"] if existing and existing["stage"] == stage else today()
        values = (stage, owner, action, follow_up or None, currency, estimate, won, note, closed_on)
        if existing and tuple(existing[key] for key in (
            "stage", "owner", "next_action", "follow_up_on", "currency", "estimate_minor",
            "won_minor", "outcome_note", "closed_on"
        )) == values:
            return
        c.execute("""
            INSERT INTO sales_opportunities (
                signal_id, stage, owner, next_action, follow_up_on, currency,
                estimate_minor, won_minor, outcome_note, closed_on, updated_at, version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(signal_id) DO UPDATE SET
                stage=excluded.stage, owner=excluded.owner, next_action=excluded.next_action,
                follow_up_on=excluded.follow_up_on, currency=excluded.currency,
                estimate_minor=excluded.estimate_minor, won_minor=excluded.won_minor,
                outcome_note=excluded.outcome_note, closed_on=excluded.closed_on,
                updated_at=excluded.updated_at, version=excluded.version
        """, (lead_id, *values, store.now(), body["version"] + 1))
        previous = existing["stage"] if existing else "untracked"
        store.audit(c, actor, "sales_update", detail=f"Lead #{lead_id}: {previous} → {stage}")
