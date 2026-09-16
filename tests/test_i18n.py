"""
i18n.py tests — language resolution precedence, catalog integrity, t() fallback
behavior, and store.set_language persistence.

Language resolution order under test:
    explicit i18n.set_language()  >  WAFA_LANG env var  >  `language:` in
    config.yaml  >  "en"
"""
from __future__ import annotations

import argparse
import os
import string
from pathlib import Path

import pytest

import i18n
import store
import wallet
import policy
import wafa

# Import these so every project namespace is registered before the catalog-parity
# checks run (wafa registers "cli", the rest their own namespace).
import chain  # noqa: F401
import erc20  # noqa: F401


@pytest.fixture
def lang_isolation():
    """Reset the global language override before and after each test.

    A leftover override would poison later tests, so this both starts and ends
    with the override cleared and the resolution cache dropped.
    """
    i18n.set_language(None)
    i18n.reset_cache()
    yield i18n
    i18n.set_language(None)
    i18n.reset_cache()


# ---------------------------------------------------------------------------
# Language resolution
# ---------------------------------------------------------------------------

def test_default_is_en_without_config(tmp_wafa_home, monkeypatch, lang_isolation):
    """No config.yaml -> default 'en'"""
    monkeypatch.delenv("WAFA_LANG", raising=False)
    store.config_path().unlink()  # fresh home with no config file
    i18n.reset_cache()
    assert i18n.resolve_language() == "en"


def test_config_file_language_and_explicit_override(tmp_wafa_home, monkeypatch, lang_isolation):
    """config.yaml `language: zh` wins over the default; set_language overrides it"""
    monkeypatch.delenv("WAFA_LANG", raising=False)
    store.save_yaml_atomic(store.config_path(), "language: zh\n")
    i18n.reset_cache()
    assert i18n.resolve_language() == "zh"

    # explicit override outranks the config file
    i18n.set_language("en")
    assert i18n.resolve_language() == "en"

    # clearing the override falls back to the config file again
    i18n.set_language(None)
    assert i18n.resolve_language() == "zh"


def test_env_outranks_config(tmp_wafa_home, monkeypatch, lang_isolation):
    """WAFA_LANG outranks a `language: zh` in config.yaml"""
    store.save_yaml_atomic(store.config_path(), "language: zh\n")
    monkeypatch.setenv("WAFA_LANG", "en")
    i18n.reset_cache()
    assert i18n.resolve_language() == "en"


def test_override_outranks_env_and_config(tmp_wafa_home, monkeypatch, lang_isolation):
    """set_language() outranks both WAFA_LANG and config.yaml"""
    store.save_yaml_atomic(store.config_path(), "language: zh\n")
    monkeypatch.setenv("WAFA_LANG", "zh")
    i18n.reset_cache()
    assert i18n.resolve_language() == "zh"

    i18n.set_language("en")
    assert i18n.resolve_language() == "en"

    # an unsupported override clears it, so env/config apply again
    i18n.set_language("klingon")
    assert i18n.resolve_language() == "zh"


def test_old_config_without_language_key_is_en(tmp_wafa_home, monkeypatch, lang_isolation):
    """A pre-existing config with no language key falls back to 'en'"""
    monkeypatch.delenv("WAFA_LANG", raising=False)
    store.save_yaml_atomic(store.config_path(), "default_chain: base\nchains: {}\n")
    i18n.reset_cache()
    assert i18n.resolve_language() == "en"


def test_invalid_config_language_value_is_en(tmp_wafa_home, monkeypatch, lang_isolation):
    """An unsupported `language:` value must not crash and falls back to 'en'"""
    monkeypatch.delenv("WAFA_LANG", raising=False)
    store.save_yaml_atomic(store.config_path(), "language: Klingon\n")
    i18n.reset_cache()
    assert i18n.resolve_language() == "en"


# ---------------------------------------------------------------------------
# Catalog integrity
#
# Only the shipped namespaces are checked: the tests below register throwaway
# namespaces (e.g. "scratch") that intentionally carry partial coverage, and
# test ordering must not decide whether this passes.
# ---------------------------------------------------------------------------

def _placeholders(template: str) -> set[str]:
    """Field names referenced by a str.format template, e.g. '{a} {b}' → {'a','b'}."""
    return {
        field
        for _, field, _, _ in string.Formatter().parse(template)
        if field
    }


