"""
Wafa i18n — lightweight bilingual message catalog (English default, Chinese).

This is the lowest-layer module in scripts/: it imports nothing from the
other project modules, so store.py (previously the lowest layer) and every
module above it can use it without creating an import cycle.

How it works:
  - Each module registers its own message table at import time:
        i18n.register("wallet", {"pw_empty": {"en": "...", "zh": "..."}})
    Messages live next to the code that uses them; lookups go through
    t("wallet.pw_empty", **kwargs).
  - Language is resolved per call (cheap; config.yaml is only re-read when
    its path / mtime / size changes, so live config edits are picked up):
        explicit set_language()  >  WAFA_LANG env var  >  `language:` key
        in config.yaml  >  "en" (default).
  - Fallback chain: selected language -> English -> the literal key, so a
    missing or half-finished translation can never crash a command.

Security note: t() templates are static catalog strings; user data must only
ever be passed via **kwargs (values, never format templates), so untrusted
input can never inject format directives.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

SUPPORTED_LANGUAGES = ("en", "zh")
DEFAULT_LANGUAGE = "en"

# Per-run override, e.g. WAFA_LANG=zh (mirrors WAFA_HOME for the data dir)
_LANG_ENV = "WAFA_LANG"

# Mirrors store.wafa_home(); intentionally duplicated here so this module
# stays import-free of project modules (store imports i18n — a cycle).
# Keep the two in sync if the data-dir layout ever changes.
_WAFA_DIR_ENV = "WAFA_HOME"
_DEFAULT_DIR_NAME = ".wafa"

_catalogs: dict[str, dict[str, dict[str, str]]] = {}
_override: str | None = None
# (path, mtime_ns, size, language) — cache of the config.yaml language lookup
_config_cache: tuple[str, int, int, str | None] | None = None

# Kwargs that must never be passed to t(): a message carrying key material
# would leak it to stdout/stderr/audit trails. Fails loudly at the call site
# so the bug is caught by tests instead of silently printing secrets.
_FORBIDDEN_KWARGS = frozenset({
    "password", "pw", "passwd", "passphrase",
    "private_key", "privkey", "key", "pk", "sk",
    "mnemonic", "secret", "seed", "seed_phrase", "phrase",
    "keystore",
})


def register(namespace: str, table: dict[str, dict[str, str]]) -> None:
    """Register a message table for a namespace.

    Re-registering a key with different text is a programming error and
    raises RuntimeError; registering the identical table again is a no-op
    (idempotent under accidental double import).
    """
    existing = _catalogs.get(namespace)
    if existing is not None:
        for key, msg in table.items():
            old = existing.get(key)
            if old is not None and old != msg:
                raise RuntimeError(
                    f"conflicting i18n registration: {namespace}.{key} "
                    f"is already registered with different text"
                )
        existing.update({k: v for k, v in table.items() if k not in existing})
        return
    _catalogs[namespace] = dict(table)


def supported_languages() -> tuple[str, ...]:
    return SUPPORTED_LANGUAGES


def normalize_language(lang: object) -> str | None:
    """Return the canonical code for `lang`, or None if unsupported."""
    if not isinstance(lang, str):
        return None
    lang = lang.strip().lower()
    return lang if lang in SUPPORTED_LANGUAGES else None


def set_language(lang: str | None) -> None:
    """Set an explicit runtime language override (tests, one-off runs).

    Passing None or an unsupported value clears the override.
    This only affects the current process; to persist the choice, write the
    `language:` key into config.yaml (see store.set_language).
    """
    global _override
    _override = normalize_language(lang)


def _language_from_config() -> str | None:
    """Read the `language:` key of config.yaml directly.

    Returns None when the file is missing, unreadable, or has no/invalid
    `language:` value (the caller then falls back to the default).
    """
    global _config_cache
    try:
        env = os.environ.get(_WAFA_DIR_ENV)
        home = Path(env) if env else Path.home() / _DEFAULT_DIR_NAME
        path = home / "config.yaml"
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        _config_cache = None
        return None
    if _config_cache is not None and _config_cache[:3] == key:
        return _config_cache[3]
    lang: str | None = None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        if isinstance(data, dict):
            lang = normalize_language(data.get("language"))
    except (OSError, yaml.YAMLError):
        lang = None
    _config_cache = (*key, lang)
    return lang


def resolve_language() -> str:
    """Resolve the active language for this call."""
    if _override is not None:
        return _override
    env = normalize_language(os.environ.get(_LANG_ENV))
    if env is not None:
        return env
    from_config = _language_from_config()
    if from_config is not None:
        return from_config
    return DEFAULT_LANGUAGE


def t(key: str, **kwargs) -> str:
    """Return the localized message for `namespace.key`, formatted with kwargs.

    Falls back to English, then to the literal key string, so a missing
    translation degrades to ugly-but-harmless output instead of a crash.
    Never raises for translation problems: a bad format template or missing
    kwarg returns the raw template text.
    """
    bad = _FORBIDDEN_KWARGS.intersection(kwargs)
    if bad:
        raise ValueError(
            f"refusing to format {key}: sensitive kwarg(s) {sorted(bad)} "
            f"must not be embedded in user-facing messages"
        )
    namespace, _, name = key.partition(".")
    msg = _catalogs.get(namespace, {}).get(name)
    lang = resolve_language()
    text: str | None = None
    if isinstance(msg, dict):
        text = msg.get(lang) or msg.get(DEFAULT_LANGUAGE)
    if not text:
        text = key
    if not kwargs:
        return text
    try:
        return text.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        return text


def reset_cache() -> None:
    """Clear internal caches (test helper: force re-resolution on next call)."""
    global _config_cache
    _config_cache = None
