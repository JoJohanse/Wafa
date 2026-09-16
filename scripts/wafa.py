#!/usr/bin/env python3
"""
Wafa — AI Agent crypto wallet CLI

Usage:
    python wafa.py init
    python wafa.py setup                            # setup wizard (recommended first run)
    python wafa.py setup --network base-sepolia --preset conservative --skip-wallet
    python wafa.py create --label my-wallet
    echo '0xABC...' | python wafa.py import --label imported   # private key via stdin
    python wafa.py list
    python wafa.py balance                       # query the default wallet
    python wafa.py balance --address 0x...
    python wafa.py balance --token usdc          # query an ERC-20
    python wafa.py send 0xRecipient 0.01 --reason "api access"
    python wafa.py send 0xRecipient 5 --token usdc --reason "data purchase"
    python wafa.py policy show
    python wafa.py history --limit 20
    python wafa.py audit verify                  # verify audit log hash-chain integrity

Passwords and private keys are always read from stdin (getpass), never as
command-line arguments (prevents leaks via shell history, the ps process
list, and system logs).
"""

from __future__ import annotations

import argparse
import getpass
import sys
import traceback
from pathlib import Path

import yaml

# Ensure sibling modules in this directory are importable
sys.path.insert(0, str(Path(__file__).resolve().parent))

import chain as chain_mod
import erc20
import i18n
import policy as policy_mod
import store
import wallet as wallet_mod

t = i18n.t

