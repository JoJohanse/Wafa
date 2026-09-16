"""
Wafa storage layer — path management, config read/write, state tracking, audit log.

Every module obtains storage locations and reads/writes state through this file,
guaranteeing consistent behavior across platforms (Windows/Unix).
This module never touches any key material.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

import yaml

import i18n

i18n.register("store", {
    "unknown_template": {
        "en": "unknown template kind: {kind}",
        "zh": "未知模板类型: {kind}",
    },
    "env_unset": {
        "en": (
            "config references environment variable ${{{name}}}, but it is not set; "
            "please export {name}=... and retry, or write the full rpc_url into "
            "config.yaml"
        ),
        "zh": "配置引用了环境变量 ${{{name}}}, 但它未设置。请 export {name}=... 后重试, 或把完整 rpc_url 写进 config.yaml。",
    },
    "chain_undefined": {
        "en": (
            "chain '{chain}' is not defined in the chains section of config.yaml; "
            "available: {chains_list}"
        ),
        "zh": "链 '{chain}' 未在 config.yaml 的 chains 中定义。可用: {chains_list}",
    },
    "config_missing": {
        "en": "config.yaml does not exist; run init first: {path}",
        "zh": "config.yaml 不存在, 请先运行 init: {path}",
    },
    "lang_unsupported": {
        "en": "unsupported language: {lang}; available: {available}",
        "zh": "不支持的语言: {lang}; 可用: {available}",
    },
    "init_exists": {
        "en": "  already exists, skipped: {dest}",
        "zh": "  已存在, 跳过: {dest}",
    },
    "init_created": {
        "en": "  created: {dest}",
        "zh": "  已生成: {dest}",
    },
    "init_missing_tpl": {
        "en": "  [warning] template missing, skipped: {dest}",
        "zh": "  [警告] 模板缺失, 跳过: {dest}",
    },
    "audit_no_log": {
        "en": "log does not exist; treated as intact",
        "zh": "日志不存在, 视为完整",
    },
    "audit_read_failed": {
        "en": "read failed: {e}",
        "zh": "读取失败: {e}",
    },
    "audit_bad_json": {
        "en": "line {i} is not valid JSON",
        "zh": "第{i}行不是合法 JSON",
    },
    "audit_prev_broken": {
        "en": "line {i} prev_hash chain broken: expected {expected}..., got {actual}...",
        "zh": "第{i}行 prev_hash 断链: 期望 {expected}..., 实际 {actual}...",
    },
    "audit_tampered": {
        "en": "line {i} hash does not match content (tampered)",
        "zh": "第{i}行 hash 与内容不符(被篡改)",
    },
    "audit_intact": {
        "en": "chain intact",
        "zh": "链完整",
    },
})

t = i18n.t

# ---------------------------------------------------------------------------
# Path management
# ---------------------------------------------------------------------------

# The data directory can be overridden via an environment variable (useful for
# tests and multiple instances)
_WAFA_DIR_ENV = "WAFA_HOME"
_DEFAULT_DIR_NAME = ".wafa"


def _chmod_700(p: Path) -> None:
    """Restrict a directory to owner-only read/write/execute (700). Semantics are
    limited on Windows, but harmless."""
    import stat as _stat
    try:
        p.chmod(_stat.S_IRWXU)
    except OSError:
        pass


def wafa_home() -> Path:
    """Return the Wafa data root (~/.wafa), creating it if missing.

    The directory is set to mode 700 (owner-only access) because it holds the
    encrypted keystore, config, state and audit log — all sensitive financial
    data.
    """
    env = os.environ.get(_WAFA_DIR_ENV)
    home = Path(env) if env else Path.home() / _DEFAULT_DIR_NAME
    home.mkdir(parents=True, exist_ok=True)
    _chmod_700(home)
    return home


def keystores_dir() -> Path:
    d = wafa_home() / "keystores"
    d.mkdir(parents=True, exist_ok=True)
    _chmod_700(d)
    return d


def config_path() -> Path:
    return wafa_home() / "config.yaml"


def policy_path() -> Path:
    return wafa_home() / "policy.yaml"


def state_path() -> Path:
    return wafa_home() / "state.json"


def audit_path() -> Path:
    return wafa_home() / "audit.log"


# Templates shipped with the repository (relative to this file: scripts/store.py)
_REPO_ROOT = Path(__file__).resolve().parent.parent
_TEMPLATES = {
    "config": _REPO_ROOT / "config" / "config.example.yaml",
    "policy": _REPO_ROOT / "config" / "policy.example.yaml",
}


def template_path(kind: str) -> Path:
    """Return the path of a config template shipped with the repository."""
    if kind not in _TEMPLATES:
        raise KeyError(t("store.unknown_template", kind=kind))
    return _TEMPLATES[kind]


# ---------------------------------------------------------------------------
# Config read/write
# ---------------------------------------------------------------------------

_DEFAULT_CONFIG = {
    # UI language for all user-facing messages ("en" or "zh");
    # i18n reads this key directly from config.yaml (see i18n._language_from_config)
    "language": i18n.DEFAULT_LANGUAGE,
    "default_chain": "base",
    "chains": {
        "base": {
            "chain_id": 8453,
            "rpc_url": "https://mainnet.base.org",
            "explorer": "https://basescan.org",
            "native_symbol": "ETH",
            "native_decimals": 18,
        }
    },
    "tokens": {},
    "tx_defaults": {"gas_multiplier": 1.1, "receipt_timeout": 120},
}


def load_config() -> dict:
    """Load config.yaml; if it does not exist, return the built-in defaults so the
    CLI never crashes from a missing config."""
    p = config_path()
    if not p.exists():
        return _DEFAULT_CONFIG.copy()
    with open(p, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    # Merge in the defaults so every missing field has a fallback
    merged = _DEFAULT_CONFIG.copy()
    merged.update(data)
    if "chains" not in data or not data.get("chains"):
        merged["chains"] = _DEFAULT_CONFIG["chains"]
    if "tx_defaults" not in data:
        merged["tx_defaults"] = _DEFAULT_CONFIG["tx_defaults"]
    return merged


# A private RPC's API key can be injected via an environment variable instead of
# being written into the config file in plaintext:
#   rpc_url: "https://base-mainnet.g.alchemy.com/v2/${ALCHEMY_API_KEY}"
_ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def expand_env_placeholders(value: str) -> str:
    """Replace ${VAR} in a string with the environment variable's value; raises
    ValueError if the referenced variable is not set."""
    def _sub(match: "re.Match[str]") -> str:
        name = match.group(1)
        env_val = os.environ.get(name)
        if env_val is None or not env_val:
            raise ValueError(t("store.env_unset", name=name))
        return env_val

    return _ENV_PATTERN.sub(_sub, value)


def get_chain_config(config: dict, chain: str | None = None) -> dict:
    """Return the config for the given chain; uses default_chain when chain is None.

    ${VAR} placeholders in rpc_url are expanded on read, so a private RPC with an
    API key does not need its secret written into config.yaml in plaintext.
    """
    chain = chain or config.get("default_chain", "base")
    chains = config.get("chains", {})
    if chain not in chains:
        raise ValueError(
            t("store.chain_undefined", chain=chain, chains_list=list(chains.keys()))
        )
    cc = dict(chains[chain])
    if "rpc_url" in cc:
        cc["rpc_url"] = expand_env_placeholders(cc["rpc_url"])
    return cc


# ---------------------------------------------------------------------------
# Generic KV state (state.json) — atomic read/write
#
# store only provides the file I/O for state.json; it is unaware of its internal
# structure. The counter semantics (daily cumulative, rate window) belong to the
# policy module and are persisted through this interface.
# ---------------------------------------------------------------------------

def load_state() -> dict:
    p = state_path()
    if not p.exists():
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def save_state(state: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    os.replace(tmp, p)  # atomic replace
    _chmod_600(p)  # state holds financial behavior data (spend records/lock state), as sensitive as the audit log


def save_yaml_atomic(path: Path, text: str) -> None:
    """Atomically write YAML text as a whole file and tighten permissions to 600
    (used by the setup wizard to write config)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    _chmod_600(path)


