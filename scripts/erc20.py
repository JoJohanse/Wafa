"""
Wafa ERC-20 module — token identification, ABI, reference resolution.

Resolves the --token argument (alias or contract address) into a Token value
object for chain.send() and balance queries. It eliminates the footgun in
store.resolve_token that hardcoded decimals:6 for unknown addresses: an
unknown address now queries decimals() on chain, and raises if that fails.

Resolution priority:
  1. config alias match (usdc)      → Token(address, decimals) read from config, no chain query
  2. config address match (0x...)   → same as above
  3. unknown 0x... address          → query on-chain decimals() → Token(address, decimals)
                                      chain query fails → ValueError("not a valid ERC-20 contract")
  4. does not look like an address  → None
"""

from __future__ import annotations

from dataclasses import dataclass

from web3 import Web3
from web3.exceptions import ContractLogicError

import i18n

# ---------------------------------------------------------------------------
# Bilingual message catalog (English default, Chinese secondary)
# ---------------------------------------------------------------------------

i18n.register("erc20", {
    "not_erc20": {
        "en": "address is not a valid ERC-20 contract (cannot read decimals): {address} — {e}",
        "zh": "地址不是有效的 ERC-20 合约(无法读取 decimals): {address} — {e}",
    },
})

t = i18n.t

# Minimal ERC-20 ABI: balanceOf / decimals / symbol / transfer
ERC20_ABI = [
    {
        "constant": True,
        "inputs": [{"name": "owner", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"name": "", "type": "uint256"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "constant": True,
        "inputs": [],
        "name": "decimals",
        "outputs": [{"name": "", "type": "uint8"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "constant": True,
        "inputs": [],
        "name": "symbol",
        "outputs": [{"name": "", "type": "string"}],
        "stateMutability": "view",
        "type": "function",
    },
    {
        "constant": False,
        "inputs": [
            {"name": "to", "type": "address"},
            {"name": "amount", "type": "uint256"},
        ],
        "name": "transfer",
        "outputs": [{"name": "", "type": "bool"}],
        "stateMutability": "nonpayable",
        "type": "function",
    },
]


@dataclass
class Token:
    """On-chain identity of an ERC-20 token, used by chain.send().

    address:  contract address (checksum or lowercase; send converts it)
    decimals: precision (for human amount → smallest unit conversion)
    """
    address: str
    decimals: int


def resolve(w3: Web3, config: dict, chain: str, token_ref: str) -> Token | None:
    """Resolve the --token argument into a Token value object.

    token_ref may be an alias (e.g. 'usdc') or a contract address (0x...).
    None means it is neither in config nor address-shaped; a failed chain query
    for an unknown address raises ValueError.
    """
    if not token_ref:
        return None
    token_ref = token_ref.lower()
    tokens = config.get("tokens", {}).get(chain, {})

    # 1. alias match
    if token_ref in tokens:
        info = tokens[token_ref]
        return Token(address=info["address"], decimals=info.get("decimals", 6))

    # 2. address match (case-insensitive)
    for info in tokens.values():
        if isinstance(info, dict) and info.get("address", "").lower() == token_ref:
            return Token(address=info["address"], decimals=info.get("decimals", 6))

    # 3. unknown address — query on-chain decimals(), no more hardcoded 6
    if token_ref.startswith("0x") and len(token_ref) == 42:
        return _resolve_from_chain(w3, token_ref)

    # 4. not address-shaped
    return None


def _resolve_from_chain(w3: Web3, token_address: str) -> Token:
    """Query on-chain decimals() for an unknown contract address and build a Token.

    Raises ValueError if the address is not a valid ERC-20 contract (no
    decimals function).
    """
    checksum = Web3.to_checksum_address(token_address)
    contract = w3.eth.contract(address=checksum, abi=ERC20_ABI)
    try:
        decimals = contract.functions.decimals().call()
    except (ContractLogicError, Exception) as e:
        raise ValueError(
            t("erc20.not_erc20", address=token_address, e=e)
        )
    return Token(address=token_address, decimals=decimals)
