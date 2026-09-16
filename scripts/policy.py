"""
Wafa policy engine — intercepts every transfer before signing; owns its own
counting state.

Checks (any one failing rejects the transfer, and the wallet is never unlocked):
  1. kill_switch: emergency stop
  2. per-tx limit      max_per_tx_native / max_per_tx_token
  3. daily cumulative  daily_limit_native / daily_limit_token
  4. rate limits       max_tx_per_minute / max_tx_per_hour
  5. recipient whitelist  whitelist
  6. purpose/reason    require_reason / allowed_purposes

State ownership:
  This module owns the two runtime counters ("daily cumulative" and "rate
  window") and persists them to state.json through store's generic KV
  (load_state / save_state). store only handles file I/O and is unaware of the
  counters' semantics or structure.

  - check()           reads state + policy, returns a Decision (read-only)
  - record_outcome()  writes state (called only after a successful send);
                      updates the daily cumulative and rate timestamp at once
  - get_daily_spent / count_tx_in_window  read-only queries for CLI display

These are the "soft" guardrails for agent-initiated payments: application-level
rejection. On-chain hard constraints (e.g. ERC-4337 session keys) are out of
scope for now; see references/security.md.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date

import yaml

import i18n
from store import load_state, policy_path, save_state

i18n.register("policy", {
    "ok": {
        "en": "approved",
        "zh": "通过",
    },
    "kill_switch": {
        "en": "kill switch is enabled: all transfers are rejected",
        "zh": "kill_switch 已开启: 所有转账被拒绝",
    },
    "per_tx": {
        "en": "per-transaction limit exceeded: {amount} > {cap} ({kind})",
        "zh": "超过单笔限额: {amount} > {cap} ({kind})",
    },
    "daily": {
        "en": (
            "daily cumulative limit exceeded: spent {spent} today, this transfer "
            "{amount}, total {total} > cap {cap} ({kind})"
        ),
        "zh": "超过日累计限额: 今日已花费 {spent}, 本次 {amount}, 合计 {total} > 上限 {cap} ({kind})",
    },
    "rate_minute": {
        "en": "rate limit triggered: {n} transfers in the last 60 seconds (cap {cap})",
        "zh": "触发速率限制: 最近 60 秒内已有 {n} 笔(上限 {cap})",
    },
    "rate_hour": {
        "en": "rate limit triggered: {n} transfers in the last hour (cap {cap})",
        "zh": "触发速率限制: 最近 1 小时内已有 {n} 笔(上限 {cap})",
    },
    "whitelist": {
        "en": "recipient not in whitelist: {to}",
        "zh": "收款方不在白名单: {to}",
    },
    "reason_missing": {
        "en": (
            "missing transfer reason: policy requires --reason; please provide "
            "the purpose of this transfer"
        ),
        "zh": "缺少转账理由: 策略要求 --reason, 请附上转账用途",
    },
    "purpose": {
        "en": "purpose not in allowlist: '{reason}'; allowed: {allowed_list}",
        "zh": "用途不在允许列表: '{reason}'. 允许: {allowed_list}",
    },
})

t = i18n.t


# ---------------------------------------------------------------------------
# Policy config loading
# ---------------------------------------------------------------------------

def load_policy() -> dict:
    """Load policy.yaml; if absent, return a relaxed default (does not block basic use)."""
    p = policy_path()
    if not p.exists():
        return _relaxed_policy()
    with open(p, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data


def _relaxed_policy() -> dict:
    """Fallback used when no policy file exists: keep only require_reason, no other limits."""
    return {
        "limits": {},
        "rate_limit": {},
        "whitelist": {"enabled": False, "addresses": []},
        "safety": {"require_reason": False, "allowed_purposes": []},
        "kill_switch": False,
    }


# ---------------------------------------------------------------------------
# Decision result
# ---------------------------------------------------------------------------

@dataclass
class Decision:
    """Result of a policy check.

    reason: localized, human-readable text (follows the current UI language);
            meant for terminal display only.
    code:   language-stable machine identifier, safe to persist (the audit log
            records this, so the trail stays comparable across languages).
    """

    allowed: bool
    reason: str = ""
    detail: dict | None = None
    code: str = ""

    def __bool__(self) -> bool:
        return self.allowed


def check(
    amount: float,
    to_address: str,
    reason: str | None,
    kind: str = "native",
) -> Decision:
    """
    Run every policy check (read-only, does not mutate state).

    amount:     human-readable amount (ETH or USDC)
    to_address: recipient address
    reason:     transfer reason (from --reason)
    kind:       'native' or 'token'; selects which set of limits to consult
    Returns a Decision; when allowed=False the reason gives the rejection cause
    (localized) and code the stable machine identifier of that cause.
    """
    policy = load_policy()

    # 0. Emergency stop
    if policy.get("kill_switch", False):
        return Decision(False, t("policy.kill_switch"), code="kill_switch")

    limits = policy.get("limits", {})
    rate = policy.get("rate_limit", {})
    whitelist = policy.get("whitelist", {})
    safety = policy.get("safety", {})

    # 1. Per-transaction limit
    max_per_tx_key = f"max_per_tx_{kind}"
    if max_per_tx_key in limits:
        cap = float(limits[max_per_tx_key])
        if amount > cap:
            return Decision(
                False,
                t("policy.per_tx", amount=amount, cap=cap, kind=kind),
                {"limit_type": "per_tx", "cap": cap, "amount": amount},
                code="per_tx",
            )

    # 2. Daily cumulative limit
    daily_key = f"daily_limit_{kind}"
    if daily_key in limits:
        cap = float(limits[daily_key])
        spent = get_daily_spent(kind=kind)
        if spent + amount > cap:
            return Decision(
                False,
                t(
                    "policy.daily",
                    spent=spent,
                    amount=amount,
                    total=spent + amount,
                    cap=cap,
                    kind=kind,
                ),
                {"limit_type": "daily", "cap": cap, "spent": spent, "amount": amount},
                code="daily",
            )

    # 3. Rate limits
    per_minute = rate.get("max_tx_per_minute")
    if per_minute is not None:
        n = count_tx_in_window(60)
        if n >= int(per_minute):
            return Decision(
                False,
                t("policy.rate_minute", n=n, cap=per_minute),
                {"limit_type": "rate_minute", "count": n, "cap": per_minute},
                code="rate_minute",
            )
    per_hour = rate.get("max_tx_per_hour")
    if per_hour is not None:
        n = count_tx_in_window(3600)
        if n >= int(per_hour):
            return Decision(
                False,
                t("policy.rate_hour", n=n, cap=per_hour),
                {"limit_type": "rate_hour", "count": n, "cap": per_hour},
                code="rate_hour",
            )

    # 4. Recipient whitelist
    if whitelist.get("enabled", False):
        allowed_addrs = {
            a.lower().strip() for a in whitelist.get("addresses", []) if a
        }
        if to_address.lower().strip() not in allowed_addrs:
            return Decision(
                False,
                t("policy.whitelist", to=to_address),
                {"limit_type": "whitelist", "to": to_address},
                code="whitelist",
            )

    # 5. Purpose/reason
    if safety.get("require_reason", False):
        if not reason or not reason.strip():
            return Decision(
                False,
                t("policy.reason_missing"),
                {"limit_type": "reason_required"},
                code="reason_required",
            )
    allowed_purposes = safety.get("allowed_purposes") or []
    if allowed_purposes and reason:
        if reason.strip() not in allowed_purposes:
            return Decision(
                False,
                t("policy.purpose", reason=reason, allowed_list=allowed_purposes),
                {"limit_type": "purpose", "reason": reason, "allowed": allowed_purposes},
                code="purpose",
            )

    return Decision(True, t("policy.ok"), code="ok")


# ---------------------------------------------------------------------------
# State writes — called only after a successful send
# ---------------------------------------------------------------------------

def record_outcome(amount: float, kind: str = "native") -> None:
    """Record one successful send: updates the daily cumulative and the rate timestamp.

    This is the only public write entry point for policy state. Callers invoke it
    exactly once after a successful send; policy guarantees the daily cumulative
    and the rate window are updated together, so callers cannot miss one of them.
    Failed/rejected sends must not call this (the rate window only counts
    successful sends).
    """
    _record_spend(amount, kind=kind)
    _record_tx_timestamp()


# ---------------------------------------------------------------------------
# Read-only queries — for CLI display
# ---------------------------------------------------------------------------

def get_daily_spent(kind: str = "native") -> float:
    """Read today's cumulative spend. kind: 'native' | 'token'."""
    state = load_state()
    today = _today_key()
    return state.get("daily", {}).get(today, {}).get(kind, 0.0)


