"""
policy.py tests — policy engine: per-transaction / daily / rate / whitelist /
purpose / kill_switch.
Key point: every check must intercept before signing and must not touch keys on
rejection.

Every Decision also carries a language-stable `code` (persisted in the audit
log), separate from the localized `reason` (terminal display only).
"""
from __future__ import annotations

import pytest

import i18n
import policy
import store
from conftest import WHITELIST_ADDR, OTHER_ADDR


def ok_decision():
    """Build a legitimate baseline check that tests perturb from."""
    return policy.check(
        amount=0.01, to_address=WHITELIST_ADDR, reason="test", kind="native"
    )


class TestPolicyBaseline:
    def test_legitimate_passes(self, strict_policy):
        """In whitelist + small amount + with reason -> approved"""
        d = policy.check(0.01, WHITELIST_ADDR, "reason", "native")
        assert d.allowed
        assert d.reason == "approved"
        assert d.code == "ok"


class TestPerTxLimit:
    def test_over_per_tx_native_rejected(self, strict_policy):
        d = policy.check(50, WHITELIST_ADDR, "reason", "native")
        assert not d.allowed
        assert d.detail["limit_type"] == "per_tx"
        assert "per-transaction limit exceeded" in d.reason
        assert d.code == "per_tx"

    def test_over_per_tx_token_rejected(self, strict_policy):
        d = policy.check(100, WHITELIST_ADDR, "reason", "token")
        assert not d.allowed
        assert d.detail["limit_type"] == "per_tx"
        assert d.code == "per_tx"

    def test_at_limit_passes(self, strict_policy):
        # exactly at the 0.05 cap should pass
        d = policy.check(0.05, WHITELIST_ADDR, "reason", "native")
        assert d.allowed


class TestDailyLimit:
    def test_over_daily_rejected(self, strict_policy):
        # simulate 0.48 already spent today; spending 0.05 more exceeds the 0.5 cap
        import datetime
        today = datetime.date.today().isoformat()
        store.save_state({"daily": {today: {"native": 0.48, "token": 0.0}}})
        d = policy.check(0.05, WHITELIST_ADDR, "reason", "native")
        assert not d.allowed
        assert d.detail["limit_type"] == "daily"
        assert "daily cumulative limit exceeded" in d.reason
        assert d.code == "daily"

    def test_daily_accumulates(self, strict_policy):
        # inject daily state directly (bypassing record_outcome, which would also
        # record a rate timestamp and trigger max_tx_per_minute; here we only test
        # the daily accumulation and cap logic)
        import datetime
        today = datetime.date.today().isoformat()
        store.save_state({"daily": {today: {"native": 0.45, "token": 0.0}}})
        # accumulated 0.45, spend 0.05 more: total 0.50 = cap, passes
        d1 = policy.check(0.05, WHITELIST_ADDR, "r", "native")
        assert d1.allowed
        # after recording, accumulated 0.50; spend 0.01 more: total 0.51 > 0.5, rejected
        policy.record_outcome(0.05, "native")
        d2 = policy.check(0.01, WHITELIST_ADDR, "r", "native")
        assert not d2.allowed


class TestRateLimit:
    def test_minute_rate_exceeded(self, strict_policy):
        store.save_state({})
        for _ in range(5):
            policy.record_outcome(0.01, "native")
        # the 6th transfer should be intercepted by the rate limit
        d = policy.check(0.01, WHITELIST_ADDR, "r", "native")
        assert not d.allowed
        assert d.detail["limit_type"] == "rate_minute"
        assert "rate limit triggered" in d.reason
        assert "last 60 seconds" in d.reason
        assert d.code == "rate_minute"

    def test_hour_rate_exceeded(self, strict_policy):
        # 50 timestamps older than 60s but inside the hour: the minute window is
        # clear, the hour window (cap 50) is not
        import time
        store.save_state({"tx_timestamps": [time.time() - 120] * 50})
        d = policy.check(0.01, WHITELIST_ADDR, "r", "native")
        assert not d.allowed
        assert d.detail["limit_type"] == "rate_hour"
        assert "last hour" in d.reason
        assert d.code == "rate_hour"