i18n.register("cli", {
    "description": {
        "en": "Wafa — AI Agent crypto wallet. Manage wallets, query balances, and transfer funds safely via subcommands.",
        "zh": "Wafa —— AI Agent 数字钱包。通过子命令管理钱包、查询余额、安全转账。",
    },
    "help_init": {
        "en": "initialize the ~/.wafa directory and configuration",
        "zh": "初始化 ~/.wafa 目录与配置",
    },
    "help_setup": {
        "en": "setup wizard: choose network → set policy → create wallet (non-interactive via --network/--preset)",
        "zh": "安装配置向导: 选网络 → 设策略 → 建钱包(非交互可用 --network/--preset)",
    },
    "help_network": {
        "en": "default network (a key under chains in config.yaml, e.g. base-sepolia)",
        "zh": "默认链名(config.yaml chains 的 key, 如 base-sepolia)",
    },
    "help_preset": {
        "en": "policy preset: conservative / balanced / relaxed",
        "zh": "策略预设: conservative / balanced / relaxed",
    },
    "help_skip_wallet": {
        "en": "skip the wallet creation step",
        "zh": "跳过创建钱包步骤",
    },
    "help_lang": {
        "en": "UI language for messages (default: en; can also be set via config.yaml or WAFA_LANG)",
        "zh": "界面消息语言(默认英语; 也可在 config.yaml 或环境变量 WAFA_LANG 设置)",
    },
    "help_create": {
        "en": "create a new wallet",
        "zh": "创建新钱包",
    },
    "help_label": {
        "en": "wallet label",
        "zh": "钱包标签",
    },
    "help_chain_create": {
        "en": "target chain (informational only; balance and send use config default_chain)",
        "zh": "目标链(仅作记录, 默认用 config 的 default_chain)",
    },
    "help_import": {
        "en": "import an existing private key (read from stdin)",
        "zh": "导入已有私钥(私钥从 stdin 读取)",
    },
    "help_list": {
        "en": "list local wallets",
        "zh": "列出本地钱包",
    },
    "help_balance": {
        "en": "query balances",
        "zh": "查询余额",
    },
    "help_address": {
        "en": "wallet address (defaults to the first local wallet)",
        "zh": "钱包地址(默认用第一个本地钱包)",
    },
    "help_token": {
        "en": "ERC-20 token alias or contract address (e.g. usdc)",
        "zh": "ERC-20 代币别名或合约地址(如 usdc)",
    },
    "help_chain_balance": {
        "en": "chain (defaults to config default_chain)",
        "zh": "链(默认用 config 的 default_chain)",
    },
    "help_send": {
        "en": "send a transfer",
        "zh": "发起转账",
    },
    "help_to": {
        "en": "recipient address",
        "zh": "收款地址",
    },
    "help_amount": {
        "en": "amount (human-readable units)",
        "zh": "金额(人类可读单位)",
    },
    "help_token_send": {
        "en": "ERC-20 token alias or contract address; omit to send the native coin",
        "zh": "ERC-20 代币别名或合约地址; 省略则发送原生币",
    },
    "help_reason": {
        "en": "transfer reason (required when the policy requires one)",
        "zh": "转账理由(策略要求时必填)",
    },
    "help_address_send": {
        "en": "sender address (defaults to the first local wallet)",
        "zh": "发送方地址(默认用第一个本地钱包)",
    },
    "help_policy": {
        "en": "view the policy",
        "zh": "查看策略",
    },
    "help_policy_show": {
        "en": "show the current policy",
        "zh": "显示当前策略",
    },
    "help_history": {
        "en": "view audit records",
        "zh": "查看审计记录",
    },
    "help_limit": {
        "en": "number of records to show",
        "zh": "显示条数",
    },
    "help_audit": {
        "en": "audit log tools",
        "zh": "审计日志工具",
    },
    "help_audit_verify": {
        "en": "verify audit log hash-chain integrity (detects tampering/truncation)",
        "zh": "校验审计日志哈希链完整性(检测篡改/删改)",
    },
    "init_title": {
        "en": "Initialize Wafa",
        "zh": "初始化 Wafa",
    },
    "init_done": {
        "en": "\n✅ initialization complete",
        "zh": "\n✅ 初始化完成。",
    },
    "init_next_1": {
        "en": "  1. Run python wafa.py setup — guided wizard: choose network / set policy / create wallet (recommended)",
        "zh": "  1. 运行 python wafa.py setup —— 交互式导引: 选网络/设策略/建钱包(推荐)",
    },
    "init_next_2": {
        "en": "  2. Or edit ~/.wafa/config.yaml and ~/.wafa/policy.yaml manually",
        "zh": "  2. 或手动编辑 ~/.wafa/config.yaml 与 ~/.wafa/policy.yaml",
    },
    "init_next_3": {
        "en": "  3. Run python wafa.py create to create your first wallet",
        "zh": "  3. 运行 python wafa.py create 创建第一个钱包",
    },
    "data_dir": {
        "en": "data directory: {path}",
        "zh": "数据目录: {path}",
    },
    "next_steps": {
        "en": "next steps:",
        "zh": "下一步:",
    },
    "setup_title": {
        "en": "Wafa setup wizard",
        "zh": "Wafa 安装配置向导",
    },
    "language_set": {
        "en": "language: {lang}",
        "zh": "语言: {lang}",
    },
    "language_persist_failed": {
        "en": "could not persist language choice: {e}",
        "zh": "无法保存语言设置: {e}",
    },
    "cancelled": {
        "en": "cancelled",
        "zh": "已取消",
    },
    "invalid_language": {
        "en": "    invalid choice: {ans} (enter 1/en or 2/zh)",
        "zh": "    无效选择: {ans}(请输入 1/en 或 2/zh)",
    },
    "no_chains": {
        "en": "no chains available in config.yaml; check your configuration",
        "zh": "config.yaml 中没有可用链, 请检查配置",
    },
    "unknown_network": {
        "en": "unknown network: {network}. available: {chains_list}",
        "zh": "未知网络: {network}。可用: {chains_list}",
    },
    "noninteractive_network": {
        "en": "\n  (non-interactive: --network not given, using the safe default {network})",
        "zh": "\n  (非交互模式: 未指定 --network, 采用安全默认值 {network})",
    },
    "default_chain_set": {
        "en": "  ✅ default chain set: {network}",
        "zh": "  ✅ 默认链已设置: {network}",
    },
    "keep_existing_policy": {
        "en": "  (existing policy.yaml found and no --preset given; keeping the current policy)",
        "zh": "  (检测到已有 policy.yaml, 未指定 --preset, 保留现有策略)",
    },
    "confirm_overwrite_policy": {
        "en": "  This will overwrite the custom limits in policy.yaml. Continue? [y/N]: ",
        "zh": "  将覆盖现有 policy.yaml 的自定义限额, 继续? [y/N]: ",
    },
    "skip_policy_write": {
        "en": "  skipped writing the policy (keeping existing policy.yaml)",
        "zh": "  已跳过策略写入(保留现有 policy.yaml)",
    },
    "preset_written": {
        "en": "  ✅ policy preset written: {preset}",
        "zh": "  ✅ 策略预设已写入: {preset}",
    },
    "confirm_create_wallet": {
        "en": "\n  Create a new wallet now? [y/N]: ",
        "zh": "\n  现在创建一个新钱包? [y/N]: ",
    },
    "prompt_label": {
        "en": "  wallet label [Enter=main]: ",
        "zh": "  钱包标签 [回车=main]: ",
    },
    "prompt_wallet_password": {
        "en": "  set a wallet password: ",
        "zh": "  为钱包设置密码: ",
    },
    "wallet_created_setup": {
        "en": "  ✅ wallet created: {address} (label: {label})",
        "zh": "  ✅ 钱包已创建: {address} (标签: {label})",
    },
    "wallet_create_failed_setup": {
        "en": "wallet creation failed: {e} (run python wafa.py create later to retry)",
        "zh": "钱包创建失败: {e}(可稍后运行 python wafa.py create 重试)",
    },
    "skip_create_wallet": {
        "en": "  (skipped; run python wafa.py create later to create one)",
        "zh": "  (跳过; 之后运行 python wafa.py create 创建)",
    },
    "noninteractive_skip_wallet": {
        "en": "  (non-interactive: skipping wallet creation; run python wafa.py create later)",
        "zh": "  (非交互模式: 跳过建钱包; 之后运行 python wafa.py create 创建)",
    },
    "setup_done": {
        "en": "\n✅ setup complete!",
        "zh": "\n✅ 安装配置完成!",
    },
    "default_chain_line": {
        "en": "  default chain: {network}{tag}",
        "zh": "  默认链: {network}{tag}",
    },
    "testnet_tag": {
        "en": " (testnet)",
        "zh": " (测试网)",
    },
    "preset_line": {
        "en": "  policy preset: {preset}",
        "zh": "  策略预设: {preset}",
    },
    "policy_kept_line": {
        "en": "  policy: keeping existing policy.yaml",
        "zh": "  策略: 保留原有 policy.yaml",
    },
    "wallet_address_line": {
        "en": "  wallet address: {address}",
        "zh": "  钱包地址: {address}",
    },
    "backup_warning_setup": {
        "en": "  ⚠️  Back up the keystore (~/.wafa/keystores/) and remember the password; losing either = losing funds.",
        "zh": "  ⚠️  备份 keystore(~/.wafa/keystores/)并牢记密码; 丢失 = 资金丢失。",
    },
    "next_steps_run": {
        "en": "\n  next steps:",
        "zh": "\n  下一步:",
    },
    "next_1_testnet": {
        "en": "  1. Get testnet funds from a faucet (e.g. Base Sepolia), then check the balance:",
        "zh": "  1. 从水龙头领取测试币(如 Base Sepolia faucet), 再查余额:",
    },
    "next_1_mainnet": {
        "en": "  1. Send funds to the wallet address, then check the balance:",
        "zh": "  1. 向钱包地址转入资金, 再查余额:",
    },
    "next_2": {
        "en": "  2. Try a small transfer to exercise the policy → unlock → sign flow:",
        "zh": "  2. 小额试转一笔, 跑通 policy → 解锁 → 签名流程:",
    },
    "next_3": {
        "en": "  3. View the policy and today's spending: python wafa.py policy show",
        "zh": "  3. 查看策略与今日花费: python wafa.py policy show",
    },
    "next_4": {
        "en": "  4. Verify audit log integrity: python wafa.py audit verify",
        "zh": "  4. 校验审计日志完整性: python wafa.py audit verify",
    },
    "network_prompt_title": {
        "en": "\n  Choose the default network (used for balance queries and transfers):",
        "zh": "\n  选择默认网络(余额查询与转账默认使用的链):",
    },
    "network_tag_testnet": {
        "en": "(testnet)",
        "zh": "(测试网)",
    },
    "network_tag_mainnet": {
        "en": "(mainnet)",
        "zh": "(主网)",
    },
    "network_hint": {
        "en": "  Tip: start on a testnet, run the full flow with test funds, then switch to mainnet.",
        "zh": "  建议: 首次使用选测试网, 用测试币跑通全流程后再切主网。",
    },
    "prompt_network": {
        "en": "  network number or name [Enter={default}]: ",
        "zh": "  网络编号或名称 [回车={default}]: ",
    },
    "invalid_network": {
        "en": "    invalid choice: {ans} (enter a number from 1 to {count} or a network name)",
        "zh": "    无效选择: {ans}(请输入 1-{count} 的编号或链名)",
    },
    "preset_title": {
        "en": "\n  Choose a policy preset (edit ~/.wafa/policy.yaml at any time):",
        "zh": "\n  选择支付策略预设(之后可随时编辑 ~/.wafa/policy.yaml 调整):",
    },
    "preset_opt_conservative": {
        "en": "    1. conservative  cautious: max 0.005 ETH / 5 USDC per tx, 0.05 ETH / 50 USDC daily",
        "zh": "    1. conservative  保守: 单笔≤0.005 ETH / 5 USDC, 日累计≤0.05 ETH / 50 USDC",
    },
    "preset_opt_balanced": {
        "en": "    2. balanced      moderate: max 0.05 ETH / 10 USDC per tx, 0.5 ETH / 100 USDC daily (template default)",
        "zh": "    2. balanced      均衡: 单笔≤0.05 ETH / 10 USDC, 日累计≤0.5 ETH / 100 USDC(模板默认)",
    },
    "preset_opt_relaxed": {
        "en": "    3. relaxed       lenient: no amount limits, rate limits only (not recommended for mainnet)",
        "zh": "    3. relaxed       宽松: 无金额限制, 仅保留速率限制(不推荐用于主网)",
    },
    "prompt_preset": {
        "en": "  preset number or name [Enter=1]: ",
        "zh": "  预设编号或名称 [回车=1]: ",
    },
    "invalid_preset": {
        "en": "    invalid choice: {ans} (enter 1-3 or conservative/balanced/relaxed)",
        "zh": "    无效选择: {ans}(1-3 或 conservative/balanced/relaxed)",
    },
    "create_title": {
        "en": "Create a new wallet",
        "zh": "创建新钱包",
    },
    "prompt_new_wallet_password": {
        "en": "set a wallet password: ",
        "zh": "为钱包设置密码: ",
    },
    "create_failed": {
        "en": "creation failed: {e}",
        "zh": "创建失败: {e}",
    },
    "wallet_created": {
        "en": "\n✅ wallet created",
        "zh": "\n✅ 钱包已创建",
    },
    "address_line": {
        "en": "  address: {address}",
        "zh": "  地址: {address}",
    },
    "label_line": {
        "en": "  label: {label}",
        "zh": "  标签: {label}",
    },
    "chain_line_balance": {
        "en": "  chain:   {chain} (used for balance queries)",
        "zh": "  链:   {chain} (余额查询时使用)",
    },
    "pw_warning": {
        "en": "\n  ⚠️  Keep the password safe. Losing it = losing funds.",
        "zh": "\n  ⚠️  请妥善保管密码。丢失密码 = 丢失资金。",
    },
    "keystore_location": {
        "en": "  keystore located at: {path}",
        "zh": "  keystore 位于: {path}",
    },
    "import_title": {
        "en": "Import private key",
        "zh": "导入私钥",
    },
    "import_prompt": {
        "en": "  Provide the private key via stdin (paste then press Enter), or use a pipe:",
        "zh": "  请通过 stdin 提供私钥(粘贴后回车), 或用管道:",
    },
    "import_hint": {
        "en": "  (the private key is never echoed; when piping, make sure the other end of the pipe is trusted)",
        "zh": "  (私钥不会回显; 用管道时请确认管道另一端可信)",
    },
    "prompt_privkey": {
        "en": "paste the private key (0x... or bare hex; input is not echoed): ",
        "zh": "粘贴私钥(0x... 或裸hex, 输入不回显): ",
    },
    "no_privkey": {
        "en": "no private key received",
        "zh": "未收到私钥",
    },
    "prompt_import_password": {
        "en": "set a new password for this wallet: ",
        "zh": "为此钱包设置新密码: ",
    },
    "import_failed": {
        "en": "import failed: {e}",
        "zh": "导入失败: {e}",
    },
    "wallet_imported": {
        "en": "\n✅ wallet imported",
        "zh": "\n✅ 钱包已导入",
    },
    "import_warning": {
        "en": "  ⚠️  The private key is now stored encrypted; clear the raw key from your clipboard and shell history.",
        "zh": "  ⚠️  私钥已加密存储; 原始私钥请从剪贴板/历史中清除。",
    },
    "list_title": {
        "en": "Local wallets",
        "zh": "本地钱包列表",
    },
    "list_empty": {
        "en": "  (none) run `python wafa.py create` to create your first wallet.",
        "zh": "  (无) 运行 `python wafa.py create` 创建第一个钱包。",
    },
    "wallet_count": {
        "en": "\n  {count} wallet(s) total",
        "zh": "\n  共 {count} 个钱包",
    },
    "balance_title": {
        "en": "Check balance",
        "zh": "查询余额",
    },
    "chain_line": {
        "en": "  chain:   {chain}",
        "zh": "  链:   {chain}",
    },
    "unknown_token": {
        "en": "unknown token: {token} (configure it under tokens.{chain} in config.yaml)",
        "zh": "未知代币: {token} (请在 config.yaml 的 tokens.{chain} 中配置)",
    },
    "balance_amount": {
        "en": "\n  💰 {symbol}: {amount}",
        "zh": "\n  💰 {symbol}: {amount}",
    },
    "token_contract": {
        "en": "     contract: {address}",
        "zh": "     合约: {address}",
    },
    "no_wallets": {
        "en": "no local wallets; run `python wafa.py create` first or pass --address",
        "zh": "无本地钱包, 请先运行 `python wafa.py create` 或指定 --address",
    },
    "send_title": {
        "en": "Send transfer",
        "zh": "发起转账",
    },
    "amount_positive": {
        "en": "amount must be > 0",
        "zh": "金额必须 > 0",
    },
    "invalid_amount": {
        "en": "invalid amount: {amount} ({e})",
        "zh": "非法金额: {amount} ({e})",
    },
    "policy_rejected": {
        "en": "policy rejected: {reason}",
        "zh": "策略拒绝: {reason}",
    },
    "recipient_line": {
        "en": "\n  recipient: {to}",
        "zh": "\n  收款方: {to}",
    },
    "recipient_line_plain": {
        "en": "  recipient: {to}",
        "zh": "  收款方: {to}",
    },
    "recipient_line_result": {
        "en": "  recipient:  {to}",
        "zh": "  收款方:  {to}",
    },
    "amount_line": {
        "en": "  amount:   {amount} {kind}",
        "zh": "  金额:   {amount} {kind}",
    },
    "amount_line_r": {
        "en": "  amount:    {amount} {kind}",
        "zh": "  金额:    {amount} {kind}",
    },
    "token_suffix": {
        "en": " ({token})",
        "zh": " ({token})",
    },
    "reason_line": {
        "en": "  reason:   {reason}",
        "zh": "  用途:   {reason}",
    },
    "prompt_unlock_password": {
        "en": "\nUnlock password for wallet {addr}...: ",
        "zh": "\n解锁钱包 {addr}... 的密码: ",
    },
    "unlock_failed": {
        "en": "unlock failed (wrong password?): {e}",
        "zh": "解锁失败(密码错误?): {e}",
    },
    "tx_failed": {
        "en": "transaction failed: {e}",
        "zh": "交易失败: {e}",
    },
    "tx_confirmed": {
        "en": "\n✅ transaction confirmed on-chain",
        "zh": "\n✅ 交易已上链",
    },
    "tx_hash_label": {
        "en": "  tx hash: {tx_hash}",
        "zh": "  交易哈希: {tx_hash}",
    },
    "block_line": {
        "en": "  block:    {block}",
        "zh": "  区块:    {block}",
    },
    "gas_used_label": {
        "en": "  gas:     {gas_used}",
        "zh": "  Gas 用量: {gas_used}",
    },
    "explorer_line": {
        "en": "  explorer:  {url}",
        "zh": "  浏览器:  {url}",
    },
    "tx_pending": {
        "en": "\n⏳ transaction broadcast but not confirmed within {timeout}s",
        "zh": "\n⏳ 交易已广播, 未在 {timeout}s 内确认",
    },
    "pending_hint": {
        "en": "\n  hint: check the explorer later for the confirmation status. This transfer does not count toward the daily limit.",
        "zh": "\n  提示: 请稍后在浏览器查询确认状态。本次不计入日累计。",
    },
    "tx_reverted": {
        "en": "transaction mined but reverted on-chain",
        "zh": "交易上链但执行回退(reverted)",
    },
    "reverted_hint": {
        "en": "\n  hint: possible causes — insufficient balance, token contract revert, or insufficient gas. This transfer does not count toward the daily limit.",
        "zh": "\n  提示: 可能原因 — 余额不足、代币合约 revert、gas 不足。本次不计入日累计。",
    },
    "policy_title": {
        "en": "Current policy",
        "zh": "当前策略",
    },
    "kill_switch_on": {
        "en": "  🚨 kill_switch: enabled (all transfers are rejected)",
        "zh": "  🚨 kill_switch: 已开启(所有转账被拒绝)",
    },
    "limits_header": {
        "en": "limits",
        "zh": "限额",
    },
    "no_limits": {
        "en": "    (no per-tx / daily limits)",
        "zh": "    (无单笔/日累计限制)",
    },
    "rate_header": {
        "en": "rate",
        "zh": "速率",
    },
    "no_rate_limits": {
        "en": "    (no rate limits)",
        "zh": "    (无速率限制)",
    },
    "whitelist_line": {
        "en": "\n  recipient whitelist: {status}",
        "zh": "\n  收款白名单: {status}",
    },
    "status_on": {
        "en": "enabled",
        "zh": "已开启",
    },
    "status_off": {
        "en": "disabled",
        "zh": "已关闭",
    },
    "require_reason_line": {
        "en": "\n  require reason: {value}",
        "zh": "\n  要求理由: {value}",
    },
    "allowed_purposes_line": {
        "en": "  allowed purposes: {purposes}",
        "zh": "  允许用途: {purposes}",
    },
    "unrestricted": {
        "en": "(unrestricted)",
        "zh": "(不限制)",
    },
    "daily_spent_title": {
        "en": "\n  spending today:",
        "zh": "\n  今日累计花费:",
    },
    "daily_native": {
        "en": "    native: {amount}",
        "zh": "    原生币: {amount}",
    },
    "daily_token": {
        "en": "    token:   {amount}",
        "zh": "    代币:   {amount}",
    },
    "history_title": {
        "en": "Last {limit} audit records",
        "zh": "最近 {limit} 条审计记录",
    },
    "history_empty": {
        "en": "  (no records)",
        "zh": "  (无记录)",
    },
    "audit_title": {
        "en": "Audit log verification",
        "zh": "审计日志校验",
    },
    "audit_usage": {
        "en": "usage: python wafa.py audit verify",
        "zh": "用法: python wafa.py audit verify",
    },
    "audit_ok": {
        "en": "✅ audit log verification passed: {reason}",
        "zh": "✅ 审计日志完整: {reason}",
    },
    "audit_failed": {
        "en": "audit log verification failed: {reason}",
        "zh": "审计日志校验失败: {reason}",
    },
    "audit_hint": {
        "en": "  hint: the log may have been tampered with in place or truncated. Check ~/.wafa/audit.log against recent activity.",
        "zh": "  提示: 日志可能被就地篡改或删改。请核对 ~/.wafa/audit.log 与近期操作。",
    },
    "prompt_password": {
        "en": "keystore password: ",
        "zh": "keystore 密码: ",
    },
    "prompt_password_confirm": {
        "en": "confirm password: ",
        "zh": "再次输入密码: ",
    },
    "pw_empty": {
        "en": "password cannot be empty",
        "zh": "密码不能为空",
    },
    "pw_mismatch": {
        "en": "passwords do not match",
        "zh": "两次密码不一致",
    },
    "cancelled_main": {
        "en": "\nCancelled",
        "zh": "\n已取消",
    },
    "unexpected_error": {
        "en": "unexpected error: {e}",
        "zh": "未预期错误: {e}",
    },
})


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------

