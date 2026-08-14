#!/usr/bin/env python3
"""
Wafa —— AI Agent 数字钱包 CLI

用法:
    python wafa.py init
    python wafa.py setup                            # 安装配置向导(推荐首次使用)
    python wafa.py setup --network base-sepolia --preset conservative --skip-wallet
    python wafa.py create --label my-wallet
    echo '0xABC...' | python wafa.py import --label imported   # 私钥走 stdin
    python wafa.py list
    python wafa.py balance                       # 查默认钱包
    python wafa.py balance --address 0x...
    python wafa.py balance --token usdc          # 查 ERC-20
    python wafa.py send 0xRecipient 0.01 --reason "api access"
    python wafa.py send 0xRecipient 5 --token usdc --reason "data purchase"
    python wafa.py policy show
    python wafa.py history --limit 20
    python wafa.py audit verify                  # 校验审计日志哈希链完整性

密码与私钥均通过 stdin(getpass) 读取, 绝不作为命令行参数
(防 shell 历史、ps 进程列表、系统日志泄露)。
"""

from __future__ import annotations

import argparse
import getpass
import sys
import traceback
from pathlib import Path

import yaml

# 确保能 import 同目录模块
sys.path.insert(0, str(Path(__file__).resolve().parent))

import chain as chain_mod
import erc20
import policy as policy_mod
import store
import wallet as wallet_mod


# ---------------------------------------------------------------------------
# 输出工具
# ---------------------------------------------------------------------------

def ok(msg: str) -> None:
    print(msg)


def err(msg: str) -> None:
    print(f"❌ {msg}", file=sys.stderr)


def section(title: str) -> None:
    print(f"\n{'─' * 50}")
    print(f"  {title}")
    print(f"{'─' * 50}")


def ask_password(prompt: str = "keystore 密码: ", confirm: bool = False) -> str:
    """安全读取密码; confirm=True 时要求二次确认。"""
    pw = getpass.getpass(prompt)
    if not pw:
        raise ValueError("密码不能为空")
    if confirm:
        pw2 = getpass.getpass("再次输入密码: ")
        if pw != pw2:
            raise ValueError("两次密码不一致")
    return pw


# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    section("初始化 Wafa")
    print(f"数据目录: {store.wafa_home()}")
    results = store.init_home()
    for r in results:
        print(r)
    ok("\n✅ 初始化完成。")
    print("下一步:")
    print("  1. 运行 python wafa.py setup —— 交互式导引: 选网络/设策略/建钱包(推荐)")
    print("  2. 或手动编辑 ~/.wafa/config.yaml 与 ~/.wafa/policy.yaml")
    print("  3. 运行 python wafa.py create 创建第一个钱包")
    return 0


# ---------------------------------------------------------------------------
# 安装配置向导(setup)
# ---------------------------------------------------------------------------

# 策略预设: 金额单位与 policy.yaml 相同(原生币=ETH, 代币=USDC)
_POLICY_PRESETS = {
    "conservative": {
        "limits": {
            "max_per_tx_native": 0.005,
            "daily_limit_native": 0.05,
            "max_per_tx_token": 5,
            "daily_limit_token": 50,
        },
        "rate_limit": {"max_tx_per_minute": 3, "max_tx_per_hour": 10},
        "whitelist": {"enabled": False, "addresses": []},
        "safety": {"require_reason": True, "allowed_purposes": []},
        "kill_switch": False,
        "unlock_throttle": {"max_attempts": 5, "lockout_seconds": 300},
    },
    "balanced": {
        "limits": {
            "max_per_tx_native": 0.05,
            "daily_limit_native": 0.5,
            "max_per_tx_token": 10,
            "daily_limit_token": 100,
        },
        "rate_limit": {"max_tx_per_minute": 5, "max_tx_per_hour": 50},
        "whitelist": {"enabled": False, "addresses": []},
        "safety": {"require_reason": True, "allowed_purposes": []},
        "kill_switch": False,
        "unlock_throttle": {"max_attempts": 5, "lockout_seconds": 300},
    },
    "relaxed": {
        "limits": {},
        "rate_limit": {"max_tx_per_minute": 10, "max_tx_per_hour": 100},
        "whitelist": {"enabled": False, "addresses": []},
        "safety": {"require_reason": False, "allowed_purposes": []},
        "kill_switch": False,
        "unlock_throttle": {"max_attempts": 5, "lockout_seconds": 300},
    },
}

