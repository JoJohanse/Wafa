"""
store.py tests — path management, config read/write, state tracking, audit log,
initialization.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import store


# ---------------------------------------------------------------------------
# Path management
# ---------------------------------------------------------------------------

class TestPaths:
    def test_wafa_home_uses_env(self, tmp_wafa_home):
        # wafa_home() should point at the monkeypatched temporary directory
        assert store.wafa_home() == tmp_wafa_home

    def test_wafa_home_creates_dir(self, tmp_path, monkeypatch):
        # point at a not-yet-existing subdirectory; wafa_home should create it
        target = tmp_path / "deep" / "wafa"
        monkeypatch.setenv("WAFA_HOME", str(target))
        assert store.wafa_home() == target
        assert target.exists()

    def test_keystores_dir_exists(self, tmp_wafa_home):
        d = store.keystores_dir()
        assert d.exists()
        assert d.is_dir()

    def test_config_and_policy_paths_under_home(self, tmp_wafa_home):
        assert store.config_path().parent == tmp_wafa_home
        assert store.policy_path().parent == tmp_wafa_home

    def test_template_path_valid(self):
        for kind in ("config", "policy"):
            p = store.template_path(kind)
            assert p.exists(), f"template {kind} does not exist"

    def test_template_path_invalid_kind(self):
        with pytest.raises(KeyError):
            store.template_path("nonexistent")


# ---------------------------------------------------------------------------
# Config read/write
# ---------------------------------------------------------------------------

class TestConfig:
    def test_load_config_default(self, tmp_wafa_home):
        # init already copied config.yaml; loading should include the default chain
        cfg = store.load_config()
        assert "chains" in cfg
        assert "base" in cfg["chains"]

    def test_load_config_missing_file_returns_builtin(self, tmp_path, monkeypatch):
        # with no config.yaml, return the built-in defaults (no crash)
        monkeypatch.setenv("WAFA_HOME", str(tmp_path / "empty"))
        cfg = store.load_config()
        assert "chains" in cfg
        assert "default_chain" in cfg

    def test_get_chain_config_known(self, tmp_wafa_home):
        cfg = store.load_config()
        cc = store.get_chain_config(cfg, "base")
        assert cc["chain_id"] == 8453
        assert "rpc_url" in cc

    def test_get_chain_config_unknown_raises(self, tmp_wafa_home):
        cfg = store.load_config()
        with pytest.raises(ValueError, match="not defined in the chains section"):
            store.get_chain_config(cfg, "nonexistent")

    def test_get_chain_config_default(self, tmp_wafa_home):
        cfg = store.load_config()
        # chain=None uses default_chain
        cc = store.get_chain_config(cfg, None)
        default = cfg.get("default_chain", "base")
        assert "chain_id" in cc
        assert cc["chain_id"] == cfg["chains"][default]["chain_id"]


# ---------------------------------------------------------------------------
# rpc_url environment variable expansion — a private RPC's API key never lands in
# the config file
# ---------------------------------------------------------------------------

class TestRpcEnvExpansion:
    def test_env_var_expanded(self, tmp_wafa_home, monkeypatch):
        monkeypatch.setenv("WAFA_TEST_RPC_KEY", "s3cret-key")
        cfg = {
            "chains": {
                "base": {
                    "chain_id": 8453,
                    "rpc_url": "https://base.g.alchemy.com/v2/${WAFA_TEST_RPC_KEY}",
                }
            }
        }
        cc = store.get_chain_config(cfg, "base")
        assert cc["rpc_url"] == "https://base.g.alchemy.com/v2/s3cret-key"

    def test_unset_env_var_raises(self, tmp_wafa_home, monkeypatch):
        monkeypatch.delenv("WAFA_TEST_MISSING_KEY", raising=False)
        cfg = {
            "chains": {
                "base": {
                    "chain_id": 8453,
                    "rpc_url": "https://base.g.alchemy.com/v2/${WAFA_TEST_MISSING_KEY}",
                }
            }
        }
        with pytest.raises(ValueError, match="WAFA_TEST_MISSING_KEY"):
            store.get_chain_config(cfg, "base")

    def test_plain_url_untouched(self, tmp_wafa_home):
        cfg = {
            "chains": {
                "base": {"chain_id": 8453, "rpc_url": "https://mainnet.base.org"}
            }
        }
        cc = store.get_chain_config(cfg, "base")
        assert cc["rpc_url"] == "https://mainnet.base.org"

    def test_expand_helper_multiple_vars(self, monkeypatch):
        monkeypatch.setenv("K1", "a")
        monkeypatch.setenv("K2", "b")
        assert store.expand_env_placeholders("${K1}/${K2}") == "a/b"


# ---------------------------------------------------------------------------
# set_default_chain — line-level replace, preserving comments and other config
# ---------------------------------------------------------------------------

class TestSetDefaultChain:
    def test_updates_value_preserves_comments(self, tmp_wafa_home):
        text = (
            "# top comment\n"
            "default_chain: base\n"
            "\n"
            "chains:  # chain list comment\n"
            "  base:\n"
            "    chain_id: 8453\n"
            "  base-sepolia:\n"
            "    chain_id: 84532\n"
        )
        store.save_yaml_atomic(store.config_path(), text)
        store.set_default_chain("base-sepolia")
        new_text = store.config_path().read_text(encoding="utf-8")
        assert "default_chain: base-sepolia" in new_text
        assert "# top comment" in new_text
        assert "# chain list comment" in new_text
        assert "chain_id: 8453" in new_text
        # reloading should reflect the change
        assert store.load_config()["default_chain"] == "base-sepolia"

    def test_inserts_when_missing(self, tmp_wafa_home):
        store.save_yaml_atomic(store.config_path(), "chains: {}\n")
        store.set_default_chain("base")
        assert "default_chain: base" in store.config_path().read_text(encoding="utf-8")

    def test_missing_config_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv("WAFA_HOME", str(tmp_path / "empty"))
        with pytest.raises(FileNotFoundError):
            store.set_default_chain("base")


# ---------------------------------------------------------------------------
# Sensitive file permissions — 600, owner read/write only (Unix; Windows chmod
# semantics are limited, so skipped)
# ---------------------------------------------------------------------------

import sys as _sys


@pytest.mark.skipif(
    _sys.platform == "win32",
    reason="Windows has no POSIX permission bits; chmod only toggles the read-only flag",
)
class TestSensitiveFilePermissions:
    def _assert_600(self, path: Path):
        mode = path.stat().st_mode & 0o777
        assert mode == 0o600, f"{path} has mode {oct(mode)}, expected 600"

    def test_state_file_600(self, tmp_wafa_home):
        store.save_state({"daily": {}})
        self._assert_600(store.state_path())

    def test_config_and_policy_600_after_init(self, tmp_wafa_home):
        # tmp_wafa_home is already initialized; run init again to ensure existing
        # files are tightened too
        store.init_home()
        self._assert_600(store.config_path())
        self._assert_600(store.policy_path())


# ---------------------------------------------------------------------------
# Generic KV state — store only provides atomic read/write and is unaware of
# counter semantics (daily cumulative / rate window tests live in
# test_policy.py::TestPolicyState)
# ---------------------------------------------------------------------------

class TestStateKV:
    def test_load_state_empty(self, tmp_wafa_home):
        store.save_state({})
        assert store.load_state() == {}

    def test_save_load_roundtrip(self, tmp_wafa_home):
        store.save_state({"daily": {"x": 1}, "tx_timestamps": [1.0, 2.0]})
        assert store.load_state() == {"daily": {"x": 1}, "tx_timestamps": [1.0, 2.0]}

    def test_load_state_missing_file(self, tmp_path, monkeypatch):
        # with no state.json, return an empty dict without crashing
        monkeypatch.setenv("WAFA_HOME", str(tmp_path / "empty"))
        assert store.load_state() == {}


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------

class TestAudit:
    def test_append_and_read(self, tmp_wafa_home):
        store.append_audit("test_action", key="value", num=42)
        records = store.read_audit(10)
        assert len(records) == 1
        assert records[0]["action"] == "test_action"
        assert records[0]["key"] == "value"
        assert records[0]["num"] == 42
        assert "ts" in records[0]

    def test_read_audit_empty(self, tmp_wafa_home):
        assert store.read_audit(10) == []

    def test_read_audit_limit(self, tmp_wafa_home):
        for i in range(5):
            store.append_audit("act", i=i)
        records = store.read_audit(2)
        assert len(records) == 2
        # takes the most recent 2 (i.e. i=3,4)
        assert records[-1]["i"] == 4

    def test_read_audit_skips_malformed(self, tmp_wafa_home):
        # write one normal line plus one corrupted line
        store.append_audit("good")
        with open(store.audit_path(), "a", encoding="utf-8") as f:
            f.write("not a json line\n")
        records = store.read_audit(10)
        assert len(records) == 1
        assert records[0]["action"] == "good"


class TestAuditHashChain:
    """Audit log hash chain: prevents in-place tampering/deletion/insertion."""

    def test_chain_intact_after_normal_appends(self, tmp_wafa_home):
        """With consecutive normal appends, the chain should stay intact"""
        for i in range(5):
            store.append_audit("act", i=i)
        ok, bad_idx, reason = store.verify_audit_chain()
        assert ok, f"should be intact, but reported: {reason}"
        assert bad_idx is None

    def test_first_record_prev_hash_is_genesis(self, tmp_wafa_home):
        """The first record's prev_hash must be the 'genesis' placeholder"""
        store.append_audit("first")
        records = store.read_audit(10)
        assert records[0]["prev_hash"] == "genesis"

    def test_records_linked_by_hash(self, tmp_wafa_home):
        """Record N's prev_hash == record N-1's hash"""
        store.append_audit("a")
        store.append_audit("b")
        store.append_audit("c")
        records = store.read_audit(10)
        assert records[1]["prev_hash"] == records[0]["hash"]
        assert records[2]["prev_hash"] == records[1]["hash"]

    def test_detect_tampered_content(self, tmp_wafa_home):
        """Changing a line's content (leaving the hash) -> hash mismatches content, reported as tampered"""
        store.append_audit("a", amount=1)
        store.append_audit("b", amount=2)
        # tamper with the first line: change amount but keep the old hash
        p = store.audit_path()
        lines = p.read_text(encoding="utf-8").splitlines()
        rec = json.loads(lines[0])
        rec["amount"] = 999  # tamper
        lines[0] = json.dumps(rec, ensure_ascii=False)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ok, bad_idx, reason = store.verify_audit_chain()
        assert not ok
        assert bad_idx == 0
        assert "tampered" in reason

    def test_detect_deleted_middle_record(self, tmp_wafa_home):
        """Deleting a middle line -> line N's prev_hash breaks the chain"""
        for i in range(4):
            store.append_audit("act", i=i)
        p = store.audit_path()
        lines = p.read_text(encoding="utf-8").splitlines()
        # delete line 1 (index 1), leaving 0,2,3
        del lines[1]
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        ok, bad_idx, reason = store.verify_audit_chain()
        assert not ok
        assert bad_idx is not None
        assert "prev_hash chain broken" in reason

    def test_detect_inserted_record(self, tmp_wafa_home):
        """Inserting a forged line -> broken chain"""
        store.append_audit("real")
        p = store.audit_path()
        # insert a forged record at the very front (its prev_hash matches nothing
        # beyond genesis)
        fake = json.dumps({"ts": "fake", "action": "evil", "prev_hash": "genesis", "hash": "deadbeef"}, ensure_ascii=False)
        original = p.read_text(encoding="utf-8")
        p.write_text(fake + "\n" + original, encoding="utf-8")
        ok, bad_idx, reason = store.verify_audit_chain()
        assert not ok
        # the forged line's hash mismatches its content (or the later real line's
        # prev_hash breaks the chain)
        assert bad_idx is not None

    def test_empty_log_is_intact(self, tmp_wafa_home):
        """An empty log counts as intact"""
        ok, bad_idx, _ = store.verify_audit_chain()
        assert ok

    def test_hash_deterministic(self, tmp_wafa_home):
        """Identical content should produce the same hash (stable across processes)"""
        store.append_audit("same", x=1)
        records = store.read_audit(1)
        h1 = records[0]["hash"]
        # recompute
        recomputed = store._entry_hash({k: v for k, v in records[0].items()})
        assert h1 == recomputed


# ---------------------------------------------------------------------------
# Initialization
# ---------------------------------------------------------------------------

class TestInit:
    def test_init_creates_config_and_policy(self, tmp_path, monkeypatch):
        monkeypatch.setenv("WAFA_HOME", str(tmp_path / "fresh"))
        results = store.init_home()
        assert store.config_path().exists()
        assert store.policy_path().exists()
        assert any("created:" in r for r in results)

    def test_init_idempotent(self, tmp_wafa_home):
        # a second init should skip files that already exist
        results = store.init_home()
        assert any("already exists" in r for r in results)
