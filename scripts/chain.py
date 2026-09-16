"""
Wafa chain interaction — balance queries, gas/fee estimation, signed broadcast
transfers (native coin + ERC-20).

Uses the web3.py v6+ API (snake_case, raw_transaction).
All chain parameters come from config.yaml; Base is the default.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from web3 import Web3
from web3.exceptions import ContractLogicError, TimeExhausted, TransactionNotFound

import i18n
from erc20 import ERC20_ABI, Token
from store import get_chain_config, load_config

# ---------------------------------------------------------------------------
# Bilingual message catalog (English default, Chinese secondary)
# ---------------------------------------------------------------------------

i18n.register("chain", {
    "rpc_unreachable": {
        "en": "cannot connect to RPC for chain '{chain}': {url}",
        "zh": "无法连接到链 '{chain}' 的 RPC: {url}",
    },
    "chain_id_mismatch": {
        "en": "chain ID mismatch: RPC returned {actual}, config expects {expected}; please check the rpc_url for '{chain}' in config.yaml",
        "zh": "链 ID 不匹配: RPC 返回 {actual}, 配置为 {expected}。请检查 config.yaml 中 '{chain}' 的 rpc_url。",
    },
    "invalid_recipient": {
        "en": "invalid recipient address: {to}",
        "zh": "非法收款地址: {to}",
    },
    "checksum_mismatch": {
        "en": "recipient address EIP-55 checksum mismatch (likely a typo): {to}; please verify the address character by character, or re-paste it in all lowercase",
        "zh": "收款地址 EIP-55 校验和不符(疑似抄写错误): {to}。请逐字核对地址, 或改用全小写形式重新粘贴。",
    },
    "token_call_failed": {
        "en": "token contract call failed (address may not be ERC-20): {e}",
        "zh": "调用代币合约失败(地址可能不是 ERC-20): {e}",
    },
})

t = i18n.t


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------

def connect(chain: str | None = None) -> tuple[Web3, dict]:
    """Connect to the RPC of the given chain; return (w3, chain_config)."""
    config = load_config()
    cc = get_chain_config(config, chain)
    w3 = Web3(Web3.HTTPProvider(cc["rpc_url"]))
    if not w3.is_connected():
        raise ConnectionError(t("chain.rpc_unreachable", chain=chain or config.get('default_chain'), url=cc['rpc_url']))
    # Verify the chainId matches, so a misconfigured RPC cannot slip through
    actual_id = w3.eth.chain_id
    if actual_id != cc["chain_id"]:
        raise ValueError(
            t("chain.chain_id_mismatch", actual=actual_id, expected=cc["chain_id"], chain=chain)
        )
    return w3, cc


# ---------------------------------------------------------------------------
# Address validation and amount conversion — the front line before send()
# ---------------------------------------------------------------------------

def validate_recipient(to_address: str) -> str:
    """
    Validate the recipient address and return its checksum form.

    Rules (EIP-55, consistent with tools such as Foundry cast):
      - malformed → reject
      - mixed case with a mismatching checksum → reject (the address is almost
        certainly mistyped, and a transfer to it is lost forever)
      - all-lowercase / all-uppercase (no checksum information carried) →
        accept and normalize to the checksum address
    """
    if not Web3.is_address(to_address):
        raise ValueError(t("chain.invalid_recipient", to=to_address))
    has_lower = any(c.islower() for c in to_address)
    has_upper = any(c.isupper() for c in to_address)
    if has_lower and has_upper:
        # Mixed case = claims to carry an EIP-55 checksum, so it must match exactly
        if not Web3.is_checksum_address(to_address):
            raise ValueError(
                t("chain.checksum_mismatch", to=to_address)
            )
    return Web3.to_checksum_address(to_address)


def to_base_units(amount_human: float, decimals: int) -> int:
    """
    Exact conversion of a human-readable amount → smallest unit.

    Decimal is mandatory rather than float: float(0.1) is really
    0.1000000000000000055…, so multiplying it by 10^18 yields values like
    100000000000000008; Decimal(str(x)) is exact. These amounts are arithmetic
    on real money, where even a one-smallest-unit error is unacceptable.
    """
    units = Decimal(str(amount_human)) * (Decimal(10) ** int(decimals))
    return int(units)


# ---------------------------------------------------------------------------
# Balance queries
# ---------------------------------------------------------------------------

@dataclass
class Balance:
    address: str
    chain: str
    symbol: str
    amount: float          # human-readable units
    raw: int               # raw integer (wei / smallest unit)
    is_token: bool = False
    token_address: str | None = None


def get_native_balance(w3: Web3, address: str, chain_config: dict) -> Balance:
    """Query the native coin (ETH/MATIC) balance."""
    raw = w3.eth.get_balance(Web3.to_checksum_address(address))
    decimals = chain_config.get("native_decimals", 18)
    amount = raw / (10 ** decimals)
    return Balance(
        address=address,
        chain=chain_config.get("native_symbol", "ETH"),
        symbol=chain_config.get("native_symbol", "ETH"),
        amount=amount,
        raw=raw,
    )


def get_token_balance(w3: Web3, address: str, token_address: str, chain_config: dict) -> Balance:
    """Query an ERC-20 token balance."""
    checksum_token = Web3.to_checksum_address(token_address)
    checksum_owner = Web3.to_checksum_address(address)
    contract = w3.eth.contract(address=checksum_token, abi=ERC20_ABI)
    try:
        raw = contract.functions.balanceOf(checksum_owner).call()
        decimals = contract.functions.decimals().call()
        symbol = contract.functions.symbol().call()
    except ContractLogicError as e:
        raise ValueError(t("chain.token_call_failed", e=e))
    amount = raw / (10 ** decimals)
    return Balance(
        address=address,
        chain=chain_config.get("native_symbol", "?"),
        symbol=symbol,
        amount=amount,
        raw=raw,
        is_token=True,
        token_address=token_address,
    )


# ---------------------------------------------------------------------------
# Fee estimation
# ---------------------------------------------------------------------------

@dataclass
class FeeEstimate:
    gas_limit: int
    max_priority_fee_per_gas: int   # wei
    max_fee_per_gas: int            # wei
    total_cost_wei: int             # gas_limit * max_fee_per_gas (upper bound)

    def human_cost_eth(self, decimals: int = 18) -> float:
        return self.total_cost_wei / (10 ** decimals)


def estimate_fee(w3: Web3, from_addr: str, to: str, data: str = "0x", value: int = 0) -> FeeEstimate:
    """Estimate gas and EIP-1559 fees."""
    from_ck = Web3.to_checksum_address(from_addr)
    to_ck = Web3.to_checksum_address(to)
    # Estimate the gas limit
    gas_limit = w3.eth.estimate_gas({
        "from": from_ck,
        "to": to_ck,
        "value": value,
        "data": data,
    })
    # EIP-1559 fees
    try:
        priority = w3.eth.max_priority_fee
    except Exception:
        priority = Web3.to_wei(1, "gwei")
    latest = w3.eth.get_block("latest")
    base_fee = latest.get("baseFeePerGas", Web3.to_wei(1, "gwei"))
    # maxFee = 2 * baseFee + priority (the common two-fold buffer)
    max_fee = 2 * base_fee + priority
    total = gas_limit * max_fee
    return FeeEstimate(
        gas_limit=gas_limit,
        max_priority_fee_per_gas=priority,
        max_fee_per_gas=max_fee,
        total_cost_wei=total,
    )


# ---------------------------------------------------------------------------
# Transfers — the unified send() interface
# ---------------------------------------------------------------------------

@dataclass
class Receipt:
    """On-chain outcome after sending. status is the only field needing branching.

    status:  "success" — mined and executed successfully (receipt.status == 1)
             "failed"  — mined but execution reverted (receipt.status == 0)
             "pending" — broadcast but unconfirmed within receipt_timeout
    tx_hash:      transaction hash (0x...)
    block_number: block number once mined; None while pending
    gas_used:     gas actually consumed; None while pending
    explorer_url: block explorer link (derived from chain_config)
    """
    status: str
    tx_hash: str
    block_number: int | None = None
    gas_used: int | None = None
    explorer_url: str | None = None

    @property
    def ok(self) -> bool:
        """Whether the transfer is confirmed successful (status == 'success' only)."""
        return self.status == "success"


def send(
    w3: Web3,
    chain_config: dict,
    from_account: Any,            # eth_account.Account (has .address and .key)
    to_address: str,
    amount_human: float,
    token: Token | None = None,
    gas_multiplier: float = 1.1,
    receipt_timeout: int = 30,
) -> Receipt:
    """Send the native coin or an ERC-20 token. Sign locally, broadcast, wait for the receipt, return the on-chain outcome.

    Absorbs: address validation, precision conversion, fee estimation, tx
    construction, signing, broadcasting, receipt waiting.
    The private key never reaches the RPC — signing is local only.

    token=None sends the native coin; token=Token(...) sends an ERC-20.

    Error model:
      - failure before broadcast (invalid address, signing failure, rejected
        broadcast) → raises
      - on-chain outcome after broadcast → returns Receipt(status):
          success / failed (on-chain revert) / pending (timed out unconfirmed)
    """
    # Address validation (at the seam, so every caller is protected):
    # mixed case with a mismatching checksum → reject (EIP-55, guards against
    # mistyped addresses)
    to_ck = validate_recipient(to_address)

    from_ck = Web3.to_checksum_address(from_account.address)

    # Build the tx dict — native and token paths differ, but the second half
    # (sign + broadcast + receipt) is shared
    if token is None:
        tx = _build_native_tx(w3, chain_config, from_ck, to_ck, amount_human, gas_multiplier)
    else:
        tx = _build_token_tx(w3, chain_config, from_ck, to_ck, amount_human, token, gas_multiplier)

    return _sign_broadcast_await(w3, tx, from_account, chain_config, receipt_timeout)


def _build_native_tx(
    w3: Web3,
    chain_config: dict,
    from_ck: str,
    to_ck: str,
    amount_human: float,
    gas_multiplier: float,
) -> dict:
    """Build an EIP-1559 native coin transaction dict."""
    decimals = chain_config.get("native_decimals", 18)
    value = to_base_units(amount_human, decimals)
    fee = estimate_fee(w3, from_ck, to_ck, value=value)
    gas_limit = int(fee.gas_limit * gas_multiplier)
    # pending-pool count: avoids nonce collisions when an agent sends several
    # txs back to back (using latest would reuse the same nonce)
    nonce = w3.eth.get_transaction_count(from_ck, "pending")
    return {
        "type": 2,  # EIP-1559
        "chainId": chain_config["chain_id"],
        "from": from_ck,
        "to": to_ck,
        "value": value,
        "nonce": nonce,
        "gas": gas_limit,
        "maxFeePerGas": fee.max_fee_per_gas,
        "maxPriorityFeePerGas": fee.max_priority_fee_per_gas,
    }


def _build_token_tx(
    w3: Web3,
    chain_config: dict,
    from_ck: str,
    to_ck: str,
    amount_human: float,
    token: Token,
    gas_multiplier: float,
) -> dict:
    """Build an ERC-20 transfer transaction dict.

    Use contract.functions.transfer(...).build_transaction to obtain the
    calldata plus default fields, then fill in the nonce explicitly (providers
    differ in whether build_transaction auto-fills the nonce), and finally
    apply the gas uplift.
    """
    value = to_base_units(amount_human, token.decimals)
    token_ck = Web3.to_checksum_address(token.address)
    contract = w3.eth.contract(address=token_ck, abi=ERC20_ABI)
    tx = contract.functions.transfer(to_ck, value).build_transaction({"from": from_ck})
    # build_transaction does not guarantee a nonce is filled in — add it
    # explicitly (from the pending pool, to avoid collisions on rapid-fire sends)
    if "nonce" not in tx:
        tx["nonce"] = w3.eth.get_transaction_count(from_ck, "pending")
    tx["gas"] = int(tx["gas"] * gas_multiplier)
    return tx


def _sign_broadcast_await(
    w3: Web3,
    tx: dict,
    from_account: Any,
    chain_config: dict,
    receipt_timeout: int,
) -> Receipt:
    """Sign + broadcast + wait for the receipt. The shared second half of send().

    Failure before broadcast (signing/broadcast) → raises.
    After broadcast: receipt.status==1 → success; ==0 → failed; timeout → pending.
    """
    signed = w3.eth.account.sign_transaction(tx, from_account.key)
    tx_hash_bytes = w3.eth.send_raw_transaction(signed.raw_transaction)
    tx_hash = tx_hash_bytes.hex()
    if not tx_hash.startswith("0x"):
        tx_hash = "0x" + tx_hash
    explorer_url = f"{chain_config.get('explorer', '')}/tx/{tx_hash}".strip() or None

    try:
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash_bytes, timeout=receipt_timeout)
    except TimeExhausted:
        return Receipt(
            status="pending",
            tx_hash=tx_hash,
            explorer_url=explorer_url,
        )

    if receipt.status == 1:
        status = "success"
    else:
        status = "failed"

    return Receipt(
        status=status,
        tx_hash=tx_hash,
        block_number=receipt.blockNumber,
        gas_used=receipt.gasUsed,
        explorer_url=explorer_url,
    )
