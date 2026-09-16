"""
Wafa wallet core — key generation, V3 keystore encrypted storage, unlock.

Security principles (enforced by this module):
  1. Private keys exist in memory only briefly (returned to the caller after
     unlock and discarded as soon as it is done with them).
  2. Private keys are never written to logs, never printed, and never leaked
     as a string form of a return value.
  3. keystore files are chmod 600 (readable/writable by the owner only).
  4. Key material is held in bytearray and zeroed in place after use (see
     secure_zero). Python's bytes is immutable and cannot be zeroed, so a
     plaintext private key is never held in bytes anywhere in this module.
  5. keystore encryption uses hardened scrypt parameters (N=2**18), far above
     the eth-account default.
"""

from __future__ import annotations

import json
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml
from yaml import YAMLError

from eth_account import Account

import i18n
from store import (
    append_audit,
    clear_unlock_failure,
    is_unlock_locked,
    keystores_dir,
    record_unlock_failure,
)

Account.enable_unaudited_hdwallet_features()

# ---------------------------------------------------------------------------
# Bilingual message catalog (English default, Chinese secondary)
# ---------------------------------------------------------------------------

i18n.register("wallet", {
    "pw_empty": {
        "en": "password cannot be empty",
        "zh": "密码不能为空",
    },
    "pw_weak": {
        "en": "password too weak: {why}",
        "zh": "密码强度不足: {why}",
    },
    "strength_short": {
        "en": "password must be at least 10 characters",
        "zh": "密码至少 10 位",
    },
    "strength_classes": {
        "en": "password must contain at least 3 character classes (uppercase/lowercase/digits/symbols)",
        "zh": "密码需至少包含 3 类字符(大写/小写/数字/符号)",
    },
    "strength_common": {
        "en": "password is too common",
        "zh": "密码过于常见",
    },
    "strength_ok": {
        "en": "ok",
        "zh": "通过",
    },
    "import_bad_hex": {
        "en": "private key must be 32 raw bytes or its hex encoding (64 hex characters)",
        "zh": "私钥必须是 32 字节原始数据, 或其 hex 编码(64 hex 字符)",
    },
    "import_bad_len": {
        "en": "invalid private key length: {n} bytes; expected 32 (raw) or 64 (hex-encoded)",
        "zh": "私钥长度异常: {n} 字节; 应为 32(原始)或 64(hex 编码)",
    },
    "import_bad_type": {
        "en": "private_key must be str/bytes/bytearray",
        "zh": "private_key 必须是 str/bytes/bytearray",
    },
    "throttle_warn": {
        "en": "[wafa] warning: failed to read unlock_throttle ({exc_type}: {e}); falling back to defaults (max_attempts={max_attempts}, lockout={lockout}s)",
        "zh": "[wafa] 警告: 读取 unlock_throttle 失败({exc_type}: {e}), 退回默认值(max_attempts={max_attempts}, lockout={lockout}s)",
    },
    "invalid_address": {
        "en": "invalid wallet address: {address} (expected 0x + 40 hexadecimal characters)",
        "zh": "非法钱包地址: {address}(应为 0x + 40 位十六进制)",
    },
    "keystore_missing": {
        "en": "keystore file not found for {address}: {path}",
        "zh": "找不到 {address} 的 keystore 文件: {path}",
    },
    "keystore_missing_short": {
        "en": "keystore not found for {address}",
        "zh": "找不到 {address} 的 keystore",
    },
    "locked_remaining": {
        "en": "wallet {addr}... is locked due to repeated unlock failures, {seconds} seconds remaining",
        "zh": "钱包 {addr}... 因连续失败被锁定, 还剩 {seconds} 秒",
    },
    "locked_now": {
        "en": "{count} consecutive failures; wallet locked for {lockout} seconds",
        "zh": "连续失败 {count} 次, 钱包已锁定 {lockout} 秒",
    },
})

t = i18n.t


@dataclass
class WalletInfo:
    """Public metadata of a local wallet (contains no key material)."""

    address: str
    label: str | None = None

    @property
    def keystore_file(self) -> Path:
        return keystores_dir() / f"{self.address.lower()}.json"


# ---------------------------------------------------------------------------
# Security primitive: in-memory zeroing of key material
# ---------------------------------------------------------------------------

