"""Whitelist of every keyword a rule may read (Rule Language section 2)."""
from __future__ import annotations

from app.features.registry import FEATURES

EVENT_FIELDS: tuple[str, ...] = (
    "event.type", "event.amount", "event.account_id", "event.customer.id", "event.customer.segment",
    "event.customer.age_band", "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo", "event.geo", "event.device_id",
    "event.rail", "event.memo", "event.counterparty.account_id", "event.counterparty.bank",
    "event.counterparty.name", "event.counterparty.first_seen", "event.agent_id", "event.card_id",
    "event.merchant.id", "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country", "event.success",
    "event.old_device_id", "event.new_device_id", "event.method", "event.beneficiary.account_id",
    "event.beneficiary.bank", "event.beneficiary.name", "event.ref_seq", "event.verdict",
)
EVENT_FIELD_SET = frozenset(EVENT_FIELDS)

BUILTINS: tuple[str, ...] = (
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
)
BUILTIN_SET = frozenset(BUILTINS)
FEATURE_SET = frozenset(FEATURES)

ALL_KEYWORDS = EVENT_FIELD_SET | BUILTIN_SET | FEATURE_SET
UNDEFINED_PREFIX = "undefined:"


def is_keyword(name: str) -> bool:
    return name in ALL_KEYWORDS


def is_echoed(name: str) -> bool:
    """Facts that appear in a response's `facts`: built-ins and features, never event.* fields."""
    return name in BUILTIN_SET or name in FEATURE_SET
