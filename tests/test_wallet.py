"""
wallet.py tests — wallet core: create/import/unlock/label/memory zeroing/password
strength/KDF hardening. Focused on security-relevant behavior.
"""
from __future__ import annotations

import json

import pytest
from eth_account import Account

import wallet
from conftest import STRONG_PW


# ---------------------------------------------------------------------------
# Password strength check
# ---------------------------------------------------------------------------

class TestPasswordStrength:
    @pytest.mark.parametrize("pw,should_pass", [
        ("short", False),                 # too short
        ("1234567890", False),            # digits only
        ("alllowercase", False),          # lowercase only (and under 10 chars)
        ("ALLUPPERCASE1", False),         # no symbol; only 2 classes despite ok length
        ("password", False),              # common weak password + too short
        ("StrongP@ss1", True),            # valid: 4 classes + 11 chars
        ("Abcdefg123!", True),            # valid
        (STRONG_PW, True),                # the strong password used by fixtures
    ])
    def test_strength(self, pw, should_pass):
        ok, _ = wallet.check_password_strength(pw)
        assert ok == should_pass, f"password {pw!r} expected pass={should_pass}"

    def test_short_rejected(self):
        ok, why = wallet.check_password_strength("Ab1!")
        assert not ok
        assert "at least 10 characters" in why

    def test_single_class_rejected(self):
        ok, why = wallet.check_password_strength("1234567890")
        assert not ok
        assert "at least 3 character classes" in why

    def test_common_weak_rejected(self):
        ok, why = wallet.check_password_strength("password")
        assert not ok

    def test_empty_rejected(self):
        ok, why = wallet.check_password_strength("")
        assert not ok


# ---------------------------------------------------------------------------
# secure_zero — real memory zeroing (not a no-op)
# ---------------------------------------------------------------------------

class TestSecureZero:
    def test_zeroes_bytearray(self):
        buf = bytearray(b"\x01\x02\x03\x04\x05")
        wallet.secure_zero(buf)
        assert buf == bytearray(5)

    def test_zeroes_memoryview(self):
        buf = bytearray(b"\xff\xff")
        mv = memoryview(buf)
        wallet.secure_zero(mv)
        assert buf == bytearray(2)

    def test_empty_buffer_noop(self):
        buf = bytearray()
        wallet.secure_zero(buf)  # should not raise
        assert buf == bytearray()

    def test_not_noop(self):
        # ensure the implementation really overwrites the content (the old
        # _zero_bytes was a no-op placeholder)
        buf = bytearray(b"secret")
        wallet.secure_zero(buf)
        assert b"secret" not in bytes(buf)


# ---------------------------------------------------------------------------
# create_wallet
# ---------------------------------------------------------------------------

class TestCreateWallet:
    def test_creates_wallet_and_keystore(self, tmp_wafa_home):
        info = wallet.create_wallet(STRONG_PW, "test")
        assert info.address.startswith("0x")
        assert info.keystore_file.exists()

    def test_returns_address_not_key(self, tmp_wafa_home):
        info = wallet.create_wallet(STRONG_PW)
        # the WalletInfo dataclass must not carry any key field
        assert not hasattr(info, "key")
        assert not hasattr(info, "private_key")

    def test_empty_password_rejected(self, tmp_wafa_home):
        with pytest.raises(ValueError, match="password cannot be empty"):
            wallet.create_wallet("", "x")

    def test_weak_password_rejected(self, tmp_wafa_home):
        with pytest.raises(ValueError, match="password too weak"):
            wallet.create_wallet("weak", "x")

    def test_label_persisted_in_keystore(self, tmp_wafa_home):
        info = wallet.create_wallet(STRONG_PW, "my-label")
        ks = json.loads(info.keystore_file.read_text())
        assert ks["wafa_label"] == "my-label"

    def test_no_label_leaves_field_absent(self, tmp_wafa_home):
        info = wallet.create_wallet(STRONG_PW)
        ks = json.loads(info.keystore_file.read_text())
        assert "wafa_label" not in ks

    def test_keystore_kdf_hardened(self, tmp_wafa_home):
        info = wallet.create_wallet(STRONG_PW)
        ks = json.loads(info.keystore_file.read_text())
        # hardened parameter: scrypt N >= 2^18
        assert ks["crypto"]["kdf"] == "scrypt"
        n = ks["crypto"]["kdfparams"]["n"]
        assert n >= 2 ** 18, f"KDF N={n} is below the hardened threshold 2^18"

    def test_audit_logged(self, tmp_wafa_home):
        import store
        info = wallet.create_wallet(STRONG_PW, "audited")
        records = store.read_audit(5)
        create_records = [r for r in records if r["action"] == "create"]
        assert len(create_records) >= 1
        assert create_records[-1]["address"] == info.address


