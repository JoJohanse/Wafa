"""
wafa.py CLI 测试 —— 参数解析、子命令分发、import 不接受位置参数、help 输出。

注: 涉及密码输入的命令(create/import/send 的真实执行)依赖 getpass,
   在非 TTY 下会阻塞, 故本文件只测 argparse 行为与不触发 getpass 的路径。
   密码相关的功能已在 test_wallet.py 通过直接调用验证。
"""
from __future__ import annotations

import pytest

# wafa.py 不是包, 直接作为模块导入
import importlib.util
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

# 加载 wafa.py 模块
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
        """import 不应接受位置参数私钥(安全加固后的关键行为)"""
        with pytest.raises(SystemExit):
            wafa_cli.build_parser().parse_args(["import", "0xdeadbeef"])

    def test_import_with_label_only(self):
        """import 仅接受 --label, 私钥从 stdin 读"""
        args = wafa_cli.build_parser().parse_args(["import", "--label", "x"])
        assert args.command == "import"
        assert args.label == "x"
        # 不应有 private_key 属性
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
        """10 个子命令全部可解析"""
        # 每个命令所需的最小参数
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
        """_DISPATCH 应覆盖全部 10 个命令"""
        expected = {
            "init", "setup", "create", "import", "list",
            "balance", "send", "policy", "history", "audit",
        }
        assert set(wafa_cli._DISPATCH.keys()) == expected


class TestInitViaCLI:
    def test_cmd_init_returns_zero(self, tmp_wafa_home):
        """cmd_init 在已初始化环境再次运行应成功"""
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
        assert "无" in out  # 空列表提示

    def test_cmd_list_with_wallet(self, tmp_wafa_home, capsys):
        import wallet
        info = wallet.create_wallet("TestP@ssw0rd!", "cli-test")
        import argparse
        args = argparse.Namespace(command="list")
        rc = wafa_cli.cmd_list(args)
        assert rc == 0
        out = capsys.readouterr().out
        # 地址大小写不敏感比较(keystore 文件名存小写, Account.address 是 checksum 格式)
        assert info.address.lower() in out.lower()


class TestPolicyViaCLI:
    def test_cmd_policy_show(self, tmp_wafa_home, capsys):
        import argparse
        args = argparse.Namespace(command="policy", show="show")
        rc = wafa_cli.cmd_policy(args)
        assert rc == 0
        out = capsys.readouterr().out
        # 应展示策略相关字段
        assert "限额" in out or "速率" in out


class TestHistoryViaCLI:
    def test_cmd_history_empty(self, tmp_wafa_home, capsys):
        import argparse
        args = argparse.Namespace(command="history", limit=10)
        rc = wafa_cli.cmd_history(args)
        assert rc == 0
        out = capsys.readouterr().out
        assert "无记录" in out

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
# setup 安装配置向导(pytest 下 stdin 非 TTY, 走非交互路径)
# ---------------------------------------------------------------------------

def _setup_args(**kw):
    import argparse
    defaults = {"command": "setup", "network": None, "preset": None, "skip_wallet": True}
    defaults.update(kw)
    return argparse.Namespace(**defaults)


