# Wafa Security Notes

> 🌐 Language / 语言: **English** (this file) · [中文](security_zh.md)

This document covers advanced security topics. SKILL.md already covers the red lines that must be observed in day-to-day use; this file fills in the underlying rationale and directions for extension.
Read it on demand — you do not need to load it before every command.

## 1. Threat Model and Current Defenses

### 1.1 Private Key Leakage

**Threat**: once a private key leaks, the assets are stolen immediately and irreversibly.

**Current defenses**:
- Private keys are encrypted with the V3 keystore standard (scrypt KDF + AES-128-CTR + MAC); the password is held by the user.
- **Hardened keystore KDF parameters**: scrypt N=2^18 (262144), r=8, p=1 — far above the eth-account defaults, substantially raising the cost of an offline brute-force attack.
- **Enforced password strength**: passwords are validated on create/import (≥10 characters, ≥3 character classes, blocklist of common weak passwords); weak passwords are rejected outright.
- **In-memory zeroing of key material**: private keys are always held in a `bytearray` and overwritten in place via `secure_zero()` after use (`bytes` is immutable and cannot be zeroed, so it is avoided throughout). Both `unlock()` and `import_wallet()` zero their temporary material in a `finally` block.
- **Private keys are never command-line arguments**: the `import` subcommand reads the private key from stdin (getpass), so it is not exposed in shell history, the process list, or system logs.
- **Address format validation before file access**: before using an address to build a keystore file path, `unlock()` validates that it must be `0x` + 40 hex digits — blocking path traversal such as `--address ../../etc/x` from reading arbitrary JSON files.
- Keystore file permissions are set to 600 (owner read/write only); the `~/.wafa/` and `keystores/` directories are 700; **`config.yaml`, `policy.yaml`, `state.json`, and `audit.log` are likewise tightened to 600** (the config hints at RPC keys, and the state holds financial-activity data).
- A private key exists in memory only briefly after `unlock()`, is discarded immediately after use, and is never written to disk, printed, or logged.
- The password is entered via `getpass` (interactive stdin), never as a command-line argument.

**Limitation**: Python's GC does not guarantee immediate collection of dereferenced objects; `secure_zero` can only zero the `bytearray` we explicitly hold, and it cannot wipe copies made inside the interpreter (such as the short-lived copy inside `Account.from_key`). This is an inherent tradeoff of a locally custodied wallet; for higher security requirements, see the custodial signer options in Section 3 (where the private key never enters the agent process).

### 1.2 Mistakes / a Runaway Agent

**Threat**: an AI agent misinterprets intent or is injected with malicious instructions and initiates an unauthorized large transfer; or it is induced to call `send` in a loop to repeatedly probe the keystore password (a local online brute-force attack).