def ok(msg: str) -> None:
    print(msg)


def err(msg: str) -> None:
    print(f"❌ {msg}", file=sys.stderr)


def section(title: str) -> None:
    print(f"\n{'─' * 50}")
    print(f"  {title}")
    print(f"{'─' * 50}")


def ask_password(prompt: str | None = None, confirm: bool = False) -> str:
    """Read a password securely; confirm=True asks for it twice."""
    if prompt is None:
        prompt = t("cli.prompt_password")
    pw = getpass.getpass(prompt)
    if not pw:
        raise ValueError(t("cli.pw_empty"))
    if confirm:
        pw2 = getpass.getpass(t("cli.prompt_password_confirm"))
        if pw != pw2:
            raise ValueError(t("cli.pw_mismatch"))
    return pw


# ---------------------------------------------------------------------------
# Subcommand implementations
# ---------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    if getattr(args, "lang", None):
        i18n.set_language(args.lang)
    section(t("cli.init_title"))
    print(t("cli.data_dir", path=store.wafa_home()))
    results = store.init_home()
    for r in results:
        print(r)
    if getattr(args, "lang", None):
        try:
            store.set_language(args.lang)
        except (FileNotFoundError, ValueError) as e:
            err(t("cli.language_persist_failed", e=str(e)))
    ok(t("cli.init_done"))
    print(t("cli.next_steps"))
    print(t("cli.init_next_1"))
    print(t("cli.init_next_2"))
    print(t("cli.init_next_3"))
    return 0


