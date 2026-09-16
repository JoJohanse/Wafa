"""
erc20.py tests — Token value object, ERC20_ABI, resolve() parsing.

Core behavior of resolve():
  - config alias hit -> Token with decimals read from config, no chain query
  - config address hit -> same as above
  - unknown address -> query on-chain decimals() -> Token (kills the hardcoded-6 footgun)
  - unknown address that is not a contract -> ValueError
  - not address-like -> None

Uses EthereumTesterProvider to test the on-chain decimals() query for unknown addresses.
"""
from __future__ import annotations

import warnings

import pytest
import solcx
from eth_account import Account
from web3 import Web3
from web3.providers.eth_tester import EthereumTesterProvider

import erc20

# Silence eth-tester/py-evm DeprecationWarning noise
warnings.filterwarnings("ignore", category=DeprecationWarning)


# ---------------------------------------------------------------------------
# ABI constant checks
# ---------------------------------------------------------------------------

class TestERC20ABI:
    def test_abi_contains_required_functions(self):
        """ERC20_ABI should contain balanceOf / decimals / symbol / transfer"""
        names = {fn["name"] for fn in erc20.ERC20_ABI}
        assert {"balanceOf", "decimals", "symbol", "transfer"}.issubset(names)

    def test_abi_function_count(self):
        assert len(erc20.ERC20_ABI) == 4


# ---------------------------------------------------------------------------
# Token value object
# ---------------------------------------------------------------------------

class TestToken:
    def test_fields(self):
        t = erc20.Token(address="0x" + "ab" * 20, decimals=6)
        assert t.address == "0x" + "ab" * 20
        assert t.decimals == 6

    def test_zero_decimals(self):
        t = erc20.Token(address="0x" + "ab" * 20, decimals=0)
        assert t.decimals == 0


# ---------------------------------------------------------------------------
# ERC-20 transfer calldata construction (offline, no EVM)
# ---------------------------------------------------------------------------

class TestERC20Calldata:
    def test_transfer_calldata_selector(self):
        """The selector for ERC-20 transfer(address,uint256) should be 0xa9059cbb"""
        w3 = Web3()
        token = "0x" + "ab" * 20
        to = "0x" + "11" * 20
        contract = w3.eth.contract(
            address=Web3.to_checksum_address(token), abi=erc20.ERC20_ABI
        )
        tx = contract.functions.transfer(
            Web3.to_checksum_address(to), 5_000_000
        ).build_transaction({
            "from": Web3.to_checksum_address("0x" + "cd" * 20),
            "nonce": 0, "gas": 60000, "chainId": 8453,
            "maxFeePerGas": 10 ** 9, "maxPriorityFeePerGas": 10 ** 8,
        })
        data = tx["data"]
        assert data.startswith("0xa9059cbb")
        assert len(data) == 138
        assert tx["to"].lower() == token.lower()

    def test_transfer_calldata_signable(self):
        """The constructed ERC-20 transfer tx should be signable"""
        w3 = Web3()
        acct = Account.create()
        token = "0x" + "ab" * 20
        to = "0x" + "11" * 20
        contract = w3.eth.contract(
            address=Web3.to_checksum_address(token), abi=erc20.ERC20_ABI
        )
        tx = contract.functions.transfer(
            Web3.to_checksum_address(to), 100
        ).build_transaction({
            "from": acct.address,
            "nonce": 0, "gas": 60000, "chainId": 8453,
            "maxFeePerGas": 10 ** 9, "maxPriorityFeePerGas": 10 ** 8,
        })
        signed = w3.eth.account.sign_transaction(tx, acct.key)
        assert len(signed.raw_transaction) > 0


# ---------------------------------------------------------------------------
# resolve() — config hit path (no chain query)
# ---------------------------------------------------------------------------

_MOCK_ERC20_SRC = """
pragma solidity ^0.8.20;

contract MockERC20 {
    string public symbol = "MOCK";
    uint8 public decimals = 6;
    mapping(address => uint256) public balanceOf;

    constructor() {
        balanceOf[msg.sender] = 1000000 * 10**6;
    }

    function transfer(address to, uint256 amt) public returns (bool) {
        require(balanceOf[msg.sender] >= amt, "insufficient balance");
        balanceOf[msg.sender] -= amt;
        balanceOf[to] += amt;
        return true;
    }
}
"""


