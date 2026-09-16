"""
wafa.py CLI tests — argument parsing, subcommand dispatch, import rejecting a
positional argument, help output.

Note: commands that read a password (real execution of create/import/send) rely
on getpass, which blocks on a non-TTY. This file therefore only tests argparse
behavior and paths that do not trigger getpass. Password-related behavior is
verified in test_wallet.py by calling the functions directly.
"""
from __future__ import annotations

import pytest

# wafa.py is not a package, so import it directly as a module
import importlib.util
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

# Load the wafa.py module
_spec = importlib.util.spec_from_file_location("wafa_cli", _SCRIPTS / "wafa.py")
wafa_cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wafa_cli)


class TestArgparse:
    def test_no_command_prints_help(self, capsys):
        with pytest.raises(SystemExit):
            wafa_cli.build_parser().parse_args([])

    def test_init_command_parsed(self):
        args = wafa_cli.build_parser().parse_args(["init"])
        assert args.command == "init"

    def test_create_with_label(self):
        args = wafa_cli.build_parser().parse_args(["create", "--label", "foo"])
        assert args.command == "create"
        assert args.label == "foo"

    def test_import_no_positional_key(self, capsys):
        """import must not accept a positional private key (key security hardening)"""
        with pytest.raises(SystemExit):
            wafa_cli.build_parser().parse_args(["import", "0xdeadbeef"])

    def test_import_with_label_only(self):
        """import only accepts --label; the private key is read from stdin"""
        args = wafa_cli.build_parser().parse_args(["import", "--label", "x"])
        assert args.command == "import"
        assert args.label == "x"
        # there must be no private_key attribute
        assert not hasattr(args, "private_key")

    def test_list_command(self):
        args = wafa_cli.build_parser().parse_args(["list"])
        assert args.command == "list"

    def test_balance_default(self):
        args = wafa_cli.build_parser().parse_args(["balance"])
        assert args.command == "balance"

    def test_balance_with_token(self):
        args = wafa_cli.build_parser().parse_args(["balance", "--token", "usdc"])
        assert args.token == "usdc"

    def test_send_required_args(self):
        args = wafa_cli.build_parser().parse_args([
            "send", "0x" + "11" * 20, "0.5", "--reason", "test"
        ])
        assert args.command == "send"
        assert args.to == "0x" + "11" * 20
        assert args.amount == "0.5"
        assert args.reason == "test"

    def test_send_missing_to_raises(self, capsys):
        with pytest.raises(SystemExit):
            wafa_cli.build_parser().parse_args(["send"])

    def test_policy_command(self):
        args = wafa_cli.build_parser().parse_args(["policy", "show"])
        assert args.command == "policy"

    def test_history_with_limit(self):
        args = wafa_cli.build_parser().parse_args(["history", "--limit", "5"])
        assert args.limit == 5

    def test_all_subcommands_exist(self):
        """All 10 subcommands parse"""
        # minimum arguments required by each command
        cmd_args = {
            "init": ["init"],
            "setup": ["setup", "--skip-wallet"],
            "create": ["create", "--label", "x"],
            "import": ["import", "--label", "x"],
            "list": ["list"],
            "balance": ["balance"],
            "send": ["send", "0x" + "11" * 20, "1", "--reason", "r"],
            "policy": ["policy", "show"],
            "history": ["history"],
            "audit": ["audit", "verify"],
        }
        for cmd, argv in cmd_args.items():
            args = wafa_cli.build_parser().parse_args(argv)
            assert args.command == cmd


class TestDispatch:
    def test_dispatch_table_complete(self):
        """_DISPATCH must cover all 10 commands"""
        expected = {
            "init", "setup", "create", "import", "list",
            "balance", "send", "policy", "history", "audit",
        }
        assert set(wafa_cli._DISPATCH.keys()) == expected


class TestInitViaCLI:
    def test_cmd_init_returns_zero(self, tmp_wafa_home):
        """cmd_init should succeed when run again in an initialized environment"""
        import argparse
        args = argparse.Namespace(command="init")
        rc = wafa_cli.cmd_init(args)
        assert rc == 0