# ---------------------------------------------------------------------------
# Setup wizard
# ---------------------------------------------------------------------------

# Policy presets: amounts use the same units as policy.yaml (native=ETH, token=USDC)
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
    """Read one line of user input; returns None on EOF/interrupt (treated as cancel)."""
    try:
        return input(prompt)
    except (EOFError, KeyboardInterrupt):
        print()
        return None


def _wizard_choose_network(chains: list[str]) -> str | None:
    """Interactively choose the default chain; returns the chain name, or None on cancel."""
    print(t("cli.network_prompt_title"))
    for i, c in enumerate(chains, 1):
        tag = t("cli.network_tag_testnet") if _is_testnet(c) else t("cli.network_tag_mainnet")
        print(f"    {i}. {c} {tag}")
    default = "base-sepolia" if "base-sepolia" in chains else chains[0]
    print(t("cli.network_hint"))
    while True:
        ans = _ask(t("cli.prompt_network", default=default))
        if ans is None:
            return None
        ans = ans.strip()
        if not ans:
            return default
        if ans.isdigit() and 1 <= int(ans) <= len(chains):
            return chains[int(ans) - 1]
        if ans in chains:
            return ans
        print(t("cli.invalid_network", ans=ans, count=len(chains)))


def _wizard_choose_preset() -> str | None:
    """Interactively choose the policy preset; returns the preset name, or None on cancel."""
    print(t("cli.preset_title"))
    print(t("cli.preset_opt_conservative"))
    print(t("cli.preset_opt_balanced"))
    print(t("cli.preset_opt_relaxed"))
    while True:
        ans = _ask(t("cli.prompt_preset"))
        if ans is None:
            return None
        ans = ans.strip().lower()
        if not ans:
            return "conservative"
        name_map = {"1": "conservative", "2": "balanced", "3": "relaxed"}
        name = name_map.get(ans, ans)
        if name in _POLICY_PRESETS:
            return name
        print(t("cli.invalid_preset", ans=ans))


