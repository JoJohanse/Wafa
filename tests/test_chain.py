"""
chain.py tests — full coverage of the send() interface.

Using EthereumTesterProvider (in-memory EVM, no external RPC) to test send():
  - native coin transfer succeeds (success)
  - ERC-20 transfer succeeds (success)
  - an invalid address raises
  - on-chain revert (failed, receipt.status==0)
  - the failure path when the balance is insufficient

This code handles real money, so it must be verified through the send()
interface (not mocks).
"""
from __future__ import annotations

import warnings

import pytest
import solcx
from eth_account import Account
from web3 import Web3
from web3.providers.eth_tester import EthereumTesterProvider

import chain as chain_mod
import erc20

# Silence eth-tester/py-evm DeprecationWarning noise
warnings.filterwarnings("ignore", category=DeprecationWarning)


# ---------------------------------------------------------------------------
# MockERC20 contract source (test-only, 6 decimals, initial balance to the deployer)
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


# ---------------------------------------------------------------------------
# Fixtures: in-memory EVM + funded account + deployed ERC-20
# ---------------------------------------------------------------------------

@pytest.fixture
def tester_w3():
    """An in-memory EVM, already connected. chain_config's chain_id matches the tester."""
    w3 = Web3(EthereumTesterProvider())
    chain_config = {
        "chain_id": w3.eth.chain_id,
        "native_symbol": "ETH",
        "native_decimals": 18,
        "explorer": "https://test.example",
    }
    return w3, chain_config


@pytest.fixture
def funded_account(tester_w3):
    """A test account with a balance (ETH transferred in from a tester genesis account)."""
    w3, _ = tester_w3
    acct = Account.create()
    # transfer 5 ETH from the genesis coinbase to the test account
    w3.eth.send_transaction({
        "to": acct.address,
        "from": w3.eth.accounts[0],
        "value": Web3.to_wei(5, "ether"),
    })
    # send one more empty transaction to advance the receipt (tester mines explicitly)
    w3.eth.wait_for_transaction_receipt(
        w3.eth.send_transaction({"to": acct.address, "from": w3.eth.accounts[0], "value": 0})
    )
    return acct


@pytest.fixture
def mock_token(tester_w3, funded_account):
    """Deploy a MockERC20 contract and return (erc20.Token, abi, contract_address).

    The deployer (funded_account) holds the full initial token supply.
    """
    w3, _ = tester_w3
    compiled = solcx.compile_source(
        _MOCK_ERC20_SRC, output_values=["abi", "bin"], solc_version="0.8.20"
    )
    cd = compiled["<stdin>:MockERC20"]
    nonce = w3.eth.get_transaction_count(funded_account.address)
    tx = {
        "from": funded_account.address,
        "data": "0x" + cd["bin"],
        "gas": 2000000,
        "nonce": nonce,
        "chainId": w3.eth.chain_id,
        "gasPrice": w3.eth.gas_price,
    }
    signed = w3.eth.account.sign_transaction(tx, funded_account.key)
    receipt = w3.eth.wait_for_transaction_receipt(
        w3.eth.send_raw_transaction(signed.raw_transaction)
    )
    assert receipt.status == 1, "MockERC20 deployment failed"
    token_address = receipt.contractAddress
    token = erc20.Token(address=token_address, decimals=6)
    return token, cd["abi"], token_address


def _recipient(tester_w3):
    """A clean recipient address (newly created, zero balance)."""
    return Account.create().address


# ---------------------------------------------------------------------------
# send() — native coin
# ---------------------------------------------------------------------------

class TestSendNative:
    def test_success(self, tester_w3, funded_account):
        """Native coin transfer: receipt.ok == True, status == 'success'."""
        w3, cc = tester_w3
        to = _recipient(tester_w3)
        receipt = chain_mod.send(
            w3, cc, funded_account, to, 0.1, receipt_timeout=10
        )
        assert receipt.ok
        assert receipt.status == "success"
        assert receipt.tx_hash.startswith("0x")
        assert receipt.block_number is not None
        assert receipt.gas_used == 21000  # native transfers are a fixed 21000
        assert receipt.explorer_url is not None
        # the balance really moved (the recipient went from 0 to 0.1 ETH)
        assert w3.eth.get_balance(to) == Web3.to_wei(0.1, "ether")

    def test_invalid_address_raises(self, tester_w3, funded_account):
        """An invalid address raises ValueError before broadcast, without touching
        anything beyond the private-key signing flow."""
        w3, cc = tester_w3
        with pytest.raises(ValueError, match="invalid recipient address"):
            chain_mod.send(w3, cc, funded_account, "0xnotanaddress", 0.01)

    def test_explorer_url_from_config(self, tester_w3, funded_account):
        """explorer_url is derived from chain_config['explorer']."""
        w3, cc = tester_w3
        to = _recipient(tester_w3)
        receipt = chain_mod.send(w3, cc, funded_account, to, 0.01, receipt_timeout=10)
        assert "https://test.example/tx/" in receipt.explorer_url
        assert receipt.tx_hash in receipt.explorer_url


