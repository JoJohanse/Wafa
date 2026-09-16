# Wafa — AI Agent Crypto Wallet

> 🌐 Language / 语言: **English** (this file) · [中文](README_zh.md)

> Wallet for Agent: an EVM crypto wallet an AI agent can own and use autonomously, distributed as an Agent Skill.

Wafa gives your AI agent its own crypto wallet — create accounts, check balances, and send ETH or ERC-20 (e.g. USDC) transfers. A built-in policy engine (per-transaction / daily-cumulative / rate-limit / whitelist guardrails) checks every transfer before signing; out-of-policy transfers are rejected automatically.

## Features

- 🔑 **Create / import wallets** — standard encrypted keystore (V3, hardened scrypt N=2¹⁸), password-protected
- 💰 **Balance queries** — native coin (ETH) and ERC-20 tokens (USDC, etc.)
- 📤 **Safe transfers** — local signing + broadcast, private key never touches the RPC; EIP-1559 fee estimation
- 🛡️ **Policy engine** — per-tx limit, daily cumulative, rate limit, recipient whitelist, purpose constraint, kill switch
- 🧭 **Setup wizard** — `wafa setup` walks you through network selection, policy presets, and first wallet
- 🌐 **Bilingual interface** — English by default; choose Chinese via the setup wizard, `--lang {en,zh}`, `WAFA_LANG`, or `config.yaml`
- 📝 **Tamper-evident audit trail** — every action (including rejections) is hash-chained; `wafa audit verify` detects in-place tampering
- 🔒 **Input hardening** — EIP-55 checksum enforcement on recipient addresses, exact `Decimal` amount conversion, address format validation before any file access
- 🔗 **Multi-chain EVM** — Ethereum / Base / Polygon and testnets, configured out of the box
- 🧩 **Agent Skill format** — downloadable, install-and-use, responds to natural-language commands

## Quick Start

### 1. Install

```bash
# Clone or download this repo
git clone <repo-url> wafa
cd wafa

# Install dependencies (Python 3.10+)
pip install -r scripts/requirements.txt
```

### 2. Install as an Agent Skill

Copy the whole repo into a skill discovery directory:

```bash
# User-level (available everywhere)
cp -r . ~/.agents/skills/wafa/

# Or project-level (this project only)
cp -r . .agents/skills/wafa/
```

