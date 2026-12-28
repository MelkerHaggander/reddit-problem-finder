"""Settings, keys, storage, texts and the model list."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
import threading

import pytest
import yaml

from fpf import i18n, paths
from fpf.db import Db
from fpf.llm.registry import builtin_registry, check_external_url
from fpf.settings import CustomProvider, KeyStore, Settings, load_settings, local_secret, save_settings

SRC = paths.resource("").parent


def mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


# Keys --------------------------------------------------------------------------------------------------------


@pytest.mark.skipif(os.name != "posix", reason="file modes")
def test_keys_are_private_from_the_first_byte():
    store = KeyStore()
    assert store.set("anthropic", " sk-secret ") == "file"
    assert store.find("anthropic") == ("sk-secret", "file")
    files = [p for p in paths.home().rglob("*") if p.is_file()]
    assert files and all(mode(p) == 0o600 for p in files)
    assert mode(paths.home()) == mode(paths.home() / "secrets") == 0o700
    store.delete("anthropic")
    assert store.find("anthropic") == (None, "")
    assert "sk-secret" not in (paths.home() / "secrets" / "keys.json").read_text()


def test_environment_comes_first_and_is_never_copied(monkeypatch):
    KeyStore().set("groq", "from-file")
    monkeypatch.setenv("GROQ_API_KEY", "from-env")
    assert KeyStore().find("groq") == ("from-env", "env")
    monkeypatch.delenv("GROQ_API_KEY")
    assert KeyStore().find("groq") == ("from-file", "file")


def test_the_systems_key_store_is_used_when_there_is_one(monkeypatch):
    import keyring
    from keyring.backend import KeyringBackend

    class Memory(KeyringBackend):
        priority = 1
        kept = {}

        def get_password(self, service, name):
            return self.kept.get((service, name))

        def set_password(self, service, name, value):
            self.kept[service, name] = value

        def delete_password(self, service, name):
            del self.kept[service, name]

    before = keyring.get_keyring()
    KeyStore().set("openai", "old-file-key")
    monkeypatch.delenv("FPF_NO_KEYRING")
    keyring.set_keyring(Memory())
    try:
        store = KeyStore()
        assert store.set("openai", "sk-1") == "keyring"
        assert store.find("openai") == ("sk-1", "keyring")
        # The copy in the file is gone.
        assert "old-file-key" not in (paths.home() / "secrets" / "keys.json").read_text()
        store.delete("openai")
        assert store.get("openai") is None
        # A key from the time when the app had another name follows along, and does not come back when it is removed.
        kept = keyring.get_keyring().kept
        kept["reddit-problem-finder", "openai"] = "sk-old"
        assert store.find("openai") == ("sk-old", "keyring")
        assert kept == {("forum-problem-finder", "openai"): "sk-old"}
        store.delete("openai")
        assert store.get("openai") is None and not kept
    finally:
        keyring.set_keyring(before)


def test_a_damaged_key_file_does_not_stop_the_app():
    paths.write_private(paths.home() / "secrets" / "keys.json", "{not json")
    store = KeyStore()
    assert store.get("anthropic") is None
    store.set("anthropic", "new")
    assert store.get("anthropic") == "new"


def test_local_secrets_are_made_once():
    first = local_secret("ui_token")
    assert len(first) > 30 and local_secret("ui_token") == first != local_secret("open_code")


# The app's old name -------------------------------------------------------------------------------------------


@pytest.fixture
def standard_folders(tmp_path, monkeypatch):
    """The folder that the system gives the app, inside the test's own. Returns the new one and the old one."""
    monkeypatch.delenv("FPF_HOME")
    for name in ("XDG_DATA_HOME", "LOCALAPPDATA", "HOME"):
        monkeypatch.setenv(name, str(tmp_path / "user"))
    folder, old = paths._folders()
    assert tmp_path in folder.parents and folder.parent == old.parent and folder != old
    return folder, old