# Display labels for the language picker; a code absent here is shown as its
# canonical code. Aliases are accepted in addition to the canonical codes, so
# adding a language to i18n.SUPPORTED_LANGUAGES never silently excludes it.
_LANGUAGE_LABELS = {"en": "English", "zh": "中文"}
_LANGUAGE_ALIASES = {"english": "en", "chinese": "zh", "中文": "zh"}


def _wizard_choose_language() -> str | None:
    """Interactively choose the UI language; returns None when cancelled."""
    default = i18n.SUPPORTED_LANGUAGES[0]
    # Pickable answers: positional numbers in SUPPORTED_LANGUAGES order, the
    # canonical codes themselves, and the human-readable aliases.
    picks = {str(i): code for i, code in enumerate(i18n.SUPPORTED_LANGUAGES, 1)}
    picks.update({code: code for code in i18n.SUPPORTED_LANGUAGES})
    picks.update(_LANGUAGE_ALIASES)
    print("\n  Language / 语言:")
    for i, code in enumerate(i18n.SUPPORTED_LANGUAGES, 1):
        label = _LANGUAGE_LABELS.get(code, code)
        suffix = " (default)" if code == default else ""
        print(f"    {i}. {label}{suffix}")
    while True:
        ans = _ask(f"  Choose language / 选择语言 [1/{default}]: ")
        if ans is None:
            return None
        ans = ans.strip().lower()
        if not ans:
            return default
        if ans in picks:
            return picks[ans]
        print(t("cli.invalid_language", ans=ans))