See [Using as a Skill](#using-as-a-skill) below.

### 3. Run the setup wizard (recommended)

```bash
python scripts/wafa.py setup
```

The wizard walks you through everything a fresh install needs:

1. **Choose language** — `1. English (default)` / `2. 中文`; the choice is saved to `language:` in `~/.wafa/config.yaml`
2. **Initialize** — creates `~/.wafa/` and copies config templates
3. **Choose network** — lists mainnets/testnets and recommends a testnet (e.g. Base Sepolia) for a first run
4. **Pick a policy preset** — `conservative` / `balanced` / `relaxed` spending limits (editable later in `~/.wafa/policy.yaml`)
5. **Create your first wallet** — optional; prompts for a keystore password
6. **Next steps** — faucet links, first balance check, first test transfer

Scripted / agent-driven installs skip the prompts and take flags instead:

```bash
python scripts/wafa.py setup --network base-sepolia --preset conservative --skip-wallet
# add --lang zh (accepted by both setup and init) for Chinese output
```

(No flags + non-interactive stdin ⇒ safe defaults: testnet + conservative preset, UI language English; existing `policy.yaml` is never overwritten.)

Prefer manual setup? `python scripts/wafa.py init` still works — it just creates the directory and config templates (it also accepts `--lang {en,zh}`).

### 4. Create a wallet (if you skipped it in the wizard)

```bash
python scripts/wafa.py create --label main
# Prompts for a password (with confirmation)
```

### 5. Check balance

```bash
python scripts/wafa.py balance              # native coin (ETH)
python scripts/wafa.py balance --token usdc # USDC
```

Fund the generated address first (faucet on testnets, exchange on mainnet), then the balance will show up.

### 6. Send a transfer

```bash
python scripts/wafa.py send 0xRecipient 0.01 --reason "test transfer"
python scripts/wafa.py send 0xRecipient 5 --token usdc --reason "data purchase"
```

Flow: policy check → enter password to unlock → sign & broadcast → return tx hash.

Recipient addresses are EIP-55-checked: a mixed-case address with a bad checksum (the classic "typo'd address" shape) is rejected before anything is signed.

## Using as a Skill

Once installed into a skill directory, an AI agent discovers the `wafa` skill automatically. You can drive it in natural language:

- "Create a wallet and check its balance"
- "How much USDC do I have?"
- "Send 5 USDC to 0xABC to buy data"

The agent invokes the corresponding CLI command. See `SKILL.md`.

> **Security note:** for mainnet real funds, rehearse on a testnet (Base Sepolia) first.

## Command Reference

| Command | What it does |
|---------|--------------|
| `setup` | Guided install: language → network → policy preset → first wallet (supports `--network/--preset/--skip-wallet/--lang en\|zh`) |
| `init` | Initialize directory and config (manual alternative to `setup`; accepts `--lang en\|zh`) |
| `create --label <name>` | Create a new wallet |
| `import --label <name>` | Import an existing private key (key read from stdin, never the command line) |
| `list` | List local wallets |
| `balance [--token usdc]` | Check balance |
| `send <to> <amount> [--token usdc] --reason <purpose>` | Transfer |
| `policy show` | Show current policy and today's spend |
| `history --limit 20` | Show audit records |
| `audit verify` | Verify the audit log's hash chain (detects tampering) |

Optional flags: `--chain base-sepolia` (switch chain), `--address 0x...` (pick wallet).

## Configuration

Two config files, copied from `config/` templates to `~/.wafa/` by `init`/`setup`:

- **`config.yaml`** — chains and RPCs, token addresses, transaction defaults, UI language
- **`policy.yaml`** — payment policy (limits, whitelist, rate limits, etc.)

Edits take effect immediately — no restart needed.

**UI language (English default / Chinese)**: all CLI output is bilingual. Set it one of these ways, highest precedence first:

1. `WAFA_LANG` environment variable — per-run override: `WAFA_LANG=zh python scripts/wafa.py balance`
2. `language: en|zh` in `~/.wafa/config.yaml` — persistent; written by `setup --lang` / `init --lang`, or edited by hand
3. Nothing set ⇒ English

The `setup` wizard asks for the language first when run interactively; a scripted, non-interactive install without `--lang` defaults to English.

**Private RPC without leaking API keys**: `rpc_url` supports environment-variable expansion, so secrets stay out of config files:

```yaml
chains:
  base:
    rpc_url: "https://base-mainnet.g.alchemy.com/v2/${ALCHEMY_API_KEY}"
```

```bash
export ALCHEMY_API_KEY=...   # set in your shell/CI, not in the yaml
python scripts/wafa.py balance
```

All sensitive files (`keystores/`, `config.yaml`, `policy.yaml`, `state.json`, `audit.log`) are permissioned `600`/`700` (owner-only) on Unix systems.

## Project Structure

```
wafa/
├── SKILL.md / SKILL_zh.md        # Skill instructions (English / Chinese) — read by the agent
├── README.md / README_zh.md      # User docs (English / Chinese; this file is README.md)
├── AGENTS.md / AGENTS_zh.md      # Workspace instructions for coding agents
├── CONTEXT.md                    # Domain glossary
├── scripts/
│   ├── wafa.py                   # CLI entry point (init/setup/create/import/list/balance/send/policy/history/audit)
│   ├── wallet.py                 # Wallet core (keystore encrypt/decrypt, unlock throttling)
│   ├── chain.py                  # Chain interaction (balance/transfer, EIP-55 checks, Decimal amounts)
│   ├── erc20.py                  # ERC-20 token resolution
│   ├── policy.py                 # Policy engine
│   ├── store.py                  # Storage layer (paths/config/state/audit hash chain)
│   ├── i18n.py                   # Bilingual message catalog (English default, Chinese; lowest layer)
│   └── requirements.txt          # Python dependencies
├── config/
│   ├── config.example.yaml       # Config template
│   └── policy.example.yaml       # Policy template
├── references/
│   └── security.md               # Advanced security (read on demand)
└── tests/                        # pytest suite (isolated WAFA_HOME)
```

## Security

- **Keys**: private keys live in an encrypted V3 keystore (hardened scrypt N=2¹⁸); the password is entered interactively via getpass, never printed/logged/passed on the command line. Key material is held in `bytearray` and zeroed after use. Keystore files are `600`, directories `700`.
- **Transfers**: every transfer is policy-checked before signing; out-of-policy transfers are rejected without unlocking. Recipient addresses are EIP-55 checksum-verified (mixed-case + bad checksum ⇒ rejected), amounts are converted with exact `Decimal` arithmetic, and nonces are taken from the pending pool so rapid-fire agent sends don't collide.
- **Inputs**: wallet addresses are format-validated before any file access (blocks path-traversal via `--address`).
- **Audit**: all actions are appended to a hash-chained audit log — `wafa audit verify` detects in-place edits, deletions, or insertions.
- **Unlock throttling**: consecutive wrong passwords lock the wallet (default 5 tries → 5 min) so a compromised agent can't brute-force the keystore offline of your attention.
- **RPC**: local signing only — the key never leaves the process; private RPC API keys can be injected via environment variables instead of config files.
- For real funds, use a trusted private RPC; advanced options (custodial signers, account abstraction, multisig) are in `references/security.md`.

## Similar Projects

Wafa's design borrows from what these projects do well:

- [Foundry `cast wallet`](https://book.getfoundry.sh/reference/cast/cast-wallet) — encrypted keystore CLI ergonomics; strict EIP-55 checksummed addresses before sends
- [lambdaclass/eth-agent](https://github.com/lambdaclass/eth-agent) — agent wallets with per-tx/per-hour/per-day spending limits and safety presets
- [Coinbase AgentKit / Agentic Wallets](https://github.com/coinbase/agentkit) — session caps and testnet-first key separation for agents
- [Turnkey](https://turnkey.com) — TEE-based policy-gated signing (the custodial upgrade path in `references/security.md`)

Unlike custodial agent wallets, Wafa keeps keys local to the machine running your agent — no third party, with the tradeoffs documented in `references/security.md`.

## Tech Stack

- [eth-account](https://eth-account.readthedocs.io/) — keys & signing
- [web3.py](https://web3py.readthedocs.io/) — chain interaction
- [PyYAML](https://pyyaml.org/) — config parsing

## Roadmap (future extensions)

- [ ] Non-EVM chains (Bitcoin / Solana)
- [ ] Custodial signers (Turnkey / Privy / Coinbase AgentKit)
- [ ] Account abstraction (ERC-4337 session keys)
- [ ] HTTP 402 / x402 payment negotiation
- [ ] Multi-account portfolio management, NFT queries
