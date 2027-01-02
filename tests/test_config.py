import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

pytestmark = pytest.mark.usefixtures("clean_config_env")

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.py"

REQUIRED_ENV: dict[str, str] = {
    "ROUTER_PASSWORD": "router-pass-value",
    "BOT_TOKEN": "999999:test-bot-value",
    "ALLOWED_USER_IDS": "10, 20",
    "DEVICES_JSON": '[["Laptop","00:11:22:33:44:55"],["Phone","66:77:88:99:aa:bb"]]',
}


def load_config() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_config_under_test", CONFIG_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def set_env(
    monkeypatch: pytest.MonkeyPatch, overrides: dict[str, str | None] | None = None
) -> None:
    values: dict[str, str | None] = dict(REQUIRED_ENV)
    if overrides:
        values.update(overrides)
    for key, value in values.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)


def test_required_vars_only_apply_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    set_env(monkeypatch)

    cfg = load_config()

    assert cfg.ROUTER == "http://192.168.1.1"
    assert cfg.USER == "admin"
    assert (cfg.PASSWORD, cfg.BOT_TOKEN) == ("router-pass-value", "999999:test-bot-value")
    assert cfg.ALLOWED_USER_IDS == [10, 20]
    assert cfg.DEVICES == [["Laptop", "00:11:22:33:44:55"], ["Phone", "66:77:88:99:aa:bb"]]
    assert cfg.VPN_POLICY == "Policy0"
    assert cfg.NO_VPN_POLICY == "Policy1"


def test_optional_vars_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    set_env(
        monkeypatch,
        {
            "ROUTER_URL": "http://10.0.0.1:8080",
            "ROUTER_USER": "operator",
            "VPN_POLICY_NAME": "WireGuard",
            "NO_VPN_POLICY_NAME": "Direct",
        },
    )

    cfg = load_config()

    assert cfg.ROUTER == "http://10.0.0.1:8080"
    assert cfg.USER == "operator"
    assert cfg.VPN_POLICY == "WireGuard"
    assert cfg.NO_VPN_POLICY == "Direct"


def test_empty_optional_vars_fall_back_to_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    set_env(
        monkeypatch,
        {"ROUTER_URL": "", "ROUTER_USER": "", "VPN_POLICY_NAME": "", "NO_VPN_POLICY_NAME": ""},
    )

    cfg = load_config()

    assert cfg.ROUTER == "http://192.168.1.1"
    assert cfg.USER == "admin"
    assert cfg.VPN_POLICY == "Policy0"
    assert cfg.NO_VPN_POLICY == "Policy1"


@pytest.mark.parametrize("env_name", ["ROUTER_PASSWORD", "BOT_TOKEN"])
@pytest.mark.parametrize("raw_value", [None, ""])
def test_missing_or_empty_required_env_raises(
    monkeypatch: pytest.MonkeyPatch, env_name: str, raw_value: str | None
) -> None:
    set_env(monkeypatch, {env_name: raw_value})

    with pytest.raises(RuntimeError, match=env_name):
        load_config()


def test_allowed_user_ids_ignores_blank_tokens_and_whitespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_env(monkeypatch, {"ALLOWED_USER_IDS": " , 42 , , 7 , "})

    cfg = load_config()

    assert cfg.ALLOWED_USER_IDS == [42, 7]


@pytest.mark.parametrize(
    ("raw_value", "error_pattern"),
    [
        (None, "ALLOWED_USER_IDS must be set"),
        ("", "ALLOWED_USER_IDS must be set"),
        (" , ,  ", "at least one valid Telegram user id"),
        ("10, not-an-id, 20", "Invalid Telegram user id 'not-an-id'"),
    ],
)
def test_invalid_allowed_user_ids_raises(
    monkeypatch: pytest.MonkeyPatch, raw_value: str | None, error_pattern: str
) -> None:
    set_env(monkeypatch, {"ALLOWED_USER_IDS": raw_value})

    with pytest.raises(RuntimeError, match=error_pattern):
        load_config()


@pytest.mark.parametrize(
    ("raw_value", "error_pattern"),
    [
        (None, "DEVICES_JSON must be set"),
        ("", "DEVICES_JSON must be set"),
        ("[[", "DEVICES_JSON must be valid JSON"),
        ('{"Laptop": "00:11:22:33:44:55"}', "must decode to a list"),
        ('"Laptop"', "must decode to a list"),
        ("123", "must decode to a list"),
        ("[]", "at least one device entry"),
        ('[["Laptop"]]', "two-item list"),
        ('[["Laptop", "00:11:22:33:44:55", "extra"]]', "two-item list"),
        ('[{"name": "Laptop", "mac": "00:11:22:33:44:55"}]', "two-item list"),
        ('["Laptop"]', "two-item list"),
        ('[[123, "00:11:22:33:44:55"]]', "must both be strings"),
        ('[["Laptop", null]]', "must both be strings"),
        ('[["Laptop", 42]]', "must both be strings"),
    ],
)
def test_invalid_devices_json_raises(
    monkeypatch: pytest.MonkeyPatch, raw_value: str | None, error_pattern: str
) -> None:
    set_env(monkeypatch, {"DEVICES_JSON": raw_value})

    with pytest.raises(RuntimeError, match=error_pattern):
        load_config()