class TestWhitelist:
    def test_non_whitelisted_rejected(self, strict_policy):
        d = policy.check(0.01, OTHER_ADDR, "reason", "native")
        assert not d.allowed
        assert d.detail["limit_type"] == "whitelist"
        assert "recipient not in whitelist" in d.reason
        assert d.code == "whitelist"

    def test_whitelist_disabled_allows_all(self, tmp_wafa_home):
        """Default relaxed policy with whitelist off: any address should pass (nothing else limits it)"""
        import yaml
        pol = {
            "limits": {}, "rate_limit": {},
            "whitelist": {"enabled": False, "addresses": []},
            "safety": {"require_reason": False, "allowed_purposes": []},
            "kill_switch": False,
        }
        with open(store.policy_path(), "w") as f:
            yaml.dump(pol, f)
        store.save_state({})
        d = policy.check(0.01, OTHER_ADDR, None, "native")
        assert d.allowed


class TestReasonAndPurpose:
    def test_missing_reason_rejected(self, strict_policy):
        d = policy.check(0.01, WHITELIST_ADDR, None, "native")
        assert not d.allowed
        assert d.detail["limit_type"] == "reason_required"
        assert "missing transfer reason" in d.reason
        assert d.code == "reason_required"

    def test_empty_reason_rejected(self, strict_policy):
        d = policy.check(0.01, WHITELIST_ADDR, "   ", "native")
        assert not d.allowed

    def test_allowed_purposes_enforced(self, tmp_wafa_home):
        import yaml
        pol = {
            "limits": {}, "rate_limit": {},
            "whitelist": {"enabled": False, "addresses": []},
            "safety": {"require_reason": True, "allowed_purposes": ["api_access", "data_buy"]},
            "kill_switch": False,
        }
        with open(store.policy_path(), "w") as f:
            yaml.dump(pol, f)
        store.save_state({})
        # allowed purpose
        assert policy.check(0.01, OTHER_ADDR, "api_access", "native").allowed
        # disallowed purpose
        d = policy.check(0.01, OTHER_ADDR, "gambling", "native")
        assert not d.allowed
        assert d.detail["limit_type"] == "purpose"
        assert "purpose not in allowlist" in d.reason
        assert d.code == "purpose"


class TestKillSwitch:
    def test_kill_switch_blocks_all(self, strict_policy):
        import yaml
        strict_policy["kill_switch"] = True
        with open(store.policy_path(), "w") as f:
            yaml.dump(strict_policy, f)
        # even when every other condition is legitimate, kill_switch vetoes
        d = policy.check(0.01, WHITELIST_ADDR, "reason", "native")
        assert not d.allowed
        assert "kill switch is enabled" in d.reason
        assert d.code == "kill_switch"


class TestDecisionCode:
    """Decision.code is language-stable (persisted in the audit log), while
    Decision.reason is localized and meant for terminal display only."""

    def test_code_stable_while_reason_is_localized(self, strict_policy, monkeypatch):
        d_en = policy.check(50, WHITELIST_ADDR, "reason", "native")
        assert d_en.code == "per_tx"
        assert "per-transaction limit exceeded" in d_en.reason

        monkeypatch.setenv("WAFA_LANG", "zh")
        i18n.reset_cache()
        d_zh = policy.check(50, WHITELIST_ADDR, "reason", "native")
        assert d_zh.code == d_en.code == "per_tx"  # code does not move with language
        assert d_zh.reason != d_en.reason          # the human text does
        assert "超过单笔限额" in d_zh.reason

    def test_kill_switch_code_stable_across_languages(self, strict_policy, monkeypatch):
        import yaml
        strict_policy["kill_switch"] = True
        with open(store.policy_path(), "w") as f:
            yaml.dump(strict_policy, f)
        d_en = policy.check(0.01, WHITELIST_ADDR, "reason", "native")
        monkeypatch.setenv("WAFA_LANG", "zh")
        i18n.reset_cache()
        d_zh = policy.check(0.01, WHITELIST_ADDR, "reason", "native")
        assert d_en.code == d_zh.code == "kill_switch"
        assert d_en.reason != d_zh.reason

    def test_allowed_code_is_ok_in_both_languages(self, strict_policy, monkeypatch):
        d_en = policy.check(0.01, WHITELIST_ADDR, "r", "native")
        assert d_en.allowed and d_en.code == "ok"

        monkeypatch.setenv("WAFA_LANG", "zh")
        i18n.reset_cache()
        d_zh = policy.check(0.01, WHITELIST_ADDR, "r", "native")
        assert d_zh.allowed and d_zh.code == "ok"
        assert d_zh.reason == "通过"