_TESTNET_MARKERS = ("sepolia", "testnet", "test")


def _is_testnet(chain_name: str) -> bool:
    low = chain_name.lower()
    return any(m in low for m in _TESTNET_MARKERS)


def _ask(prompt: str) -> str | None:
    """读一行用户输入; EOF/中断时返回 None(视为取消)。"""
    try:
        return input(prompt)
    except (EOFError, KeyboardInterrupt):
        print()
        return None


def _wizard_choose_network(chains: list[str]) -> str | None:
    """交互选择默认链; 返回链名, 取消返回 None。"""
    print("\n  选择默认网络(余额查询与转账默认使用的链):")
    for i, c in enumerate(chains, 1):
        tag = "(测试网)" if _is_testnet(c) else "(主网)"
        print(f"    {i}. {c} {tag}")
    default = "base-sepolia" if "base-sepolia" in chains else chains[0]
    print("  建议: 首次使用选测试网, 用测试币跑通全流程后再切主网。")
    while True:
        ans = _ask(f"  网络编号或名称 [回车={default}]: ")
        if ans is None:
            return None
        ans = ans.strip()
        if not ans:
            return default
        if ans.isdigit() and 1 <= int(ans) <= len(chains):
            return chains[int(ans) - 1]
        if ans in chains:
            return ans
        print(f"    无效选择: {ans}(请输入 1-{len(chains)} 的编号或链名)")


def _wizard_choose_preset() -> str | None:
    """交互选择策略预设; 返回预设名, 取消返回 None。"""
    print("\n  选择支付策略预设(之后可随时编辑 ~/.wafa/policy.yaml 调整):")
    print("    1. conservative  保守: 单笔≤0.005 ETH / 5 USDC, 日累计≤0.05 ETH / 50 USDC")
    print("    2. balanced      均衡: 单笔≤0.05 ETH / 10 USDC, 日累计≤0.5 ETH / 100 USDC(模板默认)")
    print("    3. relaxed       宽松: 无金额限制, 仅保留速率限制(不推荐用于主网)")
    while True:
        ans = _ask("  预设编号或名称 [回车=1]: ")
        if ans is None:
            return None
        ans = ans.strip().lower()
        if not ans:
            return "conservative"
        name_map = {"1": "conservative", "2": "balanced", "3": "relaxed"}
        name = name_map.get(ans, ans)
        if name in _POLICY_PRESETS:
            return name
        print(f"    无效选择: {ans}(1-3 或 conservative/balanced/relaxed)")