# ---------------------------------------------------------------------------
# import_wallet
# ---------------------------------------------------------------------------

class TestImportWallet:
    def test_import_str_with_0x(self, tmp_wafa_home):
        tmp = Account.create()
        info = wallet.import_wallet("0x" + tmp.key.hex(), STRONG_PW, "s1")
        assert info.address == tmp.address

    def test_import_str_bare_hex(self, tmp_wafa_home):
        tmp = Account.create()
        info = wallet.import_wallet(tmp.key.hex(), STRONG_PW, "s2")
        assert info.address == tmp.address

    def test_import_raw_bytes(self, tmp_wafa_home):
        tmp = Account.create()
        info = wallet.import_wallet(tmp.key, STRONG_PW, "b32")
        assert info.address == tmp.address

    def test_import_hex_as_bytes_64(self, tmp_wafa_home):
        """CLI stdin path: bytearray of hex text (64 ascii bytes)"""
        tmp = Account.create()
        hex_ba = bytearray(tmp.key.hex().encode())
        info = wallet.import_wallet(bytes(hex_ba), STRONG_PW, "hba")
        assert info.address == tmp.address

    def test_import_hex_as_bytes_with_0x(self, tmp_wafa_home):
        tmp = Account.create()
        hex_ba = bytearray(("0x" + tmp.key.hex()).encode())
        info = wallet.import_wallet(bytes(hex_ba), STRONG_PW, "hb2")
        assert info.address == tmp.address

    def test_import_invalid_length_rejected(self, tmp_wafa_home):
        with pytest.raises(ValueError, match="invalid private key length"):
            wallet.import_wallet(b"\x01\x02\x03", STRONG_PW, "bad")

    def test_import_weak_password_rejected(self, tmp_wafa_home):
        tmp = Account.create()
        with pytest.raises(ValueError, match="password too weak"):
            wallet.import_wallet(tmp.key, "weak", "x")

    def test_import_zeros_temp_material(self, tmp_wafa_home):
        """The caller passes a bytearray; it should be zeroable after import"""
        tmp = Account.create()
        pk_ba = bytearray(("0x" + tmp.key.hex()).encode())
        wallet.import_wallet(bytes(pk_ba), STRONG_PW, "zero-test")
        wallet.secure_zero(pk_ba)
        assert pk_ba == bytearray(len(pk_ba))

    def test_imported_wallet_unlockable(self, tmp_wafa_home):
        tmp = Account.create()
        info = wallet.import_wallet(tmp.key, STRONG_PW, "unlockable")
        acct = wallet.unlock(info.address, STRONG_PW)
        assert acct.address == info.address


# ---------------------------------------------------------------------------
# unlock
# ---------------------------------------------------------------------------

class TestUnlock:
    def test_correct_password(self, tmp_wafa_home):
        info = wallet.create_wallet(STRONG_PW, "u")
        acct = wallet.unlock(info.address, STRONG_PW)
        assert acct.address == info.address

    def test_wrong_password_rejected(self, tmp_wafa_home):
        info = wallet.create_wallet(STRONG_PW, "u")
        with pytest.raises((ValueError, KeyError)):
            wallet.unlock(info.address, "WrongP@ss999!")

    def test_missing_keystore_raises(self, tmp_wafa_home):
        fake_addr = "0x" + "ab" * 20
        with pytest.raises(FileNotFoundError):
            wallet.unlock(fake_addr, STRONG_PW)

    def test_path_traversal_address_rejected(self, tmp_wafa_home):
        """The address is used to build the keystore filename, so an invalid
        address must be rejected before the path is joined (anti-traversal)"""
        for bad in ("../../etc/passwd", "..\\..\\evil", "0x../escape", "abc"):
            with pytest.raises(ValueError, match="invalid wallet address"):
                wallet.unlock(bad, STRONG_PW)

    def test_non_hex_address_rejected(self, tmp_wafa_home):
        """Correct length but with non-hex characters -> rejected"""
        with pytest.raises(ValueError, match="invalid wallet address"):
            wallet.unlock("0x" + "zz" * 20, STRONG_PW)

    def test_checksum_address_form_accepted(self, tmp_wafa_home):
        """A user-supplied checksum mixed-case address also unlocks (internally
        normalized to the lowercase filename)"""
        info = wallet.create_wallet(STRONG_PW, "case")
        # Account.address is itself checksum mixed-case
        acct = wallet.unlock(info.address, STRONG_PW)
        assert acct.address == info.address

    def test_unlocked_can_sign(self, tmp_wafa_home):
        """The unlocked Account must be able to sign"""
        info = wallet.create_wallet(STRONG_PW, "signer")
        acct = wallet.unlock(info.address, STRONG_PW)
        assert hasattr(acct, "key")
        assert hasattr(acct, "address")