def test_catalog_parity():
    """Every shipped namespace has en/zh for every key, all non-empty strings"""
    expected_namespaces = {"cli", "wallet", "chain", "erc20", "policy", "store"}
    assert expected_namespaces.issubset(set(i18n._catalogs.keys()))
    for namespace in sorted(expected_namespaces):
        table = i18n._catalogs[namespace]
        assert table, f"{namespace} catalog is empty"
        for key, msg in table.items():
            assert set(msg.keys()) == set(i18n.SUPPORTED_LANGUAGES), (
                f"{namespace}.{key} languages: {sorted(msg.keys())}"
            )
            for lang, text in msg.items():
                assert isinstance(text, str) and text.strip(), (
                    f"{namespace}.{key}[{lang}] is empty"
                )
            # A translation missing a placeholder (e.g. zh without {amount})
            # silently renders the raw template; hold every language to the
            # same placeholder set as the English fallback source.
            base = _placeholders(msg[i18n.DEFAULT_LANGUAGE])
            for lang in i18n.SUPPORTED_LANGUAGES:
                assert _placeholders(msg[lang]) == base, (
                    f"{namespace}.{key}[{lang}] placeholders "
                    f"{sorted(_placeholders(msg[lang]))} != en {sorted(base)}"
                )


# ---------------------------------------------------------------------------
# t() fallback and safety behavior
# ---------------------------------------------------------------------------

def test_t_fallbacks(tmp_wafa_home, monkeypatch, lang_isolation):
    """An unregistered key returns the key; an en-only entry returns its en text in zh mode"""
    i18n.register("scratch", {"en_only": {"en": "english only"}})
    assert i18n.t("scratch.does_not_exist") == "scratch.does_not_exist"

    monkeypatch.setenv("WAFA_LANG", "zh")
    i18n.reset_cache()
    assert i18n.t("scratch.en_only") == "english only"


def test_t_malformed_template_never_raises(tmp_wafa_home, lang_isolation):
    """A template referencing a missing kwarg must not raise; return the raw text"""
    i18n.register("scratch", {"bad": {"en": "{oops}"}})
    assert i18n.t("scratch.bad", x=1) == "{oops}"


def test_t_rejects_sensitive_kwargs(tmp_wafa_home, lang_isolation):
    """Key material must never be embeddable in a user-facing message"""
    i18n.register("scratch", {"bad": {"en": "{oops}"}})
    with pytest.raises(ValueError, match="sensitive"):
        i18n.t("scratch.bad", password="x")


def test_register_conflict_detection():
    """Re-registering the same key with different text is an error; identical text is not"""
    i18n.register("conflict_probe", {"k": {"en": "one"}})
    with pytest.raises(RuntimeError, match="conflicting i18n registration"):
        i18n.register("conflict_probe", {"k": {"en": "two"}})
    # identical re-registration is a harmless no-op
    i18n.register("conflict_probe", {"k": {"en": "one"}})


# ---------------------------------------------------------------------------
# The path i18n reads must match store's config path
# ---------------------------------------------------------------------------

def test_config_path_canary_matches_store(tmp_path, monkeypatch, lang_isolation):
    """i18n's config.yaml path expression mirrors store.config_path() in both branches"""
    i18n_home = tmp_path / "wafa_canary"
    monkeypatch.setenv("WAFA_HOME", str(i18n_home))
    # mirror of i18n._language_from_config's path expression
    i18n_side = Path(os.environ.get("WAFA_HOME") or Path.home() / ".wafa") / "config.yaml"
    assert i18n_side == store.config_path()

    # unset branch: i18n falls back to Path.home()/".wafa"
    monkeypatch.delenv("WAFA_HOME")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    i18n_side = Path(os.environ.get("WAFA_HOME") or Path.home() / ".wafa") / "config.yaml"
    assert i18n_side == store.config_path()


# ---------------------------------------------------------------------------
# store.set_language persistence
# ---------------------------------------------------------------------------