def cmd_setup(args: argparse.Namespace) -> int:
    """安装配置向导: 初始化 → 选网络 → 设策略 → 建钱包。"""
    section("Wafa 安装配置向导")
    interactive = sys.stdin.isatty()
    had_policy = store.policy_path().exists()

    # 1. 初始化目录与配置(幂等: 已存在的文件跳过)
    print(f"数据目录: {store.wafa_home()}")
    for r in store.init_home():
        print(r)

    config = store.load_config()
    chains = list(config.get("chains", {}).keys())
    if not chains:
        err("config.yaml 中没有可用链, 请检查配置")
        return 1

    # 2. 选择默认网络
    network = args.network
    if network is not None and network not in chains:
        err(f"未知网络: {network}。可用: {', '.join(chains)}")
        return 1
    if network is None:
        if interactive:
            network = _wizard_choose_network(chains)
            if network is None:
                err("已取消")
                return 130
        else:
            network = "base-sepolia" if "base-sepolia" in chains else chains[0]
            print(f"\n  (非交互模式: 未指定 --network, 采用安全默认值 {network})")
    store.set_default_chain(network)
    print(f"  ✅ 默认链已设置: {network}")

    # 3. 策略预设
    preset_name = args.preset
    if preset_name is not None:
        write_policy = True
    elif interactive:
        preset_name = _wizard_choose_preset()
        if preset_name is None:
            err("已取消")
            return 130
        write_policy = True
    else:
        # 非交互且未显式指定: 仅在本次全新安装时写入, 不覆盖既有自定义策略
        preset_name = "conservative"
        write_policy = not had_policy
        if not write_policy:
            print("  (检测到已有 policy.yaml, 未指定 --preset, 保留现有策略)")
    if write_policy and had_policy and interactive and args.preset is None:
        ans = _ask("  将覆盖现有 policy.yaml 的自定义限额, 继续? [y/N]: ")
        if ans is None or ans.strip().lower() not in ("y", "yes"):
            print("  已跳过策略写入(保留现有 policy.yaml)")
            write_policy = False
    if write_policy:
        store.save_yaml_atomic(
            store.policy_path(),
            yaml.dump(_POLICY_PRESETS[preset_name], allow_unicode=True, sort_keys=False),
        )
        print(f"  ✅ 策略预设已写入: {preset_name}")

    # 4. 创建钱包(交互模式才提示; 非交互请事后运行 create)
    created_address = None
    if interactive and not args.skip_wallet:
        ans = _ask("\n  现在创建一个新钱包? [y/N]: ")
        if ans is not None and ans.strip().lower() in ("y", "yes"):
            label_ans = _ask("  钱包标签 [回车=main]: ")
            label = (label_ans.strip() if label_ans else "") or "main"
            try:
                pw = ask_password("  为钱包设置密码: ", confirm=True)
                info = wallet_mod.create_wallet(password=pw, label=label)
                created_address = info.address
                print(f"  ✅ 钱包已创建: {info.address} (标签: {label})")
            except ValueError as e:
                err(f"钱包创建失败: {e}(可稍后运行 python wafa.py create 重试)")
        else:
            print("  (跳过; 之后运行 python wafa.py create 创建)")
    elif not interactive:
        print("  (非交互模式: 跳过建钱包; 之后运行 python wafa.py create 创建)")

    # 5. 总结与下一步
    ok("\n✅ 安装配置完成!")
    print(f"  默认链: {network}{'' if not _is_testnet(network) else ' (测试网)'}")
    print(f"  策略预设: {preset_name}" if write_policy else "  策略: 保留原有 policy.yaml")
    if created_address:
        print(f"  钱包地址: {created_address}")
        print("  ⚠️  备份 keystore(~/.wafa/keystores/)并牢记密码; 丢失 = 资金丢失。")
    print("\n  下一步:")
    if _is_testnet(network):
        print("  1. 从水龙头领取测试币(如 Base Sepolia faucet), 再查余额:")
        print("       python wafa.py balance")
    else:
        print("  1. 向钱包地址转入资金, 再查余额:")
        print("       python wafa.py balance")
    print("  2. 小额试转一笔, 跑通 policy → 解锁 → 签名流程:")
    print("       python wafa.py send 0xRecipient 0.001 --reason \"setup test\"")
    print("  3. 查看策略与今日花费: python wafa.py policy show")
    print("  4. 校验审计日志完整性: python wafa.py audit verify")
    return 0


def cmd_create(args: argparse.Namespace) -> int:
    section("创建新钱包")
    pw = ask_password("为钱包设置密码: ", confirm=True)
    try:
        info = wallet_mod.create_wallet(password=pw, label=args.label)
    except ValueError as e:
        err(f"创建失败: {e}")
        return 1
    ok(f"\n✅ 钱包已创建")
    print(f"  地址: {info.address}")
    if args.label:
        print(f"  标签: {args.label}")
    print(f"  链:   {args.chain} (余额查询时使用)")
    print(f"\n  ⚠️  请妥善保管密码。丢失密码 = 丢失资金。")
    print(f"  keystore 位于: {info.keystore_file}")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    section("导入私钥")
    # 安全: 私钥从 stdin 读取(可用管道或交互输入), 绝不作为命令行参数。
    # 命令行参数会进入 shell 历史、进程列表(ps)、系统日志, 风险极高。
    print("  请通过 stdin 提供私钥(粘贴后回车), 或用管道:")
    print("    echo '0xABC...' | python wafa.py import --label foo")
    print("  (私钥不会回显; 用管道时请确认管道另一端可信)")
    print()
    try:
        privkey_input = getpass.getpass("粘贴私钥(0x... 或裸hex, 输入不回显): ")
    except (KeyboardInterrupt, EOFError):
        err("已取消")
        return 1
    if not privkey_input:
        err("未收到私钥")
        return 1
    privkey_buf = bytearray(privkey_input.encode("utf-8"))
    # 立即清掉原始字符串引用(str 不可变, 只能解除引用)
    del privkey_input
    pw = ask_password("为此钱包设置新密码: ", confirm=True)
    try:
        info = wallet_mod.import_wallet(private_key=bytes(privkey_buf), password=pw, label=args.label)
    except ValueError as e:
        err(f"导入失败: {e}")
        return 1
    finally:
        # 无论成败, 清零本地缓冲
        wallet_mod.secure_zero(privkey_buf)
    ok(f"\n✅ 钱包已导入")
    print(f"  地址: {info.address}")
    if args.label:
        print(f"  标签: {args.label}")
    print(f"  ⚠️  私钥已加密存储; 原始私钥请从剪贴板/历史中清除。")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    section("本地钱包列表")
    wallets = wallet_mod.list_wallets()
    if not wallets:
        print("  (无) 运行 `python wafa.py create` 创建第一个钱包。")
        return 0
    for i, w in enumerate(wallets, 1):
        label = f"  [{w.label}]" if w.label else ""
        print(f"  {i}. {w.address}{label}")
    print(f"\n  共 {len(wallets)} 个钱包")
    return 0