**Current defenses (policy engine + unlock throttling)**:
- Per-transaction limit and daily-cumulative limit: even if the agent runs amok, the loss is bounded.
- Rate limiting: prevents high-frequency transfer spam.
- Recipient whitelist (optional): constrains where funds can flow.
- Purpose/reason requirement: forces a paper trail.
- kill_switch: an emergency stop switch.
- **Unlock-failure throttling**: after consecutive wrong passwords reach a threshold (default 5 attempts, adjustable via `unlock_throttle` in `policy.yaml`), the wallet is locked for some seconds (default 300 s). During the lockout, unlocks are refused and **scrypt is not run**, so there is neither a chance to guess the password nor CPU spent. A successful unlock resets the counter. The state is persisted in `state.json` and survives restarts.
- Audit log: every action (including rejected ones and unlock failures/lockouts) is recorded for after-the-fact investigation.
- **Audit hash chain**: each audit record contains `prev_hash` (pointing to the previous entry in the chain) and `hash` (SHA-256 of this entry's content), forming a chained structure. `wafa audit verify` (i.e. `store.verify_audit_chain()`) detects any in-place tampering, deletion, or insertion — any change will raise an error at the broken link or at the content-hash mismatch.
  - **Limitation**: the chain head (first entry) has no trusted anchor, so in theory an attacker could replace the entire chain wholesale (which requires recomputing all hashes at the same time). This is **defense in depth** (making single-point tampering detectable and raising its cost), not cryptographic anti-forgery. A real anchor would require periodically writing the chain-head hash to an independent trusted location (e.g. another service, or a paper record).

**These are "application-layer soft guardrails"**: they reject before signing. Stronger "on-chain hard constraints" are covered in Section 3.

There are also two input defenses before a transfer (at the `chain.send()` seam, so every caller is protected):

- **Enforced EIP-55 checksums** (a practice consistent with tools like Foundry cast): if a recipient address is mixed-case, its checksum must match strictly, otherwise it is rejected — a mixed-case address with a bad checksum is the typical shape of a "mis-copied address", and a mis-copied address = permanently lost funds. All-lowercase or all-uppercase addresses (which carry no checksum information) are accepted and normalized.
- **Exact amount conversion**: converting a human amount to the smallest unit uses `Decimal(str(x))` rather than direct float multiplication. The float expression `1.1 * 10^18` is off by +128 wei; calculations on real money should not be off by a single smallest unit.
- **Pending-pool nonce**: transaction nonces are taken from the pending pool rather than latest, so an agent firing several transactions in a row will not collide and reuse a nonce.

### 1.3 RPC Trust

**Threat**: a malicious or compromised RPC node can forge balances and misreport transaction status; API keys written into the config file leak along with backups/sync.

**Current defenses**:
- Transactions are signed locally and then broadcast as raw transactions (`send_raw_transaction`); the private key never goes to the RPC.
- On connecting to transfer, the chainId is verified to match the config, preventing misconfiguration.
- **`rpc_url` supports environment-variable expansion**: write `https://base-mainnet.g.alchemy.com/v2/${ALCHEMY_API_KEY}` in the config so the key is injected via an environment variable and is not stored in cleartext in `config.yaml` (referencing an unset variable raises a clear error before connecting).

**Recommendation**: in production, use a trusted private RPC (Alchemy/Infura/QuickNode); do not handle large amounts over public endpoints.

## 2. Passwords and Backups

- **The keystore password is one of the keys to your funds.** Losing the password with no private-key backup = permanently lost funds.
- **Back up the keystore file offline**: keep a safe backup of `~/.wafa/keystores/*.json` (encrypted USB drive, password-manager attachment, etc.).
- **Password strength**: at least 16 characters, including upper and lower case + digits + symbols. Use a password manager to generate and store it.
- **Do not keep the keystore and the password in the same place.**

## 3. Advanced Security Directions (Future Extensions)

When the amount of funds grows or you deploy to a cloud production agent, a local keystore is no longer sufficient. Optional upgrade paths:

### 3.1 Custodial Signers (MPC / TEE)

Keep the private key out of the agent process entirely and instead send requests to a signing service:

- **Turnkey**: keys are generated and used for signing inside [AWS Nitro Enclaves (TEE)](https://aws.amazon.com/blogs/web3/building-secure-verifiable-blockchain-key-management-on-aws-nitro-enclaves-at-turnkey/), with a policy-gated API.
- **Privy Agentic Wallets**: embedded wallets designed for agents, with built-in policy controls.
- **Coinbase AgentKit**: MPC-secured wallets + programmable session caps.

The agent holds a `wallet_address + api_key + permissions` instead of the private key itself.

### 3.2 Account Abstraction (ERC-4337)

Push "policy" down from the application layer to the contract layer, so that even a tampered config cannot bypass it:

- On-chain per-transaction/daily-cumulative limits (enforced by the contract).
- Method whitelisting (only specific functions of specific contracts are allowed).
- Time locks (leaving a window for intervention).
- Gas sponsorship (a Paymaster, letting the agent pay Gas in USDC).
- Session keys (temporary authorization that can be revoked).

### 3.3 Multi-sig

Use a multisig wallet such as Gnosis Safe for large amounts; Wafa acts as only one of the signers, and transactions take effect only with additional confirmation.

## 4. Incident Response

- **Suspected compromise**: immediately set `kill_switch: true` in `policy.yaml`, then move the funds to a new wallet.
- **Unusual transfer detected**: check `~/.wafa/audit.log`, locate the tx hash, and verify it in a block explorer.
- **Abnormal agent behavior**: hit kill_switch first, then investigate the policy config and the logs.

## 5. Compliance Notes

Crypto transfers carry KYC/AML and tax-reporting requirements that vary by jurisdiction. The compliance boundaries of autonomous AI-agent payments are still evolving. Consult legal counsel before a production deployment, especially where stablecoins and fiat on/off-ramps are involved.
