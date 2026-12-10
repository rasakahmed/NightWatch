"""Response builders and explanation strings."""
from __future__ import annotations

import json
from typing import Any


def ack() -> dict:
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def _fmt(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False)


def money(decision: str, reason_codes: list[str], matched_rules: list[str], actions: list[dict],
          balance_after: int, explanation: str, facts: dict | None = None) -> dict:
    body: dict[str, Any] = {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched_rules,
        "actions": actions,
        "balance_after": balance_after,
    }
    if facts is not None:
        body["facts"] = facts
    body["explanation"] = explanation
    return body


def explain_money_in(etype: str, amount: int, balance: int) -> str:
    return f"APPROVE: {etype} credits {amount} Taka; no rules apply to money coming in. Balance {balance}."


def explain_frozen(account_id: str) -> str:
    return f"DECLINE: account {account_id} is frozen for the rest of the night."


def explain_funds(available: int, amount: int) -> str:
    return f"DECLINE: available balance {available} is lower than the amount {amount}."


def explain_rules(decision: str, reason_codes: list[str], matched: list, default_used: bool,
                  capacity_exceeded: bool, froze: str | None, facts: dict) -> str:
    if default_used:
        head = f"{decision} by ruleset default ({', '.join(reason_codes)}); no rule matched"
    else:
        by = ", ".join(f"{r.id} ({r.decision} {r.reason})" for r in matched)
        head = f"{decision} by {by}"
    if capacity_exceeded:
        head += "; HOLD turned into APPROVE because this hour's analyst capacity is used up"
    if froze:
        head += f"; account {froze} frozen"
    if facts:
        head += "; facts: " + ", ".join(f"{k}={_fmt(v)}" for k, v in facts.items())
    return head + "."