def set_language(lang: str) -> None:
    """
    Persist the UI language choice into config.yaml (`language:` key).

    Line-level replace (same approach as set_default_chain) to preserve the
    user's comments and other fields; inserts at the top of the file when no
    `language:` line exists yet. Raises ValueError for unsupported languages.
    """
    normalized = i18n.normalize_language(lang)
    if normalized is None:
        raise ValueError(
            t(
                "store.lang_unsupported",
                lang=repr(lang),
                available=", ".join(i18n.SUPPORTED_LANGUAGES),
            )
        )
    p = config_path()
    if not p.exists():
        raise FileNotFoundError(t("store.config_missing", path=p))
    lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
    replaced = False
    for i, line in enumerate(lines):
        if re.match(r"^\s*language\s*:", line):
            eol = "\n" if line.endswith("\n") else ""
            lines[i] = f"language: {normalized}{eol}"
            replaced = True
            break
    if not replaced:
        lines.insert(0, f"language: {normalized}\n")
    save_yaml_atomic(p, "".join(lines))
    i18n.reset_cache()  # invalidate the cache immediately so the new language is visible in this process


def set_default_chain(chain: str) -> None:
    """
    Change config.yaml's default_chain to the given chain.

    Performs a line-level replace rather than a load→dump rewrite, preserving all
    comments and other fields in the user's config. If the file has no
    default_chain line, one is inserted at the top.
    """
    p = config_path()
    if not p.exists():
        raise FileNotFoundError(t("store.config_missing", path=p))
    lines = p.read_text(encoding="utf-8").splitlines(keepends=True)
    replaced = False
    for i, line in enumerate(lines):
        if re.match(r"^\s*default_chain\s*:", line):
            eol = "\n" if line.endswith("\n") else ""
            lines[i] = f"default_chain: {chain}{eol}"
            replaced = True
            break
    if not replaced:
        lines.insert(0, f"default_chain: {chain}\n")
    save_yaml_atomic(p, "".join(lines))