def cmd_setup(args: argparse.Namespace) -> int:
    """Setup wizard: initialize → choose network → set policy → create wallet."""
    interactive = sys.stdin.isatty()
    lang = getattr(args, "lang", None)
    # A language is only "chosen" by an explicit --lang flag or the interactive
    # picker. Only then do we override the runtime language and persist it.
    # Non-interactive without --lang inherits the ambient language (config.yaml /
    # WAFA_LANG / default) and must not touch it: forcing the default here would
    # silently reset a `language: zh` install back to English.
    lang_explicit = lang is not None
    if lang is None and interactive:
        lang = _wizard_choose_language()
        if lang is None:
            err(t("cli.cancelled"))
            return 130
        lang_explicit = True
    if lang_explicit:
        i18n.set_language(lang)   # runtime override: rest of this run is in the chosen language
    section(t("cli.setup_title"))
    if lang_explicit:
        print(f"  ✅ {t('cli.language_set', lang=lang)}")
    had_policy = store.policy_path().exists()

    # 1. Initialize directories and config (idempotent: existing files are skipped)
    print(t("cli.data_dir", path=store.wafa_home()))
    for r in store.init_home():
        print(r)
    if lang_explicit:
        try:
            store.set_language(lang)
        except (FileNotFoundError, ValueError) as e:
            err(t("cli.language_persist_failed", e=str(e)))

    config = store.load_config()
    chains = list(config.get("chains", {}).keys())
    if not chains:
        err(t("cli.no_chains"))
        return 1

    # 2. Choose the default network
    network = args.network
    if network is not None and network not in chains:
        err(t("cli.unknown_network", network=network, chains_list=", ".join(chains)))
        return 1
    if network is None:
        if interactive:
            network = _wizard_choose_network(chains)
            if network is None:
                err(t("cli.cancelled"))
                return 130
        else:
            network = "base-sepolia" if "base-sepolia" in chains else chains[0]
            print(t("cli.noninteractive_network", network=network))
    store.set_default_chain(network)
    print(t("cli.default_chain_set", network=network))

    # 3. Policy preset
    preset_name = args.preset
    if preset_name is not None:
        write_policy = True
    elif interactive:
        preset_name = _wizard_choose_preset()
        if preset_name is None:
            err(t("cli.cancelled"))
            return 130
        write_policy = True
    else:
        # Non-interactive without an explicit preset: only write on a fresh
        # install, never overwrite an existing custom policy
        preset_name = "conservative"
        write_policy = not had_policy
        if not write_policy:
            print(t("cli.keep_existing_policy"))
    if write_policy and had_policy and interactive and args.preset is None:
        ans = _ask(t("cli.confirm_overwrite_policy"))
        if ans is None or ans.strip().lower() not in ("y", "yes"):
            print(t("cli.skip_policy_write"))
            write_policy = False
    if write_policy:
        store.save_yaml_atomic(
            store.policy_path(),
            yaml.dump(_POLICY_PRESETS[preset_name], allow_unicode=True, sort_keys=False),
        )
        print(t("cli.preset_written", preset=preset_name))

    # 4. Create a wallet (prompted only in interactive mode; run create later otherwise)
    created_address = None
    if interactive and not args.skip_wallet:
        ans = _ask(t("cli.confirm_create_wallet"))
        if ans is not None and ans.strip().lower() in ("y", "yes"):
            label_ans = _ask(t("cli.prompt_label"))
            label = (label_ans.strip() if label_ans else "") or "main"
            try:
                pw = ask_password(t("cli.prompt_wallet_password"), confirm=True)
                info = wallet_mod.create_wallet(password=pw, label=label)
                created_address = info.address
                print(t("cli.wallet_created_setup", address=info.address, label=label))
            except ValueError as e:
                err(t("cli.wallet_create_failed_setup", e=e))
        else:
            print(t("cli.skip_create_wallet"))
    elif not interactive:
        print(t("cli.noninteractive_skip_wallet"))

    # 5. Summary and next steps
    ok(t("cli.setup_done"))
    tag = "" if not _is_testnet(network) else t("cli.testnet_tag")
    print(t("cli.default_chain_line", network=network, tag=tag))
    print(t("cli.preset_line", preset=preset_name) if write_policy else t("cli.policy_kept_line"))
    if created_address:
        print(t("cli.wallet_address_line", address=created_address))
        print(t("cli.backup_warning_setup"))
    print(t("cli.next_steps_run"))
    if _is_testnet(network):
        print(t("cli.next_1_testnet"))
        print("       python wafa.py balance")
    else:
        print(t("cli.next_1_mainnet"))
        print("       python wafa.py balance")
    print(t("cli.next_2"))
    print("       python wafa.py send 0xRecipient 0.001 --reason \"setup test\"")
    print(t("cli.next_3"))
    print(t("cli.next_4"))
    return 0


def cmd_create(args: argparse.Namespace) -> int:
    section(t("cli.create_title"))
    pw = ask_password(t("cli.prompt_new_wallet_password"), confirm=True)
    try:
        info = wallet_mod.create_wallet(password=pw, label=args.label)
    except ValueError as e:
        err(t("cli.create_failed", e=e))
        return 1
    ok(t("cli.wallet_created"))
    print(t("cli.address_line", address=info.address))
    if args.label:
        print(t("cli.label_line", label=args.label))
    print(t("cli.chain_line_balance", chain=args.chain))
    print(t("cli.pw_warning"))
    print(t("cli.keystore_location", path=info.keystore_file))
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    section(t("cli.import_title"))
    # Security: the private key is read from stdin (pipe or interactive input),
    # never as a command-line argument.
    # Command-line arguments leak into shell history, the process list (ps),
    # and system logs — high risk.
    print(t("cli.import_prompt"))
    print("    echo '0xABC...' | python wafa.py import --label foo")
    print(t("cli.import_hint"))
    print()
    try:
        privkey_input = getpass.getpass(t("cli.prompt_privkey"))
    except (KeyboardInterrupt, EOFError):
        err(t("cli.cancelled"))
        return 1
    if not privkey_input:
        err(t("cli.no_privkey"))
        return 1
    privkey_buf = bytearray(privkey_input.encode("utf-8"))
    # Immediately drop the reference to the raw string (str is immutable, so it
    # cannot be zeroed in place; only the reference can be released)
    del privkey_input
    pw = ask_password(t("cli.prompt_import_password"), confirm=True)
    try:
        info = wallet_mod.import_wallet(private_key=bytes(privkey_buf), password=pw, label=args.label)
    except ValueError as e:
        err(t("cli.import_failed", e=e))
        return 1
    finally:
        # Zero the local buffer regardless of outcome
        wallet_mod.secure_zero(privkey_buf)
    ok(t("cli.wallet_imported"))
    print(t("cli.address_line", address=info.address))
    if args.label:
        print(t("cli.label_line", label=args.label))
    print(t("cli.import_warning"))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    section(t("cli.list_title"))
    wallets = wallet_mod.list_wallets()
    if not wallets:
        print(t("cli.list_empty"))
        return 0
    for i, w in enumerate(wallets, 1):
        label = f"  [{w.label}]" if w.label else ""
        print(f"  {i}. {w.address}{label}")
    print(t("cli.wallet_count", count=len(wallets)))
    return 0