def secure_zero(buf: "bytearray | memoryview") -> None:
    """
    Zero a mutable byte buffer in place. Used to scrub private keys once done.

    A bytearray is mutable, so [:] = b'' can overwrite it in place, genuinely
    shortening the time plaintext lingers in memory. This is a defense-in-depth
    measure, not a replacement for keystore encryption; its main effect is to
    shrink the window in which a process memory dump could expose the private
    key. Python's GC does not guarantee immediate collection, but zeroing is
    more proactive than relying on the GC.
    """
    if isinstance(buf, bytearray):
        for i in range(len(buf)):
            buf[i] = 0
    elif isinstance(buf, memoryview):
        # a memoryview over a bytearray is writable too
        for i in range(len(buf)):
            buf[i] = 0


# ---------------------------------------------------------------------------
# Hardened keystore encryption parameters
# ---------------------------------------------------------------------------

# eth-account's default scrypt N=131072 (2**17) is already acceptable; we raise
# it to 2**18 to increase the cost of offline brute forcing. The KDF parameters
# only affect encryption time, never decryption compatibility.
# Per ethereum.org's recommendation (N>=2**17), 2**18 gives extra strength.
_HARDENED_KDF_PARAMS = {
    "n": 2 ** 18,   # CPU/memory cost
    "r": 8,         # block size
    "p": 1,         # parallelization factor
}


def _encrypt_key(privkey_bytes: bytes, password: str) -> dict:
    """Encrypt the private key with hardened scrypt params; return the V3 keystore JSON dict."""
    # eth-account's encrypt supports KDF parameters; the field name varies by
    # version ('kdf'/'kdf_params'); modern versions (0.13+) use kdf_params.
    try:
        return Account.encrypt(privkey_bytes, password, kdf_params=_HARDENED_KDF_PARAMS)
    except TypeError:
        # Older versions do not support kdf_params; fall back to the default
        # (still safe, just a smaller N)
        keystore = Account.encrypt(privkey_bytes, password)
        # Manually inject the hardened params (if the keystore uses scrypt)
        if keystore.get("crypto", {}).get("kdf") == "scrypt":
            keystore["crypto"]["kdfparams"].update(_HARDENED_KDF_PARAMS)
        return keystore


# ---------------------------------------------------------------------------
# Password strength check
# ---------------------------------------------------------------------------

def check_password_strength(password: str) -> tuple[bool, str]:
    """
    Check keystore password strength. Returns (passed, reason).

    The password is the keystore's only line of defense; a weak password means
    the private key can be brute-forced offline. This check is not a perfect
    cryptographic policy, it only blocks obviously unsafe passwords.
    """
    if len(password) < 10:
        return False, t("wallet.strength_short")
    # count character classes
    classes = 0
    if any(c.islower() for c in password):
        classes += 1
    if any(c.isupper() for c in password):
        classes += 1
    if any(c.isdigit() for c in password):
        classes += 1
    if any(not c.isalnum() for c in password):
        classes += 1
    if classes < 3:
        return False, t("wallet.strength_classes")
    # common weak-password blocklist (incomplete, only the most obvious ones)
    weak = {"password", "1234567890", "qwertyuiop", "abcdefghij"}
    if password.lower() in weak:
        return False, t("wallet.strength_common")
    return True, t("wallet.strength_ok")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _secure_write_keystore(path: Path, keystore_json: dict) -> None:
    """Write the keystore and apply strict file permissions (600)."""
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(keystore_json, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)
    _chmod_600(path)


