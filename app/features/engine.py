"""Generic evaluator for the feature registry over a night's processed history."""
from __future__ import annotations

import json

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.features.registry import FEATURES, KEYS, Feature
from app.timeutil import whole_minutes


@dataclass
class HistEvent:
    seq: int
    type: str
    ts: datetime
    event: dict


_ABSENT = object()


def get_path(obj: Any, path: tuple[str, ...]) -> Any:
    """Value at a dotted path, or None when absent / null / not addressable."""
    cur = obj
    for part in path:
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _tkey(v: Any) -> tuple[str, Any]:
    # values of different JSON types differ: True != 1
    if isinstance(v, bool):
        return ("boolean", v)
    if isinstance(v, (int, float)):
        return ("number", v)
    if isinstance(v, str):
        return ("string", v)
    return (type(v).__name__, json.dumps(v, sort_keys=True))


def _qualifies(feat: Feature, h_type: str, ev: dict) -> bool:
    return h_type in feat.types and (feat.filter is None or feat.filter(ev))


def compute_feature(name: str, current: dict, cur_type: str, cur_ts: datetime,
                    history: list[HistEvent]) -> Any:
    """Value of feature `name` for the current event, or None when missing."""
    feat = FEATURES.get(name)
    if feat is None:
        return None
    key_path = KEYS[feat.key]
    key_val = get_path(current, key_path)
    if key_val is None:
        return None
    kk = _tkey(key_val)

    def same_key(ev: dict) -> bool:
        v = get_path(ev, key_path)
        return v is not None and _tkey(v) == kk

    if feat.window is None:
        # latest earlier qualifying event (no window); do not look further back
        for h in reversed(history):
            if _qualifies(feat, h.type, h.event) and same_key(h.event):
                if feat.agg == "mins_since":
                    return whole_minutes(cur_ts, h.ts)
                return get_path(h.event, feat.field)  # latest: may be None -> missing
        return None

    lo = cur_ts - timedelta(minutes=feat.window)
    selected: list[dict] = [
        h.event for h in history
        if lo <= h.ts <= cur_ts and _qualifies(feat, h.type, h.event) and same_key(h.event)
    ]
    if feat.include_current and _qualifies(feat, cur_type, current):
        selected.append(current)

    if feat.agg == "count":
        return len(selected)
    if feat.agg == "distinct":
        vals = {_tkey(v) for v in (get_path(e, feat.field) for e in selected) if v is not None}
        return len(vals)
    amounts = [a for a in (get_path(e, feat.field) for e in selected) if type(a) is int]
    if feat.agg == "sum":
        return sum(amounts)
    if feat.agg == "max":
        return max(amounts) if amounts else None
    raise ValueError(f"unknown aggregate {feat.agg}")