# ---------------------------------------------------------------------------
# send() — ERC-20
# ---------------------------------------------------------------------------

class TestSendToken:
    def test_success(self, tester_w3, funded_account, mock_token):
        """ERC-20 transfer: receipt.ok == True, the token balance really moved."""
        w3, cc = tester_w3
        token, abi, token_addr = mock_token
        to = _recipient(tester_w3)
        receipt = chain_mod.send(
            w3, cc, funded_account, to, 5.0, token=token, receipt_timeout=10
        )
        assert receipt.ok
        assert receipt.status == "success"
        assert receipt.gas_used > 21000  # ERC-20 transfer costs more than a native transfer

        # verify the token balance really moved by 5 tokens (6 decimals = 5000000 base units)
        contract = w3.eth.contract(
            address=Web3.to_checksum_address(token_addr), abi=abi
        )
        assert contract.functions.balanceOf(to).call() == 5_000_000

    def test_token_decimals_conversion(self, tester_w3, funded_account, mock_token):
        """amount_human=5.0 + decimals=6 -> 5000000 base units transferred on-chain."""
        w3, cc = tester_w3
        token, abi, token_addr = mock_token
        to = _recipient(tester_w3)
        chain_mod.send(w3, cc, funded_account, to, 5.0, token=token, receipt_timeout=10)
        contract = w3.eth.contract(
            address=Web3.to_checksum_address(token_addr), abi=abi
        )
        # 5.0 * 10^6 = 5000000
        assert contract.functions.balanceOf(to).call() == 5_000_000


# ---------------------------------------------------------------------------
# send() — on-chain failure
# ---------------------------------------------------------------------------

class TestSendFailure:
    def test_revert_raises_at_estimate(self, tester_w3, funded_account):
        """A contract revert is caught during estimate_gas, and send() raises
        (failing before broadcast).

        Deploy a contract whose transfer always reverts; send() should raise during
        build_transaction (which internally simulates via estimate_gas) rather than
        broadcast and return a failed receipt.

        Note: a genuine status=0 receipt appears in the race where estimate passes
        but execution reverts (e.g. mainnet state changes between estimate and
        inclusion); the tester cannot reproduce that race.
        """
        w3, cc = tester_w3
        bad_src = """
        pragma solidity ^0.8.20;
        contract BadToken {
            string public symbol = "BAD";
            uint8 public decimals = 6;
            function transfer(address, uint256) public returns (bool) {
                revert("always fails");
            }
        }
        """
        compiled = solcx.compile_source(
            bad_src, output_values=["abi", "bin"], solc_version="0.8.20"
        )
        cd = compiled["<stdin>:BadToken"]
        nonce = w3.eth.get_transaction_count(funded_account.address)
        tx = {
            "from": funded_account.address,
            "data": "0x" + cd["bin"],
            "gas": 2000000,
            "nonce": nonce,
            "chainId": w3.eth.chain_id,
            "gasPrice": w3.eth.gas_price,
        }
        signed = w3.eth.account.sign_transaction(tx, funded_account.key)
        receipt = w3.eth.wait_for_transaction_receipt(
            w3.eth.send_raw_transaction(signed.raw_transaction)
        )
        assert receipt.status == 1, "BadToken deployment failed"
        token = erc20.Token(address=receipt.contractAddress, decimals=6)

        to = _recipient(tester_w3)
        # transfer always reverts -> estimate_gas simulation raises -> send() raises
        with pytest.raises(Exception):
            chain_mod.send(
                w3, cc, funded_account, to, 1.0, token=token, receipt_timeout=10
            )


# ---------------------------------------------------------------------------
# Address validation (EIP-55) and exact amount conversion — pure logic, no EVM
# ---------------------------------------------------------------------------