class TestSetupWizard:
    def test_noninteractive_with_flags(self, tmp_wafa_home, capsys):
        """--network + --preset: 写入 default_chain 与策略预设"""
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
        """非交互且未指定 --preset: 已有 policy.yaml 不被覆盖"""
        import store
        marker = "# my-custom-policy\nkill_switch: false\n"
        store.policy_path().write_text(marker, encoding="utf-8")
        rc = wafa_cli.cmd_setup(_setup_args())  # 无 preset
        assert rc == 0
        assert "my-custom-policy" in store.policy_path().read_text(encoding="utf-8")
        # 但 default_chain 仍被设为安全默认(base-sepolia)
        assert store.load_config()["default_chain"] == "base-sepolia"

    def test_noninteractive_explicit_preset_overwrites(self, tmp_wafa_home):
        """显式 --preset 即明确意图, 覆盖旧策略"""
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
        assert "未知网络" in capsys.readouterr().err

    @pytest.mark.parametrize("preset_name", ["conservative", "balanced", "relaxed"])
    def test_written_preset_rejects_over_limit(self, tmp_wafa_home, preset_name):
        """向导写入的预设必须被策略引擎真实执行(向导→引擎端到端)"""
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
        else:  # relaxed 无金额限制, 但速率限制仍在
            assert "max_tx_per_hour" in pol["rate_limit"]

    def test_setup_parser_flags(self):
        """argparse 层: setup 接受 --network/--preset/--skip-wallet"""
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
    """交互选择器的输入解析(_ask 被 monkeypatch, 不依赖 TTY)"""

    def test_choose_network_by_number(self, monkeypatch):
        answers = iter(["3"])
        monkeypatch.setattr(wafa_cli, "_ask", lambda p: next(answers))
        assert wafa_cli._wizard_choose_network(["base", "ethereum", "base-sepolia"]) == "base-sepolia"

    def test_choose_network_by_name_then_default(self, monkeypatch):
        answers = iter(["bad-input", "polygon", ""])
        monkeypatch.setattr(wafa_cli, "_ask", lambda p: next(answers))
        assert wafa_cli._wizard_choose_network(["base", "polygon"]) == "polygon"
        # 回车 → 安全默认 base-sepolia(若在列表中)
        assert wafa_cli._wizard_choose_network(["base", "base-sepolia"]) == "base-sepolia"

    def test_choose_network_cancel_returns_none(self, monkeypatch):
        monkeypatch.setattr(wafa_cli, "_ask", lambda p: None)  # EOF
        assert wafa_cli._wizard_choose_network(["base"]) is None

    def test_choose_preset_variants(self, monkeypatch):
        answers = iter(["2", "relaxed", "garbage", "3"])
        monkeypatch.setattr(wafa_cli, "_ask", lambda p: next(answers))
        assert wafa_cli._wizard_choose_preset() == "balanced"
        assert wafa_cli._wizard_choose_preset() == "relaxed"
        assert wafa_cli._wizard_choose_preset() == "relaxed"  # 跳过 garbage 后接受 3

    def test_choose_preset_default_is_conservative(self, monkeypatch):
        monkeypatch.setattr(wafa_cli, "_ask", lambda p: "")
        assert wafa_cli._wizard_choose_preset() == "conservative"

    def test_is_testnet_heuristic(self):
        assert wafa_cli._is_testnet("base-sepolia")
        assert wafa_cli._is_testnet("sepolia")
        assert not wafa_cli._is_testnet("base")
        assert not wafa_cli._is_testnet("ethereum")


# ---------------------------------------------------------------------------
# audit verify —— 审计哈希链校验的 CLI 暴露
# ---------------------------------------------------------------------------

class TestAuditVerify:
    def test_verify_empty_log_ok(self, tmp_wafa_home, capsys):
        import argparse
        args = argparse.Namespace(command="audit", audit_command="verify")
        rc = wafa_cli.cmd_audit(args)
        assert rc == 0
        assert "完整" in capsys.readouterr().out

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
        rec["amount"] = 999.0  # 事后篡改金额
        lines[0] = json.dumps(rec, ensure_ascii=False)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        import argparse
        args = argparse.Namespace(command="audit", audit_command="verify")
        rc = wafa_cli.cmd_audit(args)
        assert rc == 1
        captured = capsys.readouterr()
        assert "校验失败" in captured.err or "篡改" in captured.err

    def test_audit_without_subcommand_usage_error(self, tmp_wafa_home, capsys):
        import argparse
        args = argparse.Namespace(command="audit", audit_command=None)
        rc = wafa_cli.cmd_audit(args)
        assert rc == 2
        assert "用法" in capsys.readouterr().err