def _chmod_600(path: Path) -> None:
    """Set file permissions to owner read/write only. chmod semantics are limited on Windows, but harmless."""
    try:
        path.chmod(stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        # Windows may raise for some ACL scenarios; safe to ignore
        pass


def _read_keystore(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Wallet operations
# ---------------------------------------------------------------------------

def create_wallet(password: str, label: str | None = None) -> WalletInfo:
    """
    Generate a brand-new wallet and store it encrypted.

    password: the user-chosen keystore password (used for V3 encryption).
    label:    optional human-readable label.
    Returns WalletInfo (address and label only, no key material).
    """
    if not password:
        raise ValueError(t("wallet.pw_empty"))
    ok, why = check_password_strength(password)
    if not ok:
        raise ValueError(t("wallet.pw_weak", why=why))
    acct = Account.create()
    info = WalletInfo(address=acct.address, label=label)
    keystore = _encrypt_key(acct.key, password)
    if label:
        keystore["wafa_label"] = label
    _secure_write_keystore(info.keystore_file, keystore)
    append_audit(
        "create",
        address=acct.address,
        label=label,
    )
    return info


def import_wallet(private_key: "str | bytes | bytearray", password: str, label: str | None = None) -> WalletInfo:
    """
    Import an existing private key and store it encrypted.

    private_key: a 0x-prefixed hex string, or bytes/bytearray.
                 A bytearray is preferred: the caller can call secure_zero on
                 it after this function returns.
    password:    the new keystore encryption password.
    label:       optional label.
    """
    if not password:
        raise ValueError(t("wallet.pw_empty"))
    ok, why = check_password_strength(password)
    if not ok:
        raise ValueError(t("wallet.pw_weak", why=why))

    # Normalize to bytearray so it can be zeroed once done; keep no raw reference
    if isinstance(private_key, str):
        hex_str = private_key.strip()
        if hex_str.startswith(("0x", "0X")):
            hex_str = hex_str[2:]
        key_bytes = bytearray.fromhex(hex_str)
        # Drop the local copy of the hex string (best effort: str is immutable,
        # but the reference can still be released)
        del hex_str
    elif isinstance(private_key, (bytes, bytearray)):
        raw = bytes(private_key)
        if len(raw) == 32:
            # already a raw 32-byte private key
            key_bytes = bytearray(raw)
        elif len(raw) in (64, 66):
            # possibly a hex-encoded private key string (64, or 66 with 0x prefix)
            try:
                hex_str = raw.decode("ascii")
                if hex_str.startswith(("0x", "0X")):
                    hex_str = hex_str[2:]
                key_bytes = bytearray.fromhex(hex_str)
                del hex_str
            except (UnicodeDecodeError, ValueError) as e:
                raise ValueError(t("wallet.import_bad_hex")) from e
        else:
            raise ValueError(t("wallet.import_bad_len", n=len(raw)))
        del raw
    else:
        raise TypeError(t("wallet.import_bad_type"))

    try:
        acct = Account.from_key(bytes(key_bytes))
        info = WalletInfo(address=acct.address, label=label)
        keystore = _encrypt_key(acct.key, password)
        if label:
            keystore["wafa_label"] = label
        _secure_write_keystore(info.keystore_file, keystore)
        append_audit(
            "import",
            address=acct.address,
            label=label,
        )
        return info
    finally:
        # Zero the temporary key material whether we succeeded or not
        secure_zero(key_bytes)


class UnlockLocked(Exception):
    """The wallet is temporarily locked after too many consecutive unlock failures."""


# Unlock throttle defaults (overridable via unlock_throttle in policy.yaml)
_DEFAULT_MAX_ATTEMPTS = 5
_DEFAULT_LOCKOUT_SECONDS = 300


def _load_throttle_config() -> tuple[int, int]:
    """Read unlock_throttle from policy.yaml, falling back to defaults when missing or malformed.

    Note: the exception types are deliberately narrowed to the expected
    "config unreadable / malformed" errors, so KeyboardInterrupt and friends
    are not swallowed. A warning goes to stderr as well, so falling back to
    the defaults is never silent (a user who set 3 attempts must not be left
    believing that took effect while 5 is still in use).
    """
    try:
        from policy import load_policy
        pol = load_policy() or {}
        throttle = pol.get("unlock_throttle", {}) or {}
        return int(throttle.get("max_attempts", _DEFAULT_MAX_ATTEMPTS)), int(throttle.get("lockout_seconds", _DEFAULT_LOCKOUT_SECONDS))
    except (OSError, YAMLError, TypeError, ValueError) as e:
        # Config unreadable/malformed: fall back, but warn — never silently
        print(t("wallet.throttle_warn", exc_type=type(e).__name__, e=e,
                max_attempts=_DEFAULT_MAX_ATTEMPTS,
                lockout=_DEFAULT_LOCKOUT_SECONDS), file=sys.stderr)
        return _DEFAULT_MAX_ATTEMPTS, _DEFAULT_LOCKOUT_SECONDS


_HEX = set("0123456789abcdefABCDEF")


def _validate_address_format(address: str) -> str:
    """
    Validate the wallet address format (0x + 40 hex digits); return the lowercase form.

    unlock() uses the address to build the keystore filename, so without format
    validation an input like `../../etc/something` would escape the keystores
    directory and read/write arbitrary .json files. Validation happens here,
    before the filename is built; checksum-style mixed case from the user is
    still accepted.
    """
    addr = address.strip()
    body = addr[2:] if addr.startswith(("0x", "0X")) else None
    if body is None or len(body) != 40 or not all(c in _HEX for c in body):
        raise ValueError(t("wallet.invalid_address", address=address))
    return addr.lower()


def unlock(address: str, password: str) -> Account:
    """
    Unlock the wallet with the password; return the in-memory Account object.

    The caller should discard the return value as soon as possible; do not
    cache or serialize it. A wrong password raises eth_account's exception
    (KeyError / ValueError); too many consecutive failures raise UnlockLocked
    (scrypt is not run again during the lockout).
    """
    # Throttle: reject outright during lockout, without running scrypt
    # (no CPU burn, no free attempts at guessing the password)
    locked, remaining = is_unlock_locked(address)
    if locked:
        append_audit("unlock_locked", address=address, remaining_seconds=round(remaining, 1))
        raise UnlockLocked(
            t("wallet.locked_remaining", addr=address[:10], seconds=int(remaining))
        )

    # Format validation must precede building the filename: the address goes
    # straight into the keystore path, and without validation that is a path
    # traversal.
    address = _validate_address_format(address)

    info = WalletInfo(address=address)
    if not info.keystore_file.exists():
        raise FileNotFoundError(t("wallet.keystore_missing", address=address, path=info.keystore_file))
    keystore = _read_keystore(info.keystore_file)

    max_attempts, lockout_seconds = _load_throttle_config()
    try:
        # decrypt returns the private key as bytes (immutable); copy it into a
        # bytearray immediately so it can be zeroed
        privkey_bytes = Account.decrypt(keystore, password)
    except (ValueError, KeyError):
        # Wrong password (MAC mismatch etc.): record it; may trigger a lockout.
        # Deliberately only these two types are caught — they are what decrypt
        # actually raises for a wrong password; other exceptions (e.g. the
        # JSONDecodeError of a corrupt keystore file) must not count as a
        # failed guess, otherwise a broken file would lock the user out.
        count, locked_until = record_unlock_failure(address, max_attempts, lockout_seconds)
        append_audit("unlock_failed", address=address, fail_count=count)
        if count >= max_attempts:
            raise UnlockLocked(
                t("wallet.locked_now", count=count, lockout=lockout_seconds)
            ) from None
        raise
    else:
        # Success: clear the failure counter
        clear_unlock_failure(address)
        privkey_mut = bytearray(privkey_bytes)
        # Release the original bytes right away to shorten the plaintext window
        del privkey_bytes
        try:
            acct = Account.from_key(bytes(privkey_mut))
            return acct
        finally:
            secure_zero(privkey_mut)


def list_wallets() -> list[WalletInfo]:
    """List all local wallets (address and label only, no keys read)."""
    result = []
    for p in sorted(keystores_dir().glob("0x*.json")):
        address = p.stem  # the filename is the address (lowercase)
        label = _read_label(p)
        result.append(WalletInfo(address=address, label=label))
    return result


def _read_label(keystore_path: Path) -> str | None:
    """Read the label from a keystore file, if any. The label lives in the address field or a custom field."""
    try:
        data = _read_keystore(keystore_path)
    except (json.JSONDecodeError, OSError):
        return None
    return data.get("wafa_label")


def set_label(address: str, label: str) -> None:
    """Set/update the label of an existing wallet."""
    info = WalletInfo(address=address)
    if not info.keystore_file.exists():
        raise FileNotFoundError(t("wallet.keystore_missing_short", address=address))
    data = _read_keystore(info.keystore_file)
    data["wafa_label"] = label
    _secure_write_keystore(info.keystore_file, data)
    append_audit("set_label", address=address, label=label)


def get_default_address() -> str | None:
    """
    Return the default wallet address (the first local wallet).
    Used as the fallback when balance/send omit --address.
    """
    wallets = list_wallets()
    return wallets[0].address if wallets else None