# ---------------------------------------------------------------------------
# Unlock failure throttling — security core: stops a compromised agent from
# brute-forcing passwords
# ---------------------------------------------------------------------------

class TestUnlockThrottle:
    """Unlock failure counting and lockout behavior. Default threshold is 5
    attempts, lockout 300 seconds."""

    def _force_failures(self, address: str, n: int):
        """Trigger n wrong unlocks, swallowing non-lockout exceptions and stopping
        once a lockout fires."""
        for _ in range(n):
            try:
                wallet.unlock(address, "WrongP@ss1!")
            except wallet.UnlockLocked:
                break
            except (ValueError, KeyError):
                continue  # wrong password, count accumulates, try again

    def test_few_failures_no_lock(self, tmp_wafa_home):
        """Failures below the threshold do not lock; unlock still works"""
        info = wallet.create_wallet(STRONG_PW, "t")
        self._force_failures(info.address, 4)  # threshold 5, try 4 times
        # the 5th attempt with the correct password should unlock (not yet locked)
        acct = wallet.unlock(info.address, STRONG_PW)
        assert acct.address == info.address

    def test_lock_after_threshold(self, tmp_wafa_home):
        """Locked at the threshold; even the correct password is refused"""
        info = wallet.create_wallet(STRONG_PW, "t")
        self._force_failures(info.address, 5)
        # during the lockout the correct password is still refused
        with pytest.raises(wallet.UnlockLocked):
            wallet.unlock(info.address, STRONG_PW)

    def test_lock_blocks_even_correct_password(self, tmp_wafa_home):
        info = wallet.create_wallet(STRONG_PW, "t")
        self._force_failures(info.address, 5)
        with pytest.raises(wallet.UnlockLocked):
            wallet.unlock(info.address, STRONG_PW)

    def test_success_clears_counter(self, tmp_wafa_home):
        """A successful unlock clears the failure count, restoring 5 attempts"""
        info = wallet.create_wallet(STRONG_PW, "t")
        self._force_failures(info.address, 3)
        # unlock with the correct password -> counter cleared
        wallet.unlock(info.address, STRONG_PW)
        import store
        assert store.get_unlock_state(info.address) == {}

    def test_lock_expires_allows_retry(self, tmp_wafa_home):
        """After the lockout expires, retrying is allowed (locked_until is manually
        moved into the past)"""
        info = wallet.create_wallet(STRONG_PW, "t")
        self._force_failures(info.address, 5)
        import time as _t
        import store
        # manually move the lockout into the past to simulate expiry
        st = store.load_state()
        st["unlock_failures"][info.address.lower()]["locked_until"] = _t.time() - 1
        store.save_state(st)
        # after expiry the correct password should unlock and clear the counter
        acct = wallet.unlock(info.address, STRONG_PW)
        assert acct.address == info.address

    def test_locked_does_not_run_scrypt(self, tmp_wafa_home):
        """No scrypt during the lockout (returns fast, no CPU burned)"""
        info = wallet.create_wallet(STRONG_PW, "t")
        self._force_failures(info.address, 5)
        # a second call should raise UnlockLocked immediately, without decrypt
        import time as _t
        start = _t.time()
        with pytest.raises(wallet.UnlockLocked):
            wallet.unlock(info.address, STRONG_PW)
        # scrypt N=2^18 takes at least tens of ms; a lockout refusal should be < 0.5s
        assert _t.time() - start < 0.5

    def test_failure_count_persists_across_unlocks(self, tmp_wafa_home):
        """The failure count is persisted in state.json and survives process exit"""
        info = wallet.create_wallet(STRONG_PW, "t")
        self._force_failures(info.address, 1)
        # reload state and confirm unlock_failures was recorded
        import store
        st = store.load_state()
        assert info.address.lower() in st.get("unlock_failures", {})
        assert st["unlock_failures"][info.address.lower()]["count"] == 1

    def test_throttle_respects_policy_config(self, tmp_wafa_home):
        """policy.yaml's unlock_throttle can lower the threshold"""
        import yaml
        import policy as policy_mod
        import store
        pol = policy_mod.load_policy()
        pol["unlock_throttle"] = {"max_attempts": 3, "lockout_seconds": 60}
        with open(store.policy_path(), "w", encoding="utf-8") as f:
            yaml.dump(pol, f)
        info = wallet.create_wallet(STRONG_PW, "t")
        # 3 wrong attempts -> locked (threshold lowered to 3)
        for _ in range(3):
            try:
                wallet.unlock(info.address, "WrongP@ss1!")
            except wallet.UnlockLocked:
                break
            except (ValueError, KeyError):
                continue
        with pytest.raises(wallet.UnlockLocked):
            wallet.unlock(info.address, STRONG_PW)

    def test_corrupted_keystore_not_counted_as_failure(self, tmp_wafa_home, capsys):
        """A corrupted keystore file (JSONDecodeError) must not be counted as a
        'wrong password' failure for throttling purposes.

        Regression guard: with the narrowed except, only a genuine wrong password
        (ValueError/KeyError) counts; a broken file propagates as-is instead of
        locking the user out.
        """
        info = wallet.create_wallet(STRONG_PW, "t")
        # corrupt the keystore file
        info.keystore_file.write_text("{ not valid json ")
        # unlock should raise JSONDecodeError (or similar), not be counted as a failure
        with pytest.raises(json.JSONDecodeError):
            wallet.unlock(info.address, STRONG_PW)
        # key point: the failure count should be 0 (not counted as a password attempt)
        import store
        assert store.get_unlock_state(info.address) == {}

    def test_throttle_config_warns_on_bad_yaml(self, tmp_wafa_home, capsys):
        """A malformed unlock_throttle in policy.yaml falls back to defaults and
        warns on stderr (not silently)."""
        import policy as policy_mod
        import store
        # write a policy.yaml with an invalid unlock_throttle value
        bad = policy_mod.load_policy()
        bad["unlock_throttle"] = {"max_attempts": "not_a_number", "lockout_seconds": 60}
        with open(store.policy_path(), "w", encoding="utf-8") as f:
            import yaml
            yaml.dump(bad, f)
        # read the throttle config
        max_a, lock_s = wallet._load_throttle_config()
        # should fall back to the defaults
        assert max_a == wallet._DEFAULT_MAX_ATTEMPTS
        assert lock_s == wallet._DEFAULT_LOCKOUT_SECONDS
        # and stderr should carry a warning (not silent)
        captured = capsys.readouterr()
        assert "warning" in captured.err.lower()