def test_set_language_persists_and_invalidates_cache(tmp_wafa_home, monkeypatch, lang_isolation):
    """set_language writes config.yaml (preserving comments), invalidates the cache
    and rejects unsupported values"""
    monkeypatch.delenv("WAFA_LANG", raising=False)
    i18n.reset_cache()
    assert i18n.resolve_language() == "en"  # populates the config cache with "en"

    store.set_language("zh")  # must invalidate the cache itself
    assert i18n.resolve_language() == "zh"

    text = store.config_path().read_text(encoding="utf-8")
    assert "language: zh" in text
    # the template's comment lines survived the line-level replace
    assert "# UI language for all user-facing messages" in text

    # The rejection message follows the language resolved at that moment: the
    # config just written says zh, so it is the Chinese catalog entry.
    with pytest.raises(ValueError, match="不支持的语言"):
        store.set_language("fr")

    # ...and with an English override it is the English entry.
    i18n.set_language("en")
    with pytest.raises(ValueError, match="unsupported language"):
        store.set_language("fr")


def test_set_language_missing_config_raises(tmp_wafa_home, monkeypatch, lang_isolation):
    """set_language on a home without config.yaml raises FileNotFoundError"""
    monkeypatch.delenv("WAFA_LANG", raising=False)
    store.config_path().unlink()
    with pytest.raises(FileNotFoundError):
        store.set_language("zh")


# ---------------------------------------------------------------------------
# Chinese output smoke tests
# ---------------------------------------------------------------------------

def test_zh_output_smoke(tmp_wafa_home, monkeypatch, capsys, lang_isolation):
    """With WAFA_LANG=zh the same APIs emit Chinese messages"""
    monkeypatch.setenv("WAFA_LANG", "zh")
    i18n.reset_cache()

    assert wallet.check_password_strength("short") == (False, "密码至少 10 位")

    store.save_yaml_atomic(store.policy_path(), "kill_switch: true\n")
    d = policy.check(0.01, "0x" + "11" * 20, "reason", "native")
    assert "转账被拒绝" in d.reason

    rc = wafa.cmd_list(argparse.Namespace(command="list"))
    assert rc == 0
    assert "无" in capsys.readouterr().out


def test_setup_lang_zh_end_to_end(tmp_wafa_home, monkeypatch, capsys, lang_isolation):
    """`setup --lang zh` runs in Chinese and persists language: zh into config.yaml"""
    monkeypatch.delenv("WAFA_LANG", raising=False)
    args = argparse.Namespace(
        command="setup",
        network="base-sepolia",
        preset="conservative",
        skip_wallet=True,
        lang="zh",
    )
    rc = wafa.cmd_setup(args)
    assert rc == 0

    assert "language: zh" in store.config_path().read_text(encoding="utf-8")
    out = capsys.readouterr().out
    assert "安装配置" in out or "语言: zh" in out


def test_init_lang_zh_persists_into_fresh_config(tmp_wafa_home, monkeypatch, capsys, lang_isolation):
    """`init --lang zh` persists language: zh into the freshly created config.yaml"""
    monkeypatch.delenv("WAFA_LANG", raising=False)
    # start from an uninitialized home so init actually creates config.yaml
    store.config_path().unlink()
    rc = wafa.cmd_init(argparse.Namespace(command="init", lang="zh"))
    assert rc == 0
    assert "language: zh" in store.config_path().read_text(encoding="utf-8")
    assert i18n.resolve_language() == "zh"


def test_setup_noninteractive_inherits_config_language(tmp_wafa_home, monkeypatch, capsys, lang_isolation):
    """Regression: non-interactive setup without --lang must inherit the persisted
    language instead of resetting a `language: zh` install back to English."""
    monkeypatch.delenv("WAFA_LANG", raising=False)
    store.set_language("zh")  # pre-existing user preference in config.yaml
    i18n.reset_cache()
    assert i18n.resolve_language() == "zh"

    args = argparse.Namespace(
        command="setup",
        network="base-sepolia",
        preset="conservative",
        skip_wallet=True,
        lang=None,
    )
    rc = wafa.cmd_setup(args)
    assert rc == 0

    # the persisted choice survived, and the wizard rendered in Chinese
    assert "language: zh" in store.config_path().read_text(encoding="utf-8")
    out = capsys.readouterr().out
    assert "Wafa 安装配置向导" in out
    assert "Wafa setup wizard" not in out