class TestDecisionObject:
    def test_decision_bool_true(self, strict_policy):
        d = policy.check(0.01, WHITELIST_ADDR, "r", "native")
        assert bool(d) is True

    def test_decision_bool_false(self, strict_policy):
        d = policy.check(50, WHITELIST_ADDR, "r", "native")  # over per-tx
        assert bool(d) is False


# ---------------------------------------------------------------------------
# Policy config loading — load_policy moved from store into policy
# ---------------------------------------------------------------------------

class TestLoadPolicy:
    def test_load_policy_exists(self, tmp_wafa_home):
        pol = policy.load_policy()
        # the policy copied by init contains limits/safety keys
        assert "limits" in pol
        assert "safety" in pol

    def test_load_policy_missing_returns_relaxed(self, tmp_path, monkeypatch):
        # with no policy.yaml, return the relaxed fallback (non-blocking)
        monkeypatch.setenv("WAFA_HOME", str(tmp_path / "empty"))
        pol = policy.load_policy()
        assert pol["kill_switch"] is False
        assert pol["whitelist"]["enabled"] is False


# ---------------------------------------------------------------------------
# Counter state — policy owns the daily cumulative and rate window, persisted via
# store's KV. Tests go through policy's public interface (record_outcome /
# get_daily_spent / count_tx_in_window) and never touch internal structures.
# ---------------------------------------------------------------------------

class TestPolicyState:
    def test_record_outcome_accumulates(self, fresh_state):
        policy.record_outcome(0.1, "native")
        policy.record_outcome(0.2, "native")
        assert policy.get_daily_spent("native") == pytest.approx(0.3)

    def test_record_outcome_separate_kinds(self, fresh_state):
        policy.record_outcome(1.0, "native")
        policy.record_outcome(5.0, "token")
        assert policy.get_daily_spent("native") == pytest.approx(1.0)
        assert policy.get_daily_spent("token") == pytest.approx(5.0)

    def test_record_outcome_rounding(self, fresh_state):
        # float accumulation should keep 8 decimal places of precision
        policy.record_outcome(0.33333333, "native")
        assert policy.get_daily_spent("native") == pytest.approx(0.33333333, abs=1e-8)

    def test_record_outcome_appends_timestamp(self, fresh_state):
        policy.record_outcome(0.01, "native")
        policy.record_outcome(0.01, "native")
        # two successful sends -> two timestamps, both inside the last-60s window
        assert policy.count_tx_in_window(60) == 2

    def test_count_tx_in_window(self, fresh_state):
        for _ in range(3):
            policy.record_outcome(0.01, "native")
        assert policy.count_tx_in_window(60) == 3

    def test_count_tx_in_window_excludes_old(self, fresh_state):
        # inject a timestamp from 2 hours ago directly (record_outcome only ever
        # records time.time(), so old data cannot be produced through it; this
        # tests read filtering with a precondition built via store's KV)
        import time
        store.save_state({
            "tx_timestamps": [time.time() - 7200, time.time(), time.time()]
        })
        # only 2 transfers fall within the last 60 seconds
        assert policy.count_tx_in_window(60) == 2