def count_tx_in_window(seconds: int) -> int:
    """Count transfers within the last N seconds."""
    state = load_state()
    txs = state.get("tx_timestamps", [])
    cutoff = time.time() - seconds
    return sum(1 for t in txs if t >= cutoff)


# ---------------------------------------------------------------------------
# Internal: counter state read/write
# ---------------------------------------------------------------------------

def _today_key() -> str:
    """Today's date key, used for the rolling daily-cumulative reset."""
    return date.today().isoformat()


def _record_spend(amount: float, kind: str = "native") -> None:
    """Add to today's spend and persist it."""
    state = load_state()
    today = _today_key()
    daily = state.setdefault("daily", {})
    today_entry = daily.setdefault(today, {"native": 0.0, "token": 0.0})
    today_entry[kind] = round(today_entry.get(kind, 0.0) + amount, 8)
    save_state(state)


def _record_tx_timestamp() -> None:
    """Record one transfer timestamp (for rate limiting) and persist it."""
    state = load_state()
    txs = state.setdefault("tx_timestamps", [])
    txs.append(time.time())
    # Keep only the last hour (enough to cover both the minute and hour windows)
    cutoff = time.time() - 3600
    state["tx_timestamps"] = [t for t in txs if t >= cutoff]
    save_state(state)