def _resolve_address(args_address: str | None) -> str:
    """Resolve the target address: explicit > default wallet."""
    if args_address:
        return args_address
    default = wallet_mod.get_default_address()
    if not default:
        raise ValueError(t("cli.no_wallets"))
    return default


def cmd_balance(args: argparse.Namespace) -> int:
    section(t("cli.balance_title"))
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

    print(t("cli.address_line", address=address))
    print(t("cli.chain_line", chain=chain))

    if args.token:
        try:
            tok = erc20.resolve(w3, config, chain, args.token)
        except ValueError as e:
            err(str(e))
            return 1
        if not tok:
            err(t("cli.unknown_token", token=args.token, chain=chain))
            return 1
        try:
            bal = chain_mod.get_token_balance(w3, address, tok.address, cc)
        except ValueError as e:
            err(str(e))
            return 1
        print(t("cli.balance_amount", symbol=bal.symbol, amount=bal.amount))
        print(t("cli.token_contract", address=bal.token_address))
    else:
        bal = chain_mod.get_native_balance(w3, address, cc)
        print(t("cli.balance_amount", symbol=bal.symbol, amount=bal.amount))
    return 0


def cmd_send(args: argparse.Namespace) -> int:
    section(t("cli.send_title"))

    # 1. Basic validation (address validation happens inside send(); only the
    #    amount is checked here)
    try:
        amount = float(args.amount)
        if amount <= 0:
            raise ValueError(t("cli.amount_positive"))
    except ValueError as e:
        err(t("cli.invalid_amount", amount=args.amount, e=e))
        return 1

    # 2. Resolve the sender address
    try:
        from_address = _resolve_address(args.address)
    except ValueError as e:
        err(str(e))
        return 1

    # 3. Connect to the chain (unknown tokens need an on-chain decimals()
    #    lookup, so connect comes first)
    config = store.load_config()
    chain = args.chain or config.get("default_chain", "base")
    try:
        w3, cc = chain_mod.connect(chain)
    except (ConnectionError, ValueError) as e:
        err(str(e))
        return 1

    # 4. Decide native vs token, fixing kind + Token
    token = None
    if args.token:
        try:
            token = erc20.resolve(w3, config, chain, args.token)
        except ValueError as e:
            err(str(e))
            return 1
        if not token:
            err(t("cli.unknown_token", token=args.token, chain=chain))
            return 1
        kind = "token"
    else:
        kind = "native"

    # 5. Policy check (intercepts before signing)
    decision = policy_mod.check(
        amount=amount,
        to_address=args.to,
        reason=args.reason,
        kind=kind,
    )
    if not decision:
        # Persist the language-stable code (not the localized text) so the audit
        # trail stays comparable no matter which UI language was active at the
        # time; merge in the machine-readable params policy already computed.
        declined = dict(decision.detail or {})
        declined.update(
            from_addr=from_address,
            to=args.to,
            amount=amount,
            kind=kind,
        )
        declined["reason"] = decision.code or decision.reason
        store.append_audit("send_declined", **declined)
        err(t("cli.policy_rejected", reason=decision.reason))
        return 1

    # 6. Unlock the wallet (the password is needed only now)
    print(t("cli.recipient_line", to=args.to))
    print(t("cli.amount_line", amount=amount, kind=kind) + (t("cli.token_suffix", token=args.token) if args.token else ""))
    if args.reason:
        print(t("cli.reason_line", reason=args.reason))
    try:
        pw = ask_password(t("cli.prompt_unlock_password", addr=from_address[:10]))
    except (KeyboardInterrupt, EOFError):
        err(t("cli.cancelled"))
        return 1
    try:
        acct = wallet_mod.unlock(from_address, pw)
    except Exception as e:
        err(t("cli.unlock_failed", e=e))
        store.append_audit("unlock_failed", address=from_address)
        return 1

    gas_mult = config.get("tx_defaults", {}).get("gas_multiplier", 1.1)
    receipt_timeout = config.get("tx_defaults", {}).get("receipt_timeout", 30)

    # 7. Sign + broadcast + wait for the receipt (address validation, fees, and
    #    construction all live inside send)
    try:
        receipt = chain_mod.send(
            w3, cc, acct, args.to, amount,
            token=token, gas_multiplier=gas_mult,
            receipt_timeout=receipt_timeout,
        )
    except Exception as e:
        err(t("cli.tx_failed", e=e))
        store.append_audit(
            "send_failed",
            from_addr=from_address, to=args.to, amount=amount,
            kind=kind, error=str(e),
        )
        return 1

    # 8. Record spend and audit according to the receipt status
    symbol = token.address[:10] + "…" if token else cc.get("native_symbol", "ETH")
    if receipt.ok:
        policy_mod.record_outcome(amount, kind=kind)
        store.append_audit(
            "send_ok",
            from_addr=from_address, to=args.to, amount=amount,
            symbol=symbol, kind=kind, tx_hash=receipt.tx_hash,
            block=receipt.block_number, gas_used=receipt.gas_used, reason=args.reason,
        )
        ok(t("cli.tx_confirmed"))
        print(t("cli.tx_hash_label", tx_hash=receipt.tx_hash))
        print(t("cli.block_line", block=receipt.block_number))
        print(t("cli.gas_used_label", gas_used=receipt.gas_used))
        print(t("cli.amount_line_r", amount=amount, kind=kind) + (t("cli.token_suffix", token=args.token) if args.token else ""))
        print(t("cli.recipient_line_result", to=args.to))
        if receipt.explorer_url:
            print(t("cli.explorer_line", url=receipt.explorer_url))
        return 0
    elif receipt.status == "pending":
        store.append_audit(
            "send_pending",
            from_addr=from_address, to=args.to, amount=amount,
            symbol=symbol, kind=kind, tx_hash=receipt.tx_hash, reason=args.reason,
        )
        ok(t("cli.tx_pending", timeout=receipt_timeout))
        print(t("cli.tx_hash_label", tx_hash=receipt.tx_hash))
        print(t("cli.recipient_line_plain", to=args.to))
        if receipt.explorer_url:
            print(t("cli.explorer_line", url=receipt.explorer_url))
        print(t("cli.pending_hint"))
        return 0
    else:  # failed — reverted on-chain
        store.append_audit(
            "send_reverted",
            from_addr=from_address, to=args.to, amount=amount,
            symbol=symbol, kind=kind, tx_hash=receipt.tx_hash,
            block=receipt.block_number, gas_used=receipt.gas_used, reason=args.reason,
        )
        err(t("cli.tx_reverted"))
        print(t("cli.tx_hash_label", tx_hash=receipt.tx_hash))
        print(t("cli.block_line", block=receipt.block_number))
        if receipt.explorer_url:
            print(t("cli.explorer_line", url=receipt.explorer_url))
        print(t("cli.reverted_hint"))
        return 1