class TestListViaCLI:
    def test_cmd_list_empty(self, tmp_wafa_home, capsys):
        import argparse
        args = argparse.Namespace(command="list")
        rc = wafa_cli.cmd_list(args)
        assert rc == 0
        out = capsys.readouterr().out
        assert "none" in out  # empty-list message

    def test_cmd_list_with_wallet(self, tmp_wafa_home, capsys):
        import wallet
        info = wallet.create_wallet("TestP@ssw0rd!", "cli-test")
        import argparse
        args = argparse.Namespace(command="list")
        rc = wafa_cli.cmd_list(args)
        assert rc == 0
        out = capsys.readouterr().out
        # Address comparison is case-insensitive (keystore filename is lowercase,
        # Account.address is checksum-cased)
        assert info.address.lower() in out.lower()


class TestPolicyViaCLI:
    def test_cmd_policy_show(self, tmp_wafa_home, capsys):
        import argparse
        args = argparse.Namespace(command="policy", show="show")
        rc = wafa_cli.cmd_policy(args)
        assert rc == 0
        out = capsys.readouterr().out
        # policy-related fields should be displayed
        assert "limit" in out or "rate" in out


class TestHistoryViaCLI:
    def test_cmd_history_empty(self, tmp_wafa_home, capsys):
        import argparse
        args = argparse.Namespace(command="history", limit=10)
        rc = wafa_cli.cmd_history(args)
        assert rc == 0
        out = capsys.readouterr().out
        assert "no records" in out

    def test_cmd_history_shows_entries(self, tmp_wafa_home, capsys):
        import store
        store.append_audit("test_action", foo="bar")
        import argparse
        args = argparse.Namespace(command="history", limit=10)
        rc = wafa_cli.cmd_history(args)
        assert rc == 0
        out = capsys.readouterr().out
        assert "test_action" in out


# ---------------------------------------------------------------------------
# setup wizard (stdin is not a TTY under pytest, so the non-interactive path runs)
# ---------------------------------------------------------------------------

def _setup_args(**kw):
    import argparse
    defaults = {
        "command": "setup", "network": None, "preset": None,
        "skip_wallet": True, "lang": None,
    }
    defaults.update(kw)
    return argparse.Namespace(**defaults)