# ---------------------------------------------------------------------------
# Unlock failure throttling — stops a compromised agent from brute-forcing passwords
# Counted per wallet address: count = consecutive failures, locked_until = lockout expiry timestamp
# ---------------------------------------------------------------------------

def get_unlock_state(address: str) -> dict:
    """Return an address's unlock failure state {count, locked_until}, or an empty
    dict when there is no record."""
    state = load_state()
    return state.get("unlock_failures", {}).get(address.lower(), {})


def record_unlock_failure(address: str, max_attempts: int, lockout_seconds: int) -> tuple[int, float]:
    """
    Record one unlock failure and return (current failure count, lockout expiry
    timestamp; 0.0 means not locked). Once max_attempts is reached, locking starts
    for lockout_seconds.
    """
    addr = address.lower()
    state = load_state()
    failures = state.setdefault("unlock_failures", {})
    entry = failures.get(addr, {"count": 0, "locked_until": 0.0})
    entry["count"] = entry.get("count", 0) + 1
    if entry["count"] >= max_attempts:
        entry["locked_until"] = time.time() + lockout_seconds
    else:
        entry["locked_until"] = 0.0
    failures[addr] = entry
    save_state(state)
    return entry["count"], entry["locked_until"]


def clear_unlock_failure(address: str) -> None:
    """Reset an address's failure count after a successful unlock (address is
    normalized to lowercase)."""
    addr = address.lower()
    state = load_state()
    failures = state.get("unlock_failures", {})
    if addr in failures:
        del failures[addr]
        save_state(state)


def is_unlock_locked(address: str) -> tuple[bool, float]:
    """
    Return (whether currently locked, remaining lockout seconds).
    An expired lockout counts as unlocked. Expired state is not cleaned up
    eagerly; the next failure/success updates it naturally.
    """
    addr = address.lower()
    entry = get_unlock_state(addr)
    locked_until = entry.get("locked_until", 0.0)
    remaining = locked_until - time.time()
    return (remaining > 0), max(0.0, remaining)


# ---------------------------------------------------------------------------
# Audit log (audit.log) — JSON Lines, one record per line, hash-chained for tamper evidence
#
# Each record carries prev_hash (the hash of the preceding record) and hash (the
# hash of this record's content). Changing/deleting/inserting any line makes
# verify_audit_chain() fail at that point, giving "in-place tampering is
# detectable". Limitation: the chain head (first record) has no trusted anchor,
# so an attacker could in theory replace the entire chain — this is
# defense-in-depth, not cryptographic authenticity; a real anchor must live
# outside (e.g. periodically writing the head hash to a separate trusted
# location).
# ---------------------------------------------------------------------------

# Chain head placeholder: the first record's prev_hash points at it
_GENESIS_HASH = "genesis"