def cmd_policy(args: argparse.Namespace) -> int:
    section(t("cli.policy_title"))
    policy = policy_mod.load_policy()

    if policy.get("kill_switch"):
        print(t("cli.kill_switch_on"))

    limits = policy.get("limits", {})
    print(f"\n  {t('cli.limits_header')}:")
    for k, v in limits.items():
        print(f"    {k}: {v}")
    if not limits:
        print(t("cli.no_limits"))

    rate = policy.get("rate_limit", {})
    print(f"\n  {t('cli.rate_header')}:")
    for k, v in rate.items():
        print(f"    {k}: {v}")
    if not rate:
        print(t("cli.no_rate_limits"))

    wl = policy.get("whitelist", {})
    status = t("cli.status_on") if wl.get("enabled") else t("cli.status_off")
    print(t("cli.whitelist_line", status=status))
    if wl.get("enabled") and wl.get("addresses"):
        for a in wl["addresses"]:
            print(f"    - {a}")

    safety = policy.get("safety", {})
    print(t("cli.require_reason_line", value=safety.get("require_reason", False)))
    ap = safety.get("allowed_purposes") or []
    print(t("cli.allowed_purposes_line", purposes=ap if ap else t("cli.unrestricted")))

    # Daily totals
    print(t("cli.daily_spent_title"))
    print(t("cli.daily_native", amount=policy_mod.get_daily_spent("native")))
    print(t("cli.daily_token", amount=policy_mod.get_daily_spent("token")))
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    section(t("cli.history_title", limit=args.limit))
    records = store.read_audit(limit=args.limit)
    if not records:
        print(t("cli.history_empty"))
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
    section(t("cli.audit_title"))
    if getattr(args, "audit_command", None) != "verify":
        err(t("cli.audit_usage"))
        return 2
    intact, line, reason = store.verify_audit_chain()
    if intact:
        ok(t("cli.audit_ok", reason=reason))
        return 0
    err(t("cli.audit_failed", reason=reason))
    print(t("cli.audit_hint"))
    return 1


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wafa",
        description=t("cli.description"),
    )
    sub = p.add_subparsers(dest="command", required=True)

    # init
    sp = sub.add_parser("init", help=t("cli.help_init"))
    sp.add_argument("--lang", choices=list(i18n.SUPPORTED_LANGUAGES), help=t("cli.help_lang"))

    # setup (setup wizard)
    sp = sub.add_parser(
        "setup",
        help=t("cli.help_setup"),
    )
    sp.add_argument("--network", help=t("cli.help_network"))
    sp.add_argument(
        "--preset", choices=list(_POLICY_PRESETS),
        help=t("cli.help_preset"),
    )
    sp.add_argument("--skip-wallet", action="store_true", help=t("cli.help_skip_wallet"))
    sp.add_argument("--lang", choices=list(i18n.SUPPORTED_LANGUAGES), help=t("cli.help_lang"))

    # create
    sp = sub.add_parser("create", help=t("cli.help_create"))
    sp.add_argument("--label", help=t("cli.help_label"))
    sp.add_argument("--chain", help=t("cli.help_chain_create"))

    # import (the private key is read from stdin, never a command-line argument,
    # to avoid shell-history/ps leaks)
    sp = sub.add_parser("import", help=t("cli.help_import"))
    sp.add_argument("--label", help=t("cli.help_label"))

    # list
    sub.add_parser("list", help=t("cli.help_list"))

    # balance
    sp = sub.add_parser("balance", help=t("cli.help_balance"))
    sp.add_argument("--address", help=t("cli.help_address"))
    sp.add_argument("--token", help=t("cli.help_token"))
    sp.add_argument("--chain", help=t("cli.help_chain_balance"))

    # send
    sp = sub.add_parser("send", help=t("cli.help_send"))
    sp.add_argument("to", help=t("cli.help_to"))
    sp.add_argument("amount", help=t("cli.help_amount"))
    sp.add_argument("--token", help=t("cli.help_token_send"))
    sp.add_argument("--reason", help=t("cli.help_reason"))
    sp.add_argument("--address", help=t("cli.help_address_send"))
    sp.add_argument("--chain", help=t("cli.help_chain_balance"))

    # policy
    sp = sub.add_parser("policy", help=t("cli.help_policy"))
    sp.add_argument("show", help=t("cli.help_policy_show"), nargs="?", default="show")

    # history
    sp = sub.add_parser("history", help=t("cli.help_history"))
    sp.add_argument("--limit", type=int, default=20, help=t("cli.help_limit"))

    # audit (audit log tools)
    sp = sub.add_parser("audit", help=t("cli.help_audit"))
    audit_sub = sp.add_subparsers(dest="audit_command")
    audit_sub.add_parser("verify", help=t("cli.help_audit_verify"))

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
        print(t("cli.cancelled_main"))
        return 130
    except Exception as e:
        err(t("cli.unexpected_error", e=e))
        if "--debug" in (argv or sys.argv):
            traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
