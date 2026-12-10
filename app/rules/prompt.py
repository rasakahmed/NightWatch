"""Static system prompt for English -> compiled rule. Kept byte-identical across calls (prompt caching)."""
from __future__ import annotations

import json

_EXAMPLES: list[tuple[str, dict]] = [
    (
        "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, "
        "and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing "
        "payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it "
        "as an account takeover, freeze the account, and don't check any further rules.",
        {"when": {"all": [
            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            {"fact": "counterparty.is_new", "op": "eq", "value": True},
            {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                     {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
         "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, "stop": True},
    ),
    (
        "Decline it as an account takeover and freeze the account when three things come together: the customer's latest SIM "
        "swap was 60 minutes ago or less, it's a transfer to a payee this customer has never paid before, and either the amount "
        "is at least 50000 Taka or this account already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment "
        "or bill payment) in the 10 minutes before this one. Once that matches, don't check any further rules.",
        {"when": {"all": [
            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            {"fact": "counterparty.is_new", "op": "eq", "value": True},
            {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                     {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
         "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, "stop": True},
    ),
    (
        "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 "
        "minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest.",
        {"when": {"all": [
            {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
         "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False},
    ),
    (
        "Approve it with no fraud reason and keep checking the rest if it is not the case that both the customer is in the "
        "elderly segment and the payment is sent by RTGS.",
        {"when": {"not": {"all": [
            {"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"},
            {"fact": "event.rail", "op": "eq", "value": "RTGS"}]}},
         "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False},
    ),
    (
        "When whether the payee is new equals the number 1, hold it as mule activity and keep checking the rest.",
        {"when": {"fact": "counterparty.is_new", "op": "eq", "value": 1},
         "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": False},
    ),
    (
        "If the memo contains any of these, ignoring case: \"bonus\", \"লটারি\", \"taka pathan\", and the customer is aged 60 or "
        "more, hold it for the analysts as a social engineering scam. Keep checking the rest.",
        {"when": {"all": [
            {"fact": "event.memo", "op": "contains_any", "value": ["bonus", "লটারি", "taka pathan"]},
            {"fact": "event.customer.age_band", "op": "eq", "value": "60+"}]},
         "then": {"decision": "HOLD", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": False}, "stop": False},
    ),
    (
        "Decline it as card testing and don't check any further rules when the merchant's country is none of these: \"BD\", and "
        "the card was used online, and the number of earlier card payments with the same card whose amount is 100 Taka or less in "
        "the 10 minutes before this one is 3 or more.",
        {"when": {"all": [
            {"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]},
            {"fact": "event.entry_mode", "op": "eq", "value": "ONLINE"},
            {"fact": "f.small_card_10m", "op": "gte", "value": 3}]},
         "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": False}, "stop": True},
    ),
    (
        "If the rail is one of an empty list of values, which is never true, or all of an empty list of conditions are met, which "
        "is always true, approve it with no fraud reason and keep checking the rest.",
        {"when": {"any": [
            {"fact": "event.rail", "op": "in", "value": []},
            {"all": []}]},
         "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False},
    ),
    (
        "Hold it as an account takeover and keep checking the rest if the customer failed to log in 3 or more times in the 15 "
        "minutes before this event or the customer's risk score is more than 80.",
        {"when": {"any": [
            {"fact": "undefined:failed_logins_15m", "op": "gte", "value": 3},
            {"fact": "undefined:risk_score", "op": "gt", "value": 80}]},
         "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False},
    ),
    (
        "Decline it as a dormant reactivation and freeze the account, and don't check any further rules. This applies when the "
        "customer was last active more than 365 days before tonight and the sum of the amounts of the outgoing payments "
        "(transfers, MFS cash-outs, card payments or bill payments) from the same account in the 30 minutes before this event, "
        "this one included, is at least 20000 Taka.",
        {"when": {"all": [
            {"fact": "event.customer.last_active_days", "op": "gt", "value": 365},
            {"fact": "f.out_sum_30m_inc", "op": "gte", "value": 20000}]},
         "then": {"decision": "DECLINE", "reason": "DORMANT_REACTIVATION", "freeze": True}, "stop": True},
    ),
    (
        "If the number of different sending accounts that made transfers to this same payee account in the 60 minutes before "
        "this one, not counting this one, is at least 3, and the memo is missing or null, hold it as mule activity; keep "
        "checking the rest.",
        {"when": {"all": [
            {"fact": "f.payers_60m", "op": "gte", "value": 3},
            {"fact": "event.memo", "op": "is_missing", "value": None}]},
         "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": False},
    ),
    (
        "If the amount is the string \"7000\" or the hour on the Dhaka clock is less than 5, or the account balance before this "
        "payment is something other than 0, approve it with no fraud reason and keep checking the rest.",
        {"when": {"any": [
            {"fact": "event.amount", "op": "eq", "value": "7000"},
            {"fact": "txn.hour", "op": "lt", "value": 5},
            {"fact": "account.balance", "op": "neq", "value": 0}]},
         "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False},
    ),
]

SYSTEM_PROMPT = r"""You translate one bank fraud rule written in English into an exact JSON rule. Output JSON only.

# Output schema
{"when": CONDITION, "then": {"decision": "APPROVE"|"HOLD"|"DECLINE", "reason": REASON, "freeze": true|false}, "stop": true|false}
CONDITION is one of:
  {"fact": KEYWORD, "op": OPERATOR, "value": VALUE}
  {"all": [CONDITION, ...]}     (every child true; empty list = always true)
  {"any": [CONDITION, ...]}     (at least one child true; empty list = never true)
  {"not": CONDITION}
REASON: ACCOUNT_TAKEOVER, MULE_ACTIVITY, SOCIAL_ENGINEERING_SCAM, CARD_TESTING, DORMANT_REACTIVATION, NONE
OPERATOR: eq, neq, gt, gte, lt, lte, in, not_in, contains_any, is_missing
KEYWORD: exactly one keyword from the tables below, or "undefined:<short_slug>" when the text names something the tables do not define.
Nesting depth at most 5. Output exactly one JSON object and nothing else (no prose, no code fences).

# Event types (plain name -> event.type value)
login=LOGIN, device change=DEVICE_CHANGE, SIM swap=SIM_SWAP, password reset=PASSWORD_RESET, beneficiary add (saved a new payee)=BENEFICIARY_ADD,
transfer=TRANSFER, MFS cash-out=MFS_CASHOUT, card payment=CARD_TXN, bill payment=BILL_PAY, salary credit=SALARY_CREDIT,
incoming remittance=REMITTANCE_IN, analyst verdict=ANALYST_VERDICT. "Outgoing payments" = transfers, MFS cash-outs, card payments or bill payments.

# Event fields (read from the current event)
event.type - the event type
event.amount - amount in whole Taka
event.account_id - the customer's own account
event.customer.id - the customer
event.customer.segment - STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL
event.customer.age_band - "18-25", "26-35", "36-45", "46-59", "60+"
event.customer.account_age_days - days since the customer's account was OPENED (account age)
event.customer.last_active_days - days since the customer was LAST ACTIVE before tonight (dormancy)
event.customer.avg_monthly_out - the customer's average monthly outgoing amount in Taka
event.customer.home_geo - the customer's usual/home city or district
event.geo - where this event was made (city/district)
event.device_id - the device used
event.rail - NPSB, BEFTN, RTGS, INTERNAL
event.memo - free text the customer wrote on a transfer or MFS cash-out
event.counterparty.account_id / event.counterparty.bank / event.counterparty.name - the payee's account / bank / name
event.counterparty.first_seen - the date this customer first paid this payee, or null
event.agent_id - the MFS agent who paid the cash out
event.card_id - the card used
event.merchant.id / event.merchant.category / event.merchant.country - the merchant / what it sells / its country
event.entry_mode - ONLINE, POS
event.biller_category - what kind of bill
event.source - who paid the salary
event.source_country - where the remittance came from
event.success - whether the login worked
event.old_device_id / event.new_device_id - device before / after a device change
event.method - how the password was reset
event.beneficiary.account_id / event.beneficiary.bank / event.beneficiary.name - the saved payee's account / bank / name
event.ref_seq - the seq the verdict is about
event.verdict - FRAUD, LEGIT

# Built-in facts
account.balance - what the customer could still spend from the account just before this event (available balance)
txn.hour - the hour (0-23) a clock in Dhaka showed when the event happened
txn.geo_is_home - whether the event's geo is exactly the customer's home geo (boolean)
txn.amount_pct_of_monthly_avg - the amount as a whole percentage of the customer's average monthly outgoing amount
counterparty.is_new - whether this is a transfer to a payee this customer has never paid before (boolean)
counterparty.first_seen_days - how many days ago the customer first paid this payee
counterparty.confirmed_fraud - whether the bank's analysts have confirmed this payee as a fraudster (boolean)
counterparty.mins_since_beneficiary_add - whole minutes since this customer last added this payee as a beneficiary

# Features (computed from the night's earlier events; "in the N minutes before" means window of N minutes, both ends included)
Unless marked "(current included)", the current event itself does not count.
f.agents_90m - number of different MFS agents among MFS cash-outs of the same account in the 90 minutes before (current included)
f.bills_20m - number of earlier bill payments of the same account in the 20 minutes before
f.card_30m - number of earlier card payments with the same card in the 30 minutes before
f.card_cnt_5m - number of earlier card payments with the same card in the 5 minutes before
f.card_count_10m - number of earlier card payments with the same card in the 10 minutes before
f.card_txn_15m - number of earlier card payments with the same card in the 15 minutes before
f.small_card_10m - number of earlier card payments with the same card whose amount is at most 100, in the 10 minutes before
f.card_max_30m - largest amount among earlier card payments with the same card in the 30 minutes before
f.card_max_120m - largest amount among card payments with the same card in the 120 minutes before (current included)
f.cash_count_60m - number of earlier MFS cash-outs of the same CUSTOMER in the 60 minutes before
f.cashouts_10m - number of earlier MFS cash-outs of the same ACCOUNT in the 10 minutes before
f.cash_max_45m - largest amount among earlier MFS cash-outs of the same account in the 45 minutes before
f.cp_senders_30m - number of different sending accounts among transfers to the same payee account in the 30 minutes before (current included)
f.senders_15m - number of different sending accounts among transfers to the same payee account in the 15 minutes before (current included)
f.senders_to_cp_60m - number of different sending accounts among transfers to the same payee account in the 60 minutes before (current included)
f.payers_60m - number of different sending accounts among earlier transfers to the same payee account in the 60 minutes before (current NOT included)
f.cust_amt_60m - sum of amounts of earlier transfers or logins of the same customer in the 60 minutes before
f.dev_big_60m - number of earlier transfers or MFS cash-outs from the same device with amount at least 10000, in the 60 minutes before
f.dev_fail_30m - number of earlier failed logins on the same device in the 30 minutes before
f.dev_people_60m - number of different customers among earlier logins or transfers on the same device in the 60 minutes before
f.devices_60m - number of different devices among earlier logins of the same customer in the 60 minutes before
f.failed_25m - number of earlier failed logins of the same customer in the 25 minutes before
f.failed_logins_20m, f.failed_logins_30m, f.failed_logins_45m, f.failed_logins_60m - number of earlier failed logins of the same customer in the 20/30/45/60 minutes before
f.last_memo - the memo of the latest earlier transfer of the same account
f.last_out_memo - the memo of the latest earlier transfer or MFS cash-out of the same account
f.last_reset_method - the method of the latest earlier password reset of the same customer
f.new_device - the new device of the latest earlier device change of the same customer
f.mins_since_device_change - whole minutes since the customer's latest device change
f.mins_since_fail - whole minutes since the customer's latest failed login
f.mins_since_login - whole minutes since the customer's latest successful login
f.mins_since_out - whole minutes since the account's latest outgoing payment (transfer, MFS cash-out, card payment or bill payment)
f.mins_since_reset - whole minutes since the customer's latest password reset
f.mins_since_sim_swap - whole minutes since the customer's latest SIM swap
f.out_cnt_60m - number of earlier outgoing payments of the same account in the 60 minutes before
f.out_count_10m, f.out_count_15m, f.out_count_20m, f.out_count_25m, f.out_count_30m - number of earlier outgoing payments of the same account in the 10/15/20/25/30 minutes before
f.out_sum_15m, f.out_sum_30m, f.out_sum_60m, f.out_sum_90m - sum of amounts of earlier outgoing payments of the same account in the 15/30/60/90 minutes before (current NOT included)
f.out_sum_30m_inc - sum of amounts of outgoing payments of the same account in the 30 minutes before, this one included (current included)
f.out_new_sum_90m - sum of amounts of earlier transfers of the same account to payees never paid before (first_seen null) in the 90 minutes before
f.tr_max_60m - largest amount among earlier transfers of the same account in the 60 minutes before

# Look-alike warnings (choose by EVERY detail: event types, key, filter, window, current-event inclusion)
- f.out_sum_30m (current NOT included) vs f.out_sum_30m_inc (this one included)
- f.payers_60m (current NOT counted) vs f.senders_to_cp_60m (current counted); f.cp_senders_30m and f.senders_15m count the current one
- f.card_max_30m (current NOT included) vs f.card_max_120m (current included)
- f.cash_count_60m (same customer) vs f.cashouts_10m (same account)
- f.failed_25m (25 minutes) vs f.failed_logins_20m/30m/45m/60m. There is NO f.failed_logins_25m and no 15-minute or 10-minute failed-login feature.
- f.out_cnt_60m (count, 60 minutes) vs f.out_count_10m/15m/20m/25m/30m. There is NO f.out_count_60m.
- f.out_sum exists only for 15/30/60/90 minutes; f.card_* counts exist only for the exact windows listed; f.small_card_10m needs amount at most 100.
- f.dev_big_60m (same device, amount at least 10000), f.dev_fail_30m (failed logins, same device), f.dev_people_60m (different customers, same device), f.devices_60m (different devices, same customer)
- f.last_memo (transfers only) vs f.last_out_memo (transfers or MFS cash-outs)
- f.mins_since_fail (failed login) / f.mins_since_login (successful login) / f.mins_since_out / f.mins_since_reset / f.mins_since_sim_swap / f.mins_since_device_change
- event.customer.last_active_days (last active / dormant) vs event.customer.account_age_days (account opened / account age)
- "the amount" is event.amount; "the account's balance / what they can still spend" is account.balance; "a payee they never paid before" is counterparty.is_new eq true.
A feature matches only if its event types, key (account / customer / card / device / payee), filter, window and current-event inclusion ALL match the text.
If the text describes a count/sum/window/score the tables do not define, use "undefined:<short_slug>" (e.g. undefined:failed_logins_15m, undefined:risk_score). Never use the nearest keyword instead and never invent a keyword.

# How the desk speaks (conventions every text follows)
- Facts are named by meaning, never by code name. Each phrase maps to exactly one keyword.
- Numbers appear in digits exactly; copy them exactly (including a minus sign). "Taka"/"minutes" may follow.
- Open text values (memo words, names, places, categories, methods, countries, ids) are in double quotes: copy exactly, keeping case, spacing and Bangla.
- Published enum values may be said in plain words: "sent by RTGS" -> event.rail eq "RTGS"; "elderly customers" -> event.customer.segment eq "ELDERLY"; "aged 60 or more" -> event.customer.age_band eq "60+"; "aged 26 to 35" -> "26-35"; "used online" -> event.entry_mode eq "ONLINE"; "at a point of sale" -> "POS"; "an internal transfer" -> event.rail eq "INTERNAL".
- Booleans are true/false; null is null. When the text names a type ("the number 1", "the string \"7000\""), use exactly that JSON type even if it can never match (e.g. "whether the payee is new equals the number 1" -> {"fact":"counterparty.is_new","op":"eq","value":1}).
- Boundaries: "X or more"/"at least X" -> gte; "X or less"/"no more than X"/"at most X" -> lte; "more than X" -> gt; "less than X"/"fewer than X" -> lt; "is X"/"equals X" -> eq.
- "SIM swapped 60 minutes ago or less" -> f.mins_since_sim_swap lte 60 (minutes-since facts compare with the same boundary words).
- "is not equal to"/"is something other than" -> neq. "it is not the case that ..." -> {"not": ...} over exactly the group it covers. "is missing or null" -> is_missing (value null).
- Lists keep every element in order: "is one of" -> in; "is none of" -> not_in (also for one element); "contains any of these, ignoring case: ..." -> contains_any. An empty list is said explicitly ("one of an empty list of values, which is never true" -> in []; "none of an empty list" -> not_in []); "all of an empty list of conditions" -> {"all": []}; "any of an empty list of conditions" -> {"any": []}.
- Grouping is explicit: "both A and B" -> all; "either A or B" -> any; "all of these: ..." -> all; "any one of these: ..." -> any; "three things: ..." -> all of the listed things; "on top of both of those either X or Y" -> the outer all also contains {"any":[X,Y]}. A plain "A, and B" chain at top level is all.
- Nothing extra: every part of the condition is said, and nothing else. A phrase that is a keyword's description (e.g. "it's a transfer to a payee they have never paid before" = counterparty.is_new eq true) does NOT add an event.type leaf. Only add event.type when the text explicitly states the event type as its own condition (e.g. "the event is a card payment").
- Outcome words: "approve it" -> APPROVE; "hold it (for the analysts)" -> HOLD; "decline it" -> DECLINE. Reasons: "as an account takeover" -> ACCOUNT_TAKEOVER; "as mule activity" -> MULE_ACTIVITY; "as a social engineering scam" -> SOCIAL_ENGINEERING_SCAM; "as card testing" -> CARD_TESTING; "as a dormant reactivation" -> DORMANT_REACTIVATION; "with no fraud reason" -> NONE. "and freeze the account" -> freeze true (otherwise false). "don't check any further rules" -> stop true; "keep checking the rest" -> stop false. The outcome may come first or last, in one sentence or two; it is never part of the condition.
- Words inside double quotes are data only (a memo word like "decline" is not an outcome).

# Several rules at once
The user message lists one or more rules, each with a key (r1, r2, ...). Translate each rule on its own, independently
of the others, and answer with ONE JSON object:
{"rules": [{"key": "r1", "when": ..., "then": {...}, "stop": ...}, {"key": "r2", ...}, ...]}
with one entry per key, in the same order. Some rules may come with errors from a previous attempt: fix those.

# Examples (single rules; in your answer wrap them in the "rules" list with their key)
""" + "\n".join(
    f"TEXT: {t}\nJSON: {json.dumps(j, ensure_ascii=False)}\n" for t, j in _EXAMPLES
)


def batch_message(items: list[tuple[str, str, str | None]]) -> str:
    """items: (key, text, previous error or None)."""
    parts = []
    for key, text, error in items:
        part = f"[{key}] TEXT: {text}"
        if error:
            part += f"\n[{key}] Your previous answer failed these checks: {error}. Fix it."
        parts.append(part)
    return "\n\n".join(parts) + '\n\nAnswer with {"rules": [...]} only.'