class TestSetupWizard:
    def test_noninteractive_with_flags(self, tmp_wafa_home, capsys):
        """--network + --preset: writes default_chain and the policy preset"""
        import store
        rc = wafa_cli.cmd_setup(_setup_args(network="base-sepolia", preset="conservative"))
        assert rc == 0
        cfg = store.load_config()
        assert cfg["default_chain"] == "base-sepolia"
        import yaml
        pol = yaml.safe_load(store.policy_path().read_text(encoding="utf-8"))
        assert pol["limits"]["max_per_tx_native"] == 0.005
        out = capsys.readouterr().out
        assert "base-sepolia" in out and "conservative" in out

    def test_noninteractive_defaults_preserve_existing_policy(self, tmp_wafa_home, capsys):
        """Non-interactive with no --preset: an existing policy.yaml is not overwritten"""
        import store
        marker = "# my-custom-policy\nkill_switch: false\n"
        store.policy_path().write_text(marker, encoding="utf-8")
        rc = wafa_cli.cmd_setup(_setup_args())  # no preset
        assert rc == 0
        assert "my-custom-policy" in store.policy_path().read_text(encoding="utf-8")
        # but default_chain is still set to the safe default (base-sepolia)
        assert store.load_config()["default_chain"] == "base-sepolia"

    def test_noninteractive_explicit_preset_overwrites(self, tmp_wafa_home):
        """An explicit --preset expresses clear intent and overwrites the old policy"""
        import store
        store.policy_path().write_text("kill_switch: true\n", encoding="utf-8")
        rc = wafa_cli.cmd_setup(_setup_args(preset="balanced"))
        assert rc == 0
        import yaml
        pol = yaml.safe_load(store.policy_path().read_text(encoding="utf-8"))
        assert pol["kill_switch"] is False

    def test_unknown_network_rejected(self, tmp_wafa_home, capsys):
        rc = wafa_cli.cmd_setup(_setup_args(network="nope-chain"))
        assert rc == 1
        assert "unknown network" in capsys.readouterr().err

    @pytest.mark.parametrize("preset_name", ["conservative", "balanced", "relaxed"])
    def test_written_preset_rejects_over_limit(self, tmp_wafa_home, preset_name):
        """Presets written by the wizard must be genuinely enforced by the policy engine (wizard -> engine end to end)"""
        import store
        import policy as policy_mod
        rc = wafa_cli.cmd_setup(_setup_args(network="base", preset=preset_name))
        assert rc == 0
        pol = policy_mod.load_policy()
        if preset_name == "conservative":
            cap = pol["limits"]["max_per_tx_native"]
            d = policy_mod.check(cap + 1, "0x" + "22" * 20, "test", "native")
            assert not d.allowed
        elif preset_name == "balanced":
            cap = pol["limits"]["max_per_tx_native"]
            d = policy_mod.check(cap + 1, "0x" + "22" * 20, "test", "native")
            assert not d.allowed
        else:  # relaxed has no amount limits, but rate limits still apply
            assert "max_tx_per_hour" in pol["rate_limit"]

    def test_setup_parser_flags(self):
        """argparse layer: setup accepts --network/--preset/--skip-wallet"""
        args = wafa_cli.build_parser().parse_args(
            ["setup", "--network", "base", "--preset", "balanced", "--skip-wallet"]
        )
        assert args.command == "setup"
        assert args.network == "base"
        assert args.preset == "balanced"
        assert args.skip_wallet is True

    def test_setup_parser_rejects_bad_preset(self, capsys):
        with pytest.raises(SystemExit):
            wafa_cli.build_parser().parse_args(["setup", "--preset", "yolo"])


class TestWizardChoosers:
    """Input parsing of the interactive choosers (_ask is monkeypatched, no TTY needed)"""

    def test_choose_network_by_number(self, monkeypatch):
        answers = iter(["3"])
        monkeypatch.setattr(wafa_cli, "_ask", lambda p: next(answers))
        assert wafa_cli._wizard_choose_network(["base", "ethereum", "base-sepolia"]) == "base-sepolia"

    def test_choose_network_by_name_then_default(self, monkeypatch):
        answers = iter(["bad-input", "polygon", ""])
        monkeypatch.setattr(wafa_cli, "_ask", lambda p: next(answers))
        assert wafa_cli._wizard_choose_network(["base", "polygon"]) == "polygon"
        # pressing Enter -> safe default base-sepolia (when it is in the list)
        assert wafa_cli._wizard_choose_network(["base", "base-sepolia"]) == "base-sepolia"

    def test_choose_network_cancel_returns_none(self, monkeypatch):
        monkeypatch.setattr(wafa_cli, "_ask", lambda p: None)  # EOF
        assert wafa_cli._wizard_choose_network(["base"]) is None

    def test_choose_preset_variants(self, monkeypatch):
        answers = iter(["2", "relaxed", "garbage", "3"])
        monkeypatch.setattr(wafa_cli, "_ask", lambda p: next(answers))
        assert wafa_cli._wizard_choose_preset() == "balanced"
        assert wafa_cli._wizard_choose_preset() == "relaxed"
        assert wafa_cli._wizard_choose_preset() == "relaxed"  # accepts 3 after skipping garbage

    def test_choose_preset_default_is_conservative(self, monkeypatch):
        monkeypatch.setattr(wafa_cli, "_ask", lambda p: "")
        assert wafa_cli._wizard_choose_preset() == "conservative"

    def test_is_testnet_heuristic(self):
        assert wafa_cli._is_testnet("base-sepolia")
        assert wafa_cli._is_testnet("sepolia")
        assert not wafa_cli._is_testnet("base")
        assert not wafa_cli._is_testnet("ethereum")