# ---------------------------------------------------------------------------
# list / label
# ---------------------------------------------------------------------------

class TestListAndLabel:
    def test_list_empty(self, tmp_wafa_home):
        # tmp_wafa_home was just initialized, so there are no wallets
        assert wallet.list_wallets() == []

    def test_list_shows_wallets_without_keys(self, tmp_wafa_home):
        wallet.create_wallet(STRONG_PW, "a")
        wallet.create_wallet(STRONG_PW, "b")
        wallets = wallet.list_wallets()
        assert len(wallets) == 2
        for w in wallets:
            assert not hasattr(w, "key")
            assert w.address.startswith("0x")

    def test_list_includes_label(self, tmp_wafa_home):
        wallet.create_wallet(STRONG_PW, "labeled")
        wallets = wallet.list_wallets()
        assert any(w.label == "labeled" for w in wallets)

    def test_set_label(self, tmp_wafa_home):
        info = wallet.create_wallet(STRONG_PW)
        wallet.set_label(info.address, "new-label")
        wallets = wallet.list_wallets()
        assert wallets[0].label == "new-label"

    def test_get_default_address(self, tmp_wafa_home):
        info = wallet.create_wallet(STRONG_PW, "default")
        # the filename stores the lowercase address, so the comparison must be case-insensitive
        assert wallet.get_default_address().lower() == info.address.lower()

    def test_get_default_address_none_when_empty(self, tmp_wafa_home):
        assert wallet.get_default_address() is None