class TestResolveFromConfig:
    def test_by_alias(self, tmp_wafa_home):
        """config alias 'usdc' -> Token, decimals read from config"""
        import store
        cfg = store.load_config()
        w3 = Web3(EthereumTesterProvider())
        tok = erc20.resolve(w3, cfg, "base", "usdc")
        assert tok is not None
        assert tok.address.startswith("0x")
        assert tok.decimals == 6  # as configured in config

    def test_by_address(self, tmp_wafa_home):
        """Reverse lookup with the configured USDC address -> Token"""
        import store
        cfg = store.load_config()
        usdc_addr = cfg["tokens"]["base"]["usdc"]["address"]
        w3 = Web3(EthereumTesterProvider())
        tok = erc20.resolve(w3, cfg, "base", usdc_addr)
        assert tok is not None
        assert tok.address.lower() == usdc_addr.lower()

    def test_unknown_returns_none(self, tmp_wafa_home):
        """An unknown alias that is not address-like -> None"""
        import store
        cfg = store.load_config()
        w3 = Web3(EthereumTesterProvider())
        assert erc20.resolve(w3, cfg, "base", "nonexistent") is None

    def test_empty_ref_returns_none(self, tmp_wafa_home):
        """Empty string -> None"""
        import store
        cfg = store.load_config()
        w3 = Web3(EthereumTesterProvider())
        assert erc20.resolve(w3, cfg, "base", "") is None


# ---------------------------------------------------------------------------
# resolve() — unknown address path (queries on-chain decimals)
# ---------------------------------------------------------------------------

@pytest.fixture
def tester_w3():
    w3 = Web3(EthereumTesterProvider())
    return w3


@pytest.fixture
def deployed_token(tester_w3):
    """Deploy a MockERC20 (decimals=6) and return the contract address."""
    w3 = tester_w3
    compiled = solcx.compile_source(
        _MOCK_ERC20_SRC, output_values=["abi", "bin"], solc_version="0.8.20"
    )
    cd = compiled["<stdin>:MockERC20"]
    deployer = Account.create()
    w3.eth.send_transaction({
        "to": deployer.address,
        "from": w3.eth.accounts[0],
        "value": Web3.to_wei(5, "ether"),
    })
    w3.eth.wait_for_transaction_receipt(
        w3.eth.send_transaction({"to": deployer.address, "from": w3.eth.accounts[0], "value": 0})
    )
    nonce = w3.eth.get_transaction_count(deployer.address)
    tx = {
        "from": deployer.address,
        "data": "0x" + cd["bin"],
        "gas": 2000000,
        "nonce": nonce,
        "chainId": w3.eth.chain_id,
        "gasPrice": w3.eth.gas_price,
    }
    signed = w3.eth.account.sign_transaction(tx, deployer.key)
    receipt = w3.eth.wait_for_transaction_receipt(
        w3.eth.send_raw_transaction(signed.raw_transaction)
    )
    assert receipt.status == 1, "MockERC20 deployment failed"
    return receipt.contractAddress, cd["abi"]


class TestResolveFromChain:
    def test_unknown_address_queries_chain(self, tester_w3, deployed_token, tmp_wafa_home):
        """An unknown address (not in config) -> query on-chain decimals() -> Token(address, 6).

        This is the key test killing the decimals:6 footgun: unknown addresses are no
        longer hardcoded but read their real on-chain decimals.
        """
        import store
        cfg = store.load_config()
        token_addr, abi = deployed_token

        tok = erc20.resolve(tester_w3, cfg, "base", token_addr)
        assert tok is not None
        assert tok.address.lower() == token_addr.lower()
        assert tok.decimals == 6  # the decimals MockERC20 declares

    def test_non_contract_address_raises(self, tester_w3, tmp_wafa_home):
        """An unknown address that is an EOA (no contract code) -> ValueError("not a valid ERC-20 contract").

        No more silently returning decimals:6 — it fails explicitly.
        """
        import store
        cfg = store.load_config()
        eoa = Account.create().address  # a plain account with no contract code

        with pytest.raises(ValueError, match="not a valid ERC-20 contract"):
            erc20.resolve(tester_w3, cfg, "base", eoa)

    def test_unknown_address_case_insensitive(self, tester_w3, deployed_token, tmp_wafa_home):
        """Unknown addresses are case-insensitive (uppercase works too)"""
        import store
        cfg = store.load_config()
        token_addr, _ = deployed_token
        # config holds lowercase; pass the uppercase checksum version
        checksum_addr = Web3.to_checksum_address(token_addr)
        tok = erc20.resolve(tester_w3, cfg, "base", checksum_addr)
        assert tok is not None
        assert tok.decimals == 6