def _resolve_address(args_address: str | None) -> str:
    """解析目标地址: 显式 > 默认钱包。"""
    if args_address:
        return args_address
    default = wallet_mod.get_default_address()
    if not default:
        raise ValueError("无本地钱包, 请先运行 `python wafa.py create` 或指定 --address")
    return default


def cmd_balance(args: argparse.Namespace) -> int:
    section("查询余额")
    try:
        address = _resolve_address(args.address)
    except ValueError as e:
        err(str(e))
        return 1

    config = store.load_config()
    chain = args.chain or config.get("default_chain", "base")
    try:
        w3, cc = chain_mod.connect(chain)
    except (ConnectionError, ValueError) as e:
        err(str(e))
        return 1

    print(f"  地址: {address}")
    print(f"  链:   {chain}")

    if args.token:
        try:
            tok = erc20.resolve(w3, config, chain, args.token)
        except ValueError as e:
            err(str(e))
            return 1
        if not tok:
            err(f"未知代币: {args.token} (请在 config.yaml 的 tokens.{chain} 中配置)")
            return 1
        try:
            bal = chain_mod.get_token_balance(w3, address, tok.address, cc)
        except ValueError as e:
            err(str(e))
            return 1
        print(f"\n  💰 {bal.symbol}: {bal.amount}")
        print(f"     合约: {bal.token_address}")
    else:
        bal = chain_mod.get_native_balance(w3, address, cc)
        print(f"\n  💰 {bal.symbol}: {bal.amount}")
    return 0