def test_setup_noninteractive_fresh_install_defaults_to_en(tmp_wafa_home, monkeypatch, capsys, lang_isolation):
    """Fresh home, non-interactive setup without --lang: config.yaml is created
    from the template, so `language: en` is still persisted (via the template)."""
    monkeypatch.delenv("WAFA_LANG", raising=False)
    store.config_path().unlink()  # simulate a not-yet-initialized home
    i18n.reset_cache()

    args = argparse.Namespace(
        command="setup",
        network=None,
        preset="conservative",
        skip_wallet=True,
        lang=None,
    )
    rc = wafa.cmd_setup(args)
    assert rc == 0

    assert "language: en" in store.config_path().read_text(encoding="utf-8")
    assert "Wafa setup wizard" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# normalize_language
# ---------------------------------------------------------------------------

class TestNormalizeLanguage:
    def test_canonical_codes(self):
        assert i18n.normalize_language("en") == "en"
        assert i18n.normalize_language("zh") == "zh"

    def test_case_and_whitespace_insensitive(self):
        assert i18n.normalize_language("EN") == "en"
        assert i18n.normalize_language("Zh") == "zh"
        assert i18n.normalize_language(" zh ") == "zh"
        assert i18n.normalize_language("\tEN\n") == "en"

    def test_unsupported_returns_none(self):
        assert i18n.normalize_language("fr") is None
        assert i18n.normalize_language("en-US") is None
        assert i18n.normalize_language("") is None
        assert i18n.normalize_language("  ") is None

    def test_non_string_returns_none(self):
        assert i18n.normalize_language(None) is None
        assert i18n.normalize_language(1) is None
        assert i18n.normalize_language(["en"]) is None
        assert i18n.normalize_language({"lang": "en"}) is None

    def test_set_language_clears_on_unsupported(self, lang_isolation):
        i18n.set_language("zh")
        assert i18n._override == "zh"
        i18n.set_language("klingon")
        assert i18n._override is None


# ---------------------------------------------------------------------------
# t() formatting
# ---------------------------------------------------------------------------

def test_t_formats_kwargs(lang_isolation):
    """kwargs are substituted into a shipped template"""
    assert i18n.t("store.config_missing", path="/tmp/config.yaml") == (
        "config.yaml does not exist; run init first: /tmp/config.yaml"
    )
    assert i18n.t("store.lang_unsupported", lang="'fr'", available="en, zh") == (
        "unsupported language: 'fr'; available: en, zh"
    )


def test_t_sensitive_kwarg_on_shipped_key(lang_isolation):
    """The forbidden-kwarg guard works for a real catalog key, not just scratch ones"""
    with pytest.raises(ValueError, match="sensitive"):
        i18n.t("wallet.pw_empty", password="hunter2")
    for bad in ("private_key", "mnemonic", "secret"):
        with pytest.raises(ValueError, match="sensitive"):
            i18n.t("wallet.pw_empty", **{bad: "x"})


# ---------------------------------------------------------------------------
# Interactive language picker
# ---------------------------------------------------------------------------

class TestWizardChooseLanguage:
    """Input parsing of _wizard_choose_language (wafa._ask is monkeypatched)"""

    def _run(self, monkeypatch, answers):
        it = iter(answers)
        monkeypatch.setattr(wafa, "_ask", lambda prompt: next(it))
        return wafa._wizard_choose_language()

    def test_empty_answer_defaults_to_en(self, monkeypatch):
        assert self._run(monkeypatch, [""]) == "en"

    @pytest.mark.parametrize("answer", ["1", "en", "EN", "english", "English"])
    def test_english_variants(self, monkeypatch, answer):
        assert self._run(monkeypatch, [answer]) == "en"

    @pytest.mark.parametrize("answer", ["2", "zh", "ZH", "chinese", "中文"])
    def test_chinese_variants(self, monkeypatch, answer):
        assert self._run(monkeypatch, [answer]) == "zh"

    def test_invalid_answer_is_retried(self, monkeypatch, capsys):
        assert self._run(monkeypatch, ["nope", "2"]) == "zh"
        assert "nope" in capsys.readouterr().out

    def test_eof_cancels(self, monkeypatch):
        monkeypatch.setattr(wafa, "_ask", lambda prompt: None)
        assert wafa._wizard_choose_language() is None