def _entry_hash(entry: dict) -> str:
    """Compute a stable SHA-256 over a record's content.

    The hash covers every field of the record except the hash field itself
    (including prev_hash), serialized with sorted keys, so results are identical
    across processes/platforms. Note: the hash field itself must be excluded, or
    the computation would recurse with no solution.
    """
    content = {k: v for k, v in entry.items() if k != "hash"}
    payload = json.dumps(content, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _last_audit_hash(p: Path) -> str:
    """Return the hash of the last record in audit.log, or genesis when there is none."""
    if not p.exists():
        return _GENESIS_HASH
    try:
        with open(p, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return _GENESIS_HASH
    # Scan backwards for the last parseable record that carries a hash
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        h = rec.get("hash")
        if h:
            return h
    return _GENESIS_HASH


def append_audit(action: str, **detail) -> None:
    """Append one audit record. Never put a private key/password into detail.

    The log file is set to mode 600 (owner-only read/write) because it contains
    addresses, amounts, purposes and similar sensitive financial behavior, which
    other users on the same machine must not be able to read.
    Each record stores prev_hash (chaining to the previous one) and hash (this
    record's content), forming a hash chain.
    """
    p = audit_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    prev_hash = _last_audit_hash(p)
    # entry content (excluding the hash field); hash is computed over this content
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
        "action": action,
        **detail,
    }
    entry["prev_hash"] = prev_hash
    entry["hash"] = _entry_hash(entry)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    # Tighten permissions after every write (especially important on first creation)
    _chmod_600(p)


def verify_audit_chain() -> tuple[bool, int | None, str]:
    """
    Verify the hash-chain integrity of audit.log.

    Returns (whether intact, line number of the first fault (0-based, None if
    none), reason).
    Passing requires: each prev_hash == the previous record's hash, each hash ==
    the recomputed value, and the first record's prev_hash == "genesis".
    Any changed/deleted/inserted line fails at the corresponding position.
    """
    p = audit_path()
    if not p.exists():
        return True, None, t("store.audit_no_log")
    try:
        with open(p, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError as e:
        return False, None, t("store.audit_read_failed", e=e)

    prev_hash = _GENESIS_HASH
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            return False, i, t("store.audit_bad_json", i=i)
        # prev_hash must link up
        if rec.get("prev_hash") != prev_hash:
            return False, i, t(
                "store.audit_prev_broken",
                i=i,
                expected=prev_hash[:12],
                actual=str(rec.get("prev_hash"))[:12],
            )
        # hash must equal the recomputation over the content
        stored_hash = rec.get("hash")
        recomputed = _entry_hash(rec)
        if stored_hash != recomputed:
            return False, i, t("store.audit_tampered", i=i)
        prev_hash = stored_hash
    return True, None, t("store.audit_intact")


def _chmod_600(p) -> None:
    """Restrict a file to owner-only read/write. Semantics are limited on Windows,
    but harmless."""
    import stat as _stat
    try:
        p.chmod(_stat.S_IRUSR | _stat.S_IWUSR)
    except OSError:
        pass


def read_audit(limit: int = 20) -> list[dict]:
    """Read the most recent N audit records."""
    p = audit_path()
    if not p.exists():
        return []
    try:
        with open(p, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except OSError:
        return []
    records = []
    for line in lines[-limit:]:
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


# ---------------------------------------------------------------------------
# Initialization
# ---------------------------------------------------------------------------

def init_home() -> list[str]:
    """
    Initialize the ~/.wafa directory structure and copy config from the repository
    templates. Returns a list of created/skipped file descriptions (for CLI output).
    """
    results = []
    keystores_dir()  # make sure the keystores directory exists

    for kind, dest in (("config", config_path()), ("policy", policy_path())):
        if dest.exists():
            results.append(t("store.init_exists", dest=dest))
            _chmod_600(dest)  # conveniently tighten permissions of older installs
        else:
            src = template_path(kind)
            if src.exists():
                with open(src, "r", encoding="utf-8") as f:
                    content = f.read()
                save_yaml_atomic(dest, content)
                results.append(t("store.init_created", dest=dest))
            else:
                results.append(t("store.init_missing_tpl", dest=dest))

    # state.json and audit.log are created automatically on first write; not pre-created here
    return results