def cmd_send(args: argparse.Namespace) -> int:
    section("发起转账")

    # 1. 基本校验(地址校验在 send() 内部做, 这里只校验金额)
    try:
        amount = float(args.amount)
        if amount <= 0:
            raise ValueError("金额必须 > 0")
    except ValueError as e:
        err(f"非法金额: {args.amount} ({e})")
        return 1

    # 2. 解析发送方地址
    try:
        from_address = _resolve_address(args.address)
    except ValueError as e:
        err(str(e))
        return 1

    # 3. 连接链(resolve 陌生代币需要查链上 decimals, 所以 connect 在前)
    config = store.load_config()
    chain = args.chain or config.get("default_chain", "base")
    try:
        w3, cc = chain_mod.connect(chain)
    except (ConnectionError, ValueError) as e:
        err(str(e))
        return 1

    # 4. 判定是原生币还是代币, 确定 kind + Token
    token = None
    if args.token:
        try:
            token = erc20.resolve(w3, config, chain, args.token)
        except ValueError as e:
            err(str(e))
            return 1
        if not token:
            err(f"未知代币: {args.token} (请在 config.yaml 的 tokens.{chain} 中配置)")
            return 1
        kind = "token"
    else:
        kind = "native"

    # 5. 策略检查(签名前拦截)
    decision = policy_mod.check(
        amount=amount,
        to_address=args.to,
        reason=args.reason,
        kind=kind,
    )
    if not decision:
        store.append_audit(
            "send_declined",
            from_addr=from_address,
            to=args.to,
            amount=amount,
            kind=kind,
            reason=decision.reason,
        )
        err(f"策略拒绝: {decision.reason}")
        return 1

    # 6. 解锁钱包(此时才需要密码)
    print(f"\n  收款方: {args.to}")
    print(f"  金额:   {amount} {kind}" + (f" ({args.token})" if args.token else ""))
    if args.reason:
        print(f"  用途:   {args.reason}")
    try:
        pw = ask_password(f"\n解锁钱包 {from_address[:10]}... 的密码: ")
    except (KeyboardInterrupt, EOFError):
        err("已取消")
        return 1
    try:
        acct = wallet_mod.unlock(from_address, pw)
    except Exception as e:
        err(f"解锁失败(密码错误?): {e}")
        store.append_audit("unlock_failed", address=from_address)
        return 1

    gas_mult = config.get("tx_defaults", {}).get("gas_multiplier", 1.1)
    receipt_timeout = config.get("tx_defaults", {}).get("receipt_timeout", 30)

    # 7. 签名 + 广播 + 等待 receipt(地址校验、fee、构造都在 send 内部)
    try:
        receipt = chain_mod.send(
            w3, cc, acct, args.to, amount,
            token=token, gas_multiplier=gas_mult,
            receipt_timeout=receipt_timeout,
        )
    except Exception as e:
        err(f"交易失败: {e}")
        store.append_audit(
            "send_failed",
            from_addr=from_address, to=args.to, amount=amount,
            kind=kind, error=str(e),
        )
        return 1

    # 8. 据 receipt 状态记账 + 审计
    symbol = token.address[:10] + "…" if token else cc.get("native_symbol", "ETH")
    if receipt.ok:
        policy_mod.record_outcome(amount, kind=kind)
        store.append_audit(
            "send_ok",
            from_addr=from_address, to=args.to, amount=amount,
            symbol=symbol, kind=kind, tx_hash=receipt.tx_hash,
            block=receipt.block_number, gas_used=receipt.gas_used, reason=args.reason,
        )
        ok(f"\n✅ 交易已上链")
        print(f"  tx hash: {receipt.tx_hash}")
        print(f"  区块:    {receipt.block_number}")
        print(f"  gas:     {receipt.gas_used}")
        print(f"  金额:    {amount} {kind}" + (f" ({args.token})" if args.token else ""))
        print(f"  收款方:  {args.to}")
        if receipt.explorer_url:
            print(f"  浏览器:  {receipt.explorer_url}")
        return 0
    elif receipt.status == "pending":
        store.append_audit(
            "send_pending",
            from_addr=from_address, to=args.to, amount=amount,
            symbol=symbol, kind=kind, tx_hash=receipt.tx_hash, reason=args.reason,
        )
        ok(f"\n⏳ 交易已广播, 未在 {receipt_timeout}s 内确认")
        print(f"  tx hash: {receipt.tx_hash}")
        print(f"  收款方:  {args.to}")
        if receipt.explorer_url:
            print(f"  浏览器:  {receipt.explorer_url}")
        print(f"\n  提示: 请稍后在浏览器查询确认状态。本次不计入日累计。")
        return 0
    else:  # failed — 链上回退
        store.append_audit(
            "send_reverted",
            from_addr=from_address, to=args.to, amount=amount,
            symbol=symbol, kind=kind, tx_hash=receipt.tx_hash,
            block=receipt.block_number, gas_used=receipt.gas_used, reason=args.reason,
        )
        err(f"交易上链但执行回退(reverted)")
        print(f"  tx hash: {receipt.tx_hash}")
        print(f"  区块:    {receipt.block_number}")
        if receipt.explorer_url:
            print(f"  浏览器:  {receipt.explorer_url}")
        print(f"\n  提示: 可能原因 — 余额不足、代币合约 revert、gas 不足。本次不计入日累计。")
        return 1