# ---------------------------------------------------------------------------
# audit verify — CLI exposure of the audit hash-chain check
# ---------------------------------------------------------------------------

class TestAuditVerify:
    def test_verify_empty_log_ok(self, tmp_wafa_home, capsys):
        import argparse
        args = argparse.Namespace(command="audit", audit_command="verify")
        rc = wafa_cli.cmd_audit(args)
        assert rc == 0
        assert "intact" in capsys.readouterr().out

    def test_verify_intact_log_ok(self, tmp_wafa_home, capsys):
        import store
        store.append_audit("send_ok", amount=0.01)
        store.append_audit("send_declined", reason="limit")
        import argparse
        args = argparse.Namespace(command="audit", audit_command="verify")
        rc = wafa_cli.cmd_audit(args)
        assert rc == 0

    def test_verify_tampered_log_fails(self, tmp_wafa_home, capsys):
        import json
        import store
        store.append_audit("send_ok", amount=0.01)
        p = store.audit_path()
        lines = p.read_text(encoding="utf-8").splitlines()
        rec = json.loads(lines[0])
        rec["amount"] = 999.0  # tamper with the amount afterwards
        lines[0] = json.dumps(rec, ensure_ascii=False)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        import argparse
        args = argparse.Namespace(command="audit", audit_command="verify")
        rc = wafa_cli.cmd_audit(args)
        assert rc == 1
        captured = capsys.readouterr()
        assert "verification failed" in captured.err or "tampered" in captured.err

    def test_audit_without_subcommand_usage_error(self, tmp_wafa_home, capsys):
        import argparse
        args = argparse.Namespace(command="audit", audit_command=None)
        rc = wafa_cli.cmd_audit(args)
        assert rc == 2
        assert "usage" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# send_declined audit record — the persisted reason is the language-stable
# code, never the localized display text
# ---------------------------------------------------------------------------

class TestSendDeclinedAudit:
    """A policy rejection is persisted with a language-independent reason code,
    while the terminal keeps the localized message."""

    def _declined_send(self, monkeypatch, capsys):
        """Run cmd_send offline against the strict policy; return its audit record."""
        import argparse
        import chain
        import store

        # never dial an RPC: connect() is the first network step
        monkeypatch.setattr(
            chain, "connect",
            lambda chain_name=None: (object(), {"native_symbol": "ETH"}),
        )
        args = argparse.Namespace(
            command="send",
            address="0x" + "11" * 20,
            to="0x" + "22" * 20,
            amount="50",          # strict policy caps native per-tx at 0.05
            token=None,
            chain="base",
            reason="test",
        )
        rc = wafa_cli.cmd_send(args)
        assert rc == 1
        records = [r for r in store.read_audit(10) if r["action"] == "send_declined"]
        assert len(records) == 1
        return records[0], capsys.readouterr()

    def test_declined_audit_uses_stable_code(self, strict_policy, monkeypatch, capsys):
        record, captured = self._declined_send(monkeypatch, capsys)
        assert record["reason"] == "per_tx"           # stable code, not "per-transaction..."
        assert record["limit_type"] == "per_tx"       # machine params merged in
        assert record["cap"] == 0.05
        assert record["amount"] == 50.0
        assert record["kind"] == "native"
        # the terminal output keeps the localized human text
        assert "per-transaction limit exceeded" in captured.err

    def test_declined_audit_reason_is_identical_under_zh(self, strict_policy, monkeypatch, capsys):
        """Under WAFA_LANG=zh the persisted reason is still the English code."""
        import i18n
        monkeypatch.setenv("WAFA_LANG", "zh")
        i18n.reset_cache()

        record, captured = self._declined_send(monkeypatch, capsys)
        assert record["reason"] == "per_tx"
        assert record["limit_type"] == "per_tx"
        # the user-facing message did switch language
        assert "超过单笔限额" in captured.err
