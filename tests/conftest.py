"""
Wafa shared test fixtures.

Core rule: every test uses an isolated temporary WAFA_HOME and never touches the
user's real ~/.wafa. All tests isolate state by monkeypatching the WAFA_HOME
environment variable.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Pin the whole suite to English: the WAFA_LANG env var outranks config.yaml in
# i18n.resolve_language(), so a dev machine whose ~/.wafa/config.yaml says
# `language: zh` cannot make the English assertions flake. Tests that exercise
# zh behavior monkeypatch WAFA_LANG; config-file-resolution tests delenv it.
os.environ["WAFA_LANG"] = "en"

# Add scripts/ to sys.path so tests can import the modules directly.
_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))


# A strong password that passes the strength check, reused across tests.
STRONG_PW = "TestP@ssw0rd!"


@pytest.fixture(autouse=True)
def _reset_i18n_state():
    """Never let one test leak a language override / stale cache into another.

    i18n keeps process-global state (an explicit set_language() override and a
    config.yaml lookup cache). Without this, a test that calls
    i18n.set_language("zh") or edits config.yaml could change the language of
    every test that runs after it. Clearing before and after each test keeps
    language resolution deterministic regardless of test order.
    """
    import i18n

    i18n.set_language(None)
    i18n.reset_cache()
    yield
    i18n.set_language(None)
    i18n.reset_cache()


@pytest.fixture
def tmp_wafa_home(tmp_path, monkeypatch):
    """
    Create an isolated WAFA_HOME (temporary directory) for each test and
    initialize it. pytest cleans up tmp_path afterwards.
    """
    home = tmp_path / "wafa_home"
    home.mkdir()
    monkeypatch.setenv("WAFA_HOME", str(home))

    # Import lazily so monkeypatch takes effect first.
    import store
    store.init_home()

    return home


@pytest.fixture
def fresh_state(tmp_wafa_home):
    """Provide an initialized, isolated environment with empty state."""
    import store
    store.save_state({})
    return tmp_wafa_home


@pytest.fixture
def strict_policy(tmp_wafa_home):
    """Write a strict-limit policy for the policy tests."""
    import yaml
    import store

    policy = {
        "limits": {
            "max_per_tx_native": 0.05,
            "daily_limit_native": 0.5,
            "max_per_tx_token": 10,
            "daily_limit_token": 100,
        },
        "rate_limit": {"max_tx_per_minute": 5, "max_tx_per_hour": 50},
        "whitelist": {
            "enabled": True,
            "addresses": ["0x" + "11" * 20],
        },
        "safety": {"require_reason": True, "allowed_purposes": []},
        "kill_switch": False,
    }
    with open(store.policy_path(), "w", encoding="utf-8") as f:
        yaml.dump(policy, f)
    store.save_state({})
    return policy


# Test address: a valid address inside the whitelist
WHITELIST_ADDR = "0x" + "11" * 20
# Test address: an address outside the whitelist
OTHER_ADDR = "0x" + "22" * 20