def test_what_was_saved_under_the_old_name_follows_along(standard_folders):
    folder, old = standard_folders
    (old / "runs" / "abc").mkdir(parents=True)
    (old / "runs" / "abc" / "report.json").write_text("{}")
    with Db(old / "app.db", "CREATE TABLE kv(key TEXT PRIMARY KEY, value TEXT NOT NULL);") as db:
        db.set("language", "sv")

    # While the old app is running, its folder is left where it is.
    with paths.only_one() as free:
        assert free and paths.home() == old
        paths.take_over()
        assert paths.home() == old and not folder.exists()
    paths.take_over()
    assert paths.home() == folder and not old.exists()
    assert (folder / "runs" / "abc" / "report.json").is_file()
    with Db(folder / "app.db") as db:
        assert db.get("language") == "sv"


def test_a_folder_that_cannot_be_renamed_is_used_where_it_is(standard_folders, monkeypatch):
    """Windows says no while another program has a file in it open."""
    folder, old = standard_folders
    old.mkdir(parents=True)

    def refuse(*_):
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(type(old), "rename", refuse)
        paths.take_over()
    assert paths.home() == old and not folder.exists()
    paths.take_over()
    assert paths.home() == folder and not old.exists()


def test_the_old_folder_is_not_mixed_with_a_new_one(standard_folders):
    folder, old = standard_folders
    assert paths.home() == folder
    old.mkdir(parents=True)
    (old / "app.db").write_text("old")
    paths.take_over()
    assert paths.home() == folder and (old / "app.db").read_text() == "old" and not (folder / "app.db").exists()


def test_variables_with_the_old_name_still_count(monkeypatch):
    for name in ("FPF_USER_AGENT", "FPF_GITHUB_KEY"):
        # So that they are taken away again after the test.
        monkeypatch.setenv(name, "new")
    monkeypatch.delenv("FPF_USER_AGENT")
    monkeypatch.setenv("RPF_USER_AGENT", "old")
    monkeypatch.setenv("RPF_GITHUB_KEY", "old")
    paths.take_over()
    assert (os.environ["FPF_USER_AGENT"], os.environ["FPF_GITHUB_KEY"]) == ("old", "new")


# Settings ----------------------------------------------------------------------------------------------------


def test_settings_survive_a_restart(app_db):
    settings = load_settings(app_db)
    settings.provider, settings.budget_usd = "groq", 0.5
    save_settings(app_db, settings)
    again = load_settings(app_db)
    assert again == settings
    assert again.model_ref("bulk").provider_id == "groq"


def test_an_unknown_provider_or_model_falls_back_to_the_default():
    settings = Settings(provider="gone", bulk_model="gone")
    assert settings.model_ref("bulk").provider_id == "anthropic"
    assert settings.model_ref("bulk").model_id == builtin_registry().providers["anthropic"].bulk


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("http://api.example.com/v1", "url_not_https"), ("https://localhost:11434/v1", "url_not_external"),
        ("https://127.0.0.1/v1", "url_not_external"), ("https://192.168.1.5/v1", "url_not_external"),
        ("https://[::1]/v1", "url_not_external"), ("https://10.0.0.2/v1", "url_not_external"),
        ("https://user:pass@api.example.com/v1", "url_has_credentials"),
    ],
)  # fmt: skip
def test_no_model_on_this_computer(url, code):
    """All language models run behind an external API. An address on the own computer or network is refused."""
    with pytest.raises(ValueError, match=code):
        check_external_url(url)
    with pytest.raises(ValueError, match=code):
        CustomProvider(name="Mine", base_url=url, model_id="m", price_in=1, price_out=1)


def test_model_list_is_complete():
    registry = builtin_registry()
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", registry.checked)
    for provider_id, provider in registry.providers.items():
        assert provider.bulk in provider.models and provider.strong in provider.models, provider_id
        for url in (provider.key_url, provider.terms_url, provider.price_url):
            assert url.startswith("https://"), provider_id
        assert set(provider.data_note) == set(i18n.LANGS), provider_id
        for model in provider.models.values():
            assert 0 < model.price_in <= model.price_out and model.max_out <= model.context
            assert model.cost(1_000_000, 0) >= model.price_in * 0.99


# Database ----------------------------------------------------------------------------------------------------