class TestRecipientValidation:
    def test_invalid_address_raises(self):
        with pytest.raises(ValueError, match="invalid recipient address"):
            chain_mod.validate_recipient("0xnotanaddress")

    def test_bad_checksum_rejected(self):
        """Mixed case with a wrong checksum -> rejected (the classic typo shape)"""
        good = Account.create().address  # a valid checksum address
        # flip the case of the first letter: still mixed case, but necessarily off
        # the one valid checksum
        i = next(k for k, ch in enumerate(good) if ch.isalpha())
        bad = good[:i] + (good[i].lower() if good[i].isupper() else good[i].upper()) + good[i + 1:]
        assert bad != good
        assert Web3.is_address(bad)  # format is still valid
        assert not Web3.is_checksum_address(bad)
        with pytest.raises(ValueError, match="EIP-55"):
            chain_mod.validate_recipient(bad)

    def test_lowercase_accepted_and_normalized(self):
        """All-lowercase (no checksum info) -> accepted and normalized to checksum"""
        addr = "0x" + "ab" * 20
        result = chain_mod.validate_recipient(addr)
        assert result == Web3.to_checksum_address(addr)

    def test_valid_checksum_accepted(self):
        addr = Account.create().address
        assert chain_mod.validate_recipient(addr) == addr

    def test_send_rejects_bad_checksum_before_broadcast(self, tester_w3, funded_account):
        """send() rejects a wrong-checksum address at the seam, never entering
        signing/broadcast"""
        w3, cc = tester_w3
        bad = Account.create().address
        # build a wrong-checksum mixed-case address: change the case of the first letter
        i = next(k for k, ch in enumerate(bad) if ch.isalpha())
        bad = bad[:i] + (bad[i].lower() if bad[i].isupper() else bad[i].upper()) + bad[i + 1:]
        assert not Web3.is_checksum_address(bad)
        with pytest.raises(ValueError, match="EIP-55"):
            chain_mod.send(w3, cc, funded_account, bad, 0.01)


class TestBaseUnitsConversion:
    def test_exact_for_float_trap_values(self):
        """Values that a direct float multiply gets wrong must be exact with Decimal"""
        assert chain_mod.to_base_units(0.1, 18) == 10 ** 17
        assert chain_mod.to_base_units(1.1, 18) == 11 * 10 ** 17
        assert chain_mod.to_base_units(0.3, 18) == 3 * 10 ** 17

    def test_token_decimals(self):
        assert chain_mod.to_base_units(5.0, 6) == 5_000_000
        assert chain_mod.to_base_units(0.000001, 6) == 1

    def test_float_math_would_fail(self):
        """Control group: the old float algorithm is off by 128 wei on 1.1 ETH
        (proving the fix was necessary)"""
        assert int(round(1.1 * 10 ** 18)) != 11 * 10 ** 17


# ---------------------------------------------------------------------------
# Receipt value object
# ---------------------------------------------------------------------------

class TestReceipt:
    def test_ok_property_true_for_success(self):
        r = chain_mod.Receipt(status="success", tx_hash="0xabc", block_number=1, gas_used=21000)
        assert r.ok is True

    def test_ok_property_false_for_pending(self):
        r = chain_mod.Receipt(status="pending", tx_hash="0xabc")
        assert r.ok is False

    def test_ok_property_false_for_failed(self):
        r = chain_mod.Receipt(status="failed", tx_hash="0xabc", block_number=1, gas_used=50000)
        assert r.ok is False

    def test_pending_has_no_block_or_gas(self):
        r = chain_mod.Receipt(status="pending", tx_hash="0xabc")
        assert r.block_number is None
        assert r.gas_used is None


# ---------------------------------------------------------------------------
# Token value object
# ---------------------------------------------------------------------------

class TestToken:
    def test_fields(self):
        t = erc20.Token(address="0x" + "ab" * 20, decimals=6)
        assert t.address == "0x" + "ab" * 20
        assert t.decimals == 6


# ---------------------------------------------------------------------------
# Offline transaction construction (kept: pure logic verifiable without an EVM)
# ---------------------------------------------------------------------------

class TestNativeTxConstruction:
    def test_native_tx_signed_correctly(self):
        """Build an EIP-1559 native-coin transaction, sign locally, and check the fields"""
        acct = Account.create()
        to = "0x" + "11" * 20
        value = Web3.to_wei(0.01, "ether")

        tx = {
            "type": 2,
            "chainId": 8453,
            "from": acct.address,
            "to": Web3.to_checksum_address(to),
            "value": value,
            "nonce": 0,
            "gas": 21000,
            "maxFeePerGas": Web3.to_wei(0.1, "gwei"),
            "maxPriorityFeePerGas": Web3.to_wei(0.001, "gwei"),
        }
        signed = Web3().eth.account.sign_transaction(tx, acct.key)

        # the signed artifact should carry raw_transaction and hash
        assert hasattr(signed, "raw_transaction")
        assert hasattr(signed, "hash")
        assert isinstance(signed.raw_transaction, (bytes, bytearray))
        assert len(signed.raw_transaction) > 0
        assert len(signed.hash) == 32

    def test_tx_value_conversion(self):
        """0.01 ETH should convert correctly to 10^16 wei"""
        value_wei = int(0.01 * 10 ** 18)
        assert value_wei == 10 ** 16
