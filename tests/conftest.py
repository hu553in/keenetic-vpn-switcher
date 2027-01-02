import pytest

PROXY_ENV_VARS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
)

BASE_ENV: dict[str, str] = {
    "ROUTER_URL": "http://127.0.0.1:1",
    "ROUTER_USER": "test-admin",
    "ROUTER_PASSWORD": "test-router-cred",
    "BOT_TOKEN": "123456:TEST-BOT-CRED",
    "ALLOWED_USER_IDS": "101,202",
    "DEVICES_JSON": '[["Laptop","00:11:22:33:44:55"],["Phone","66:77:88:99:aa:bb"]]',
    "VPN_POLICY_NAME": "VpnPolicy",
    "NO_VPN_POLICY_NAME": "DirectPolicy",
}


def pytest_configure(config: pytest.Config) -> None:
    # Seed deterministic config env vars before test collection imports config/main.
    mp = pytest.MonkeyPatch()
    config.add_cleanup(mp.undo)
    for key, value in BASE_ENV.items():
        mp.setenv(key, value)


@pytest.fixture(autouse=True)
def clear_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in PROXY_ENV_VARS:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def clean_config_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in BASE_ENV:
        monkeypatch.delenv(key, raising=False)