def test_transactions_are_all_or_nothing(app_db):
    with pytest.raises(ZeroDivisionError), app_db.tx():
        app_db.set("a", 1)
        with app_db.tx() as con:
            con.execute("INSERT INTO kv VALUES('b','2')")
        raise ZeroDivisionError
    assert app_db.get("a") is None and app_db.get("b") is None


def test_many_threads_can_share_a_database(app_db):
    app_db.set("n", 0)

    def add():
        for _ in range(50):
            with app_db.tx():
                app_db.set("n", app_db.get("n") + 1)

    threads = [threading.Thread(target=add) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert app_db.get("n") == 300


def test_deleted_text_is_overwritten_on_disk(tmp_path):
    path = tmp_path / "x.db"
    with Db(path, "CREATE TABLE t(a)") as db:
        db.execute("INSERT INTO t VALUES(?)", ("a very secret sentence " * 20,))
        db.execute("DELETE FROM t")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert b"very secret" not in path.read_bytes()


def test_only_one_process_at_a_time():
    code = "from fpf.paths import only_one\nwith only_one() as free: print(free)"
    with paths.only_one() as free:
        assert free
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        assert out.stdout.strip() == "False"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == "True"


# Texts in two languages --------------------------------------------------------------------------------------


def all_texts() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for name in ("text.yaml", "ui.yaml"):
        part = yaml.safe_load(paths.resource(name).read_text(encoding="utf-8"))
        assert not set(part) & set(out)
        out |= part
    return out


def test_every_text_exists_in_both_languages_with_the_same_values():
    for key, pair in all_texts().items():
        assert isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) and x for x in pair), key
        swedish, english = (set(re.findall(r"\{(\w+)\}", x)) for x in pair)
        assert swedish == english, key
        assert not any(dash in x for x in pair for dash in "\u2013\u2014"), key


def test_sentences_work_for_one_and_for_many():
    texts = all_texts()
    counted = [k for k in texts if k.startswith(("unit.", "filter.", "import.left.")) or k == "progress.reused"]
    assert len(counted) > 20
    for key in counted:
        for text in texts[key]:
            one, many = text.split("|")
            assert "{n}" not in one and "{n}" in many, key
    # An English verb changes with the number, so it must not follow a count.
    names = "people|texts|mentions|discussions|claims|ideas|duplicates|references|subreddits|answers|checked|total|read"
    for key, (_, english) in texts.items():
        assert not re.search(rf"\{{({names})\}} (are|were|have|describe|claim|point)\b", english), key


def test_every_text_that_is_used_exists():
    texts, used = all_texts(), set()
    for path in [*SRC.rglob("*.py"), *SRC.rglob("*.html")]:
        source = path.read_text(encoding="utf-8")
        used |= set(re.findall(r"\bt\(\s*['\"]([a-z_][\w.]+)['\"]\s*[,)]", source))
        used |= set(re.findall(r"i18n\.text\(\s*\w+,\s*\"([a-z_][\w.]+)\"", source))
        # Every reason to stop has a title and a text.
        for reason in re.findall(r"Paused\(\s*\"(\w+)\"", source):
            used |= {f"pause.{reason}.title", f"pause.{reason}.text"}
        used |= {f"notice.{code}" for code in re.findall(r"\.notice\(\s*\"(\w+)\"", source)}
    assert len(used) > 200
    assert sorted(used - set(texts)) == []


def test_numbers_are_written_the_way_each_language_does():
    assert i18n.number("sv", 1234.5, 1) == "1\u00a0234,5" and i18n.number("en", 1234.5, 1) == "1,234.5"
    assert i18n.percent("sv", 0.069) == "6,9\u00a0%" and i18n.percent("en", 0.5) == "50%"
    # A number never stands alone at the end of a line, away from what it counts.
    assert i18n.count("sv", "people", 1) == "1\u00a0person" and i18n.count("en", "people", 3) == "3\u00a0people"
    assert i18n.count("sv", "read_texts", 1200) == "1\u00a0200\u00a0lästa texter"
    assert i18n.text("en", "no.such.text") == "no.such.text"