def cmd_policy(args: argparse.Namespace) -> int:
    section("当前策略")
    policy = policy_mod.load_policy()

    if policy.get("kill_switch"):
        print("  🚨 kill_switch: 已开启(所有转账被拒绝)")

    limits = policy.get("limits", {})
    print("\n  限额:")
    for k, v in limits.items():
        print(f"    {k}: {v}")
    if not limits:
        print("    (无单笔/日累计限制)")

    rate = policy.get("rate_limit", {})
    print("\n  速率:")
    for k, v in rate.items():
        print(f"    {k}: {v}")
    if not rate:
        print("    (无速率限制)")

    wl = policy.get("whitelist", {})
    print(f"\n  收款白名单: {'已开启' if wl.get('enabled') else '已关闭'}")
    if wl.get("enabled") and wl.get("addresses"):
        for a in wl["addresses"]:
            print(f"    - {a}")

    safety = policy.get("safety", {})
    print(f"\n  要求理由: {safety.get('require_reason', False)}")
    ap = safety.get("allowed_purposes") or []
    print(f"  允许用途: {ap if ap else '(不限制)'}")

    # 今日累计
    print("\n  今日累计花费:")
    print(f"    原生币: {policy_mod.get_daily_spent('native')}")
    print(f"    代币:   {policy_mod.get_daily_spent('token')}")
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    section(f"最近 {args.limit} 条审计记录")
    records = store.read_audit(limit=args.limit)
    if not records:
        print("  (无记录)")
        return 0
    for r in records:
        ts = r.get("ts", "?")
        action = r.get("action", "?")
        parts = []
        for k in ("amount", "symbol", "to", "tx_hash", "reason"):
            if k in r:
                parts.append(f"{k}={r[k]}")
        detail = ", ".join(parts) if parts else ""
        print(f"  [{ts}] {action}  {detail}")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    section("审计日志校验")
    if getattr(args, "audit_command", None) != "verify":
        err("用法: python wafa.py audit verify")
        return 2
    intact, line, reason = store.verify_audit_chain()
    if intact:
        ok(f"✅ 审计日志完整: {reason}")
        return 0
    err(f"审计日志校验失败: {reason}")
    print("  提示: 日志可能被就地篡改或删改。请核对 ~/.wafa/audit.log 与近期操作。")
    return 1


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wafa",
        description="Wafa —— AI Agent 数字钱包。通过子命令管理钱包、查询余额、安全转账。",
    )
    sub = p.add_subparsers(dest="command", required=True)

    # init
    sp = sub.add_parser("init", help="初始化 ~/.wafa 目录与配置")

    # setup(安装配置向导)
    sp = sub.add_parser(
        "setup",
        help="安装配置向导: 选网络 → 设策略 → 建钱包(非交互可用 --network/--preset)",
    )
    sp.add_argument("--network", help="默认链名(config.yaml chains 的 key, 如 base-sepolia)")
    sp.add_argument(
        "--preset", choices=list(_POLICY_PRESETS),
        help="策略预设: conservative / balanced / relaxed",
    )
    sp.add_argument("--skip-wallet", action="store_true", help="跳过创建钱包步骤")

    # create
    sp = sub.add_parser("create", help="创建新钱包")
    sp.add_argument("--label", help="钱包标签")
    sp.add_argument("--chain", help="目标链(仅作记录, 默认用 config 的 default_chain)")

    # import (私钥从 stdin 读取, 不作为命令行参数, 防 shell 历史/ps 泄露)
    sp = sub.add_parser("import", help="导入已有私钥(私钥从 stdin 读取)")
    sp.add_argument("--label", help="钱包标签")

    # list
    sub.add_parser("list", help="列出本地钱包")

    # balance
    sp = sub.add_parser("balance", help="查询余额")
    sp.add_argument("--address", help="钱包地址(默认用第一个本地钱包)")
    sp.add_argument("--token", help="ERC-20 代币别名或合约地址(如 usdc)")
    sp.add_argument("--chain", help="链(默认用 config 的 default_chain)")

    # send
    sp = sub.add_parser("send", help="发起转账")
    sp.add_argument("to", help="收款地址")
    sp.add_argument("amount", help="金额(人类可读单位)")
    sp.add_argument("--token", help="ERC-20 代币别名或合约地址; 省略则发送原生币")
    sp.add_argument("--reason", help="转账理由(策略要求时必填)")
    sp.add_argument("--address", help="发送方地址(默认用第一个本地钱包)")
    sp.add_argument("--chain", help="链(默认用 config 的 default_chain)")

    # policy
    sp = sub.add_parser("policy", help="查看策略")
    sp.add_argument("show", help="显示当前策略", nargs="?", default="show")

    # history
    sp = sub.add_parser("history", help="查看审计记录")
    sp.add_argument("--limit", type=int, default=20, help="显示条数")

    # audit(审计日志工具)
    sp = sub.add_parser("audit", help="审计日志工具")
    audit_sub = sp.add_subparsers(dest="audit_command")
    audit_sub.add_parser("verify", help="校验审计日志哈希链完整性(检测篡改/删改)")

    return p


_DISPATCH = {
    "init": cmd_init,
    "setup": cmd_setup,
    "create": cmd_create,
    "import": cmd_import,
    "list": cmd_list,
    "balance": cmd_balance,
    "send": cmd_send,
    "policy": cmd_policy,
    "history": cmd_history,
    "audit": cmd_audit,
}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = _DISPATCH.get(args.command)
    if not handler:
        parser.print_help()
        return 2
    try:
        return handler(args)
    except KeyboardInterrupt:
        print("\n已取消")
        return 130
    except Exception as e:
        err(f"未预期错误: {e}")
        if "--debug" in (argv or sys.argv):
            traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
