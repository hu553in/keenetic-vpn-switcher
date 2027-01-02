import asyncio
import datetime
import hashlib
import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

import pytest
import requests
from telegram import Bot, CallbackQuery, Chat, Message, MessageEntity, Update, User
from telegram.ext import Application, CallbackContext
from telegram.request import BaseRequest, RequestData

import main

ALLOWED_USER_ID = 101
UNAUTHORIZED_USER_ID = 999


@dataclass
class RecordedRouterRequest:
    method: str
    path: str
    cookie: str
    body: Any


@dataclass
class FakeKeeneticState:
    require_auth: bool = True
    realm: str | None = "Keenetic-Test"
    challenge: str | None = "challenge-42"
    expected_user: str = "test-admin"
    expected_cred: str = "test-router-cred"
    preauth_cookie: str = "sysmode=preauth"
    auth_cookie: str = "ndm_session=authed-123"
    auth_post_override: tuple[int, str] | None = None
    host_response: tuple[int, str] = (HTTPStatus.OK, '{"status": "ok"}')
    save_response: tuple[int, str] = (HTTPStatus.OK, '{"status": "saved"}')
    requests_log: list[RecordedRouterRequest] = field(default_factory=list)

    def expected_digest(self) -> str:
        assert self.realm is not None
        assert self.challenge is not None
        raw = f"{self.expected_user}:{self.realm}:{self.expected_cred}".encode()
        md5_hex = hashlib.md5(raw, usedforsecurity=False).hexdigest()
        return hashlib.sha256((self.challenge + md5_hex).encode()).hexdigest()


class FakeKeeneticServer:
    def __init__(self, state: FakeKeeneticState) -> None:
        self.state = state
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self._thread = Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        state = self.state

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                _ = (format, args)

            def _send_text(
                self, status: int, body: str, headers: dict[str, str] | None = None
            ) -> None:
                payload = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                if headers:
                    for key, value in headers.items():
                        self.send_header(key, value)
                self.end_headers()
                self.wfile.write(payload)

            def _read_json_body(self) -> Any:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b""
                return json.loads(raw.decode("utf-8")) if raw else None

            def do_GET(self) -> None:
                cookie = self.headers.get("Cookie", "")
                state.requests_log.append(RecordedRouterRequest("GET", self.path, cookie, None))
                if self.path != "/auth":
                    self._send_text(HTTPStatus.NOT_FOUND, '{"error": "not found"}')
                    return

                if not state.require_auth or state.auth_cookie in cookie:
                    self._send_text(HTTPStatus.OK, "{}")
                    return

                headers: dict[str, str] = {"Set-Cookie": f"{state.preauth_cookie}; Path=/"}
                if state.realm is not None:
                    headers["X-NDM-Realm"] = state.realm
                if state.challenge is not None:
                    headers["X-NDM-Challenge"] = state.challenge
                self._send_text(HTTPStatus.UNAUTHORIZED, "", headers)

            def do_POST(self) -> None:
                cookie = self.headers.get("Cookie", "")
                body = self._read_json_body()
                state.requests_log.append(RecordedRouterRequest("POST", self.path, cookie, body))

                if self.path == "/auth":
                    if state.auth_post_override is not None:
                        status, text = state.auth_post_override
                        self._send_text(status, text)
                        return

                    valid_cookie = state.preauth_cookie in cookie
                    valid_login = (
                        isinstance(body, dict) and body.get("login") == state.expected_user
                    )
                    valid_digest = (
                        isinstance(body, dict) and body.get("password") == state.expected_digest()
                    )
                    if valid_cookie and valid_login and valid_digest:
                        self._send_text(
                            HTTPStatus.OK, "{}", {"Set-Cookie": f"{state.auth_cookie}; Path=/"}
                        )
                    else:
                        self._send_text(HTTPStatus.UNAUTHORIZED, '{"error": "invalid credentials"}')
                    return

                if state.require_auth and state.auth_cookie not in cookie:
                    self._send_text(HTTPStatus.UNAUTHORIZED, '{"error": "missing auth cookie"}')
                    return

                if self.path == "/rci/ip/hotspot/host":
                    status, text = state.host_response
                    self._send_text(status, text)
                    return

                if self.path == "/rci/system/configuration/save":
                    status, text = state.save_response
                    self._send_text(status, text)
                    return

                self._send_text(HTTPStatus.NOT_FOUND, '{"error": "unknown endpoint"}')

        return Handler


class RecordingTelegramRequest(BaseRequest):
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    @property
    def read_timeout(self) -> float | None:
        return None

    async def initialize(self) -> None:
        return None

    async def shutdown(self) -> None:
        return None

    async def do_request(
        self,
        url: str,
        method: str,
        request_data: RequestData | None = None,
        *_args: Any,
        **_kwargs: Any,
    ) -> tuple[int, bytes]:
        _ = method
        endpoint = url.rsplit("/", 1)[-1]
        params = dict(request_data.parameters) if request_data is not None else {}
        if endpoint != "getMe":
            self.calls.append((endpoint, params))

        if endpoint == "getMe":
            payload: dict[str, Any] = {
                "ok": True,
                "result": {
                    "id": 1,
                    "is_bot": True,
                    "first_name": "Switcher",
                    "username": "switcher_bot",
                },
            }
        elif endpoint == "answerCallbackQuery":
            payload = {"ok": True, "result": True}
        else:
            payload = {
                "ok": True,
                "result": {
                    "message_id": 99,
                    "date": 1_700_000_000,
                    "chat": {"id": ALLOWED_USER_ID, "type": "private"},
                    "text": params.get("text", ""),
                },
            }
        return HTTPStatus.OK, json.dumps(payload).encode("utf-8")


@pytest.fixture
def fake_router(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeKeeneticServer]:
    server = FakeKeeneticServer(FakeKeeneticState())
    server.start()
    monkeypatch.setattr(main, "ROUTER", server.base_url)
    try:
        yield server
    finally:
        server.stop()


def make_bot_app(monkeypatch: pytest.MonkeyPatch) -> tuple[Application, RecordingTelegramRequest]:
    request = RecordingTelegramRequest()
    original_builder = Application.builder
    monkeypatch.setattr(
        Application,
        "builder",
        lambda: original_builder().request(request).get_updates_request(request),
    )
    app = main.build_application()
    return app, request


def make_message_update(
    bot: Bot, *, user_id: int | None, text: str, is_command: bool = False
) -> Update:
    user = User(id=user_id, first_name="Tester", is_bot=False) if user_id is not None else None
    chat = Chat(id=user_id or 1, type="private")
    entities = (
        [MessageEntity(type="bot_command", offset=0, length=len(text.split(maxsplit=1)[0]))]
        if is_command
        else None
    )
    message = Message(
        message_id=10,
        date=datetime.datetime.now(datetime.UTC),
        chat=chat,
        from_user=user,
        text=text,
        entities=entities,
    )
    message.set_bot(bot)
    return Update(update_id=1, message=message)


def make_callback_update(bot: Bot, *, user_id: int, data: str | None) -> Update:
    user = User(id=user_id, first_name="Tester", is_bot=False)
    chat = Chat(id=user_id, type="private")
    message = Message(
        message_id=20,
        date=datetime.datetime.now(datetime.UTC),
        chat=chat,
        from_user=user,
        text="menu",
    )
    message.set_bot(bot)
    query = CallbackQuery(
        id="cb-1", from_user=user, chat_instance="ci-1", message=message, data=data
    )
    query.set_bot(bot)
    return Update(update_id=2, callback_query=query)


def dispatch_update(app: Application, update: Update) -> None:
    async def _run() -> None:
        async with app:
            await app.process_update(update)

    asyncio.run(_run())


# --- Pure helpers ---


@pytest.mark.parametrize(
    ("user_id", "expected"), [(101, True), (202, True), (999, False), (0, False), (None, False)]
)
def test_is_allowed(user_id: int | None, expected: bool) -> None:
    assert main.is_allowed(user_id) is expected


def test_get_policy_returns_configured_policies() -> None:
    assert main.get_policy(True) == "VpnPolicy"
    assert main.get_policy(False) == "DirectPolicy"


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ("device:0", 0),
        ("device:1", 1),
        ("action:0", 0),
        ("device0", None),
        ("", None),
        ("device:", None),
        ("device:abc", None),
        ("device:-1", None),
        ("device:2", None),
        ("device:0:on", None),
    ],
)
def test_parse_device_index(payload: str, expected: int | None) -> None:
    assert main.parse_device_index(payload) == expected


def test_build_device_keyboard_lists_configured_devices() -> None:
    markup = main.build_device_keyboard()
    rows = [[(btn.text, btn.callback_data) for btn in row] for row in markup.inline_keyboard]
    assert rows == [[("Laptop", "device:0")], [("Phone", "device:1")]]


def test_build_action_keyboard_contains_on_off_and_back() -> None:
    markup = main.build_action_keyboard(1)
    rows = [[(btn.text, btn.callback_data) for btn in row] for row in markup.inline_keyboard]
    assert rows == [[("🟢 On", "action:1:on"), ("🔴 Off", "action:1:off")], [("🔙 Back", "back")]]


# --- Keenetic router HTTP / auth / policy switching ---


def test_apply_policy_sync_authenticates_with_digest_cookie_and_saves_vpn_on(
    fake_router: FakeKeeneticServer,
) -> None:
    result = main.apply_policy_sync(0, True)

    assert result == "✅ Turned on VPN for Laptop."
    paths = [(req.method, req.path) for req in fake_router.state.requests_log]
    assert paths == [
        ("GET", "/auth"),
        ("POST", "/auth"),
        ("POST", "/rci/ip/hotspot/host"),
        ("POST", "/rci/system/configuration/save"),
    ]

    auth_post = fake_router.state.requests_log[1]
    assert fake_router.state.preauth_cookie in auth_post.cookie
    assert auth_post.body == {
        "login": "test-admin",
        "password": fake_router.state.expected_digest(),
    }

    host_post = fake_router.state.requests_log[2]
    assert fake_router.state.auth_cookie in host_post.cookie
    assert host_post.body == {"mac": "00:11:22:33:44:55", "permit": True, "policy": "VpnPolicy"}

    save_post = fake_router.state.requests_log[3]
    assert fake_router.state.auth_cookie in save_post.cookie
    assert save_post.body == {}


def test_apply_policy_sync_switches_vpn_off_for_second_device(
    fake_router: FakeKeeneticServer,
) -> None:
    result = main.apply_policy_sync(1, False)

    assert result == "✅ Turned off VPN for Phone."
    host_post = fake_router.state.requests_log[2]
    assert host_post.body == {"mac": "66:77:88:99:aa:bb", "permit": True, "policy": "DirectPolicy"}


def test_authenticate_skips_digest_post_when_already_authorized(
    fake_router: FakeKeeneticServer,
) -> None:
    fake_router.state.require_auth = False

    with requests.Session() as session:
        main.authenticate(session)

    assert [(req.method, req.path) for req in fake_router.state.requests_log] == [("GET", "/auth")]


def test_authenticate_rejects_wrong_password(
    fake_router: FakeKeeneticServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main, "PASSWORD", "wrong-cred")

    with requests.Session() as session, pytest.raises(requests.HTTPError):
        main.authenticate(session)

    assert [(req.method, req.path) for req in fake_router.state.requests_log] == [
        ("GET", "/auth"),
        ("POST", "/auth"),
    ]


def test_authenticate_raises_on_auth_error_body(fake_router: FakeKeeneticServer) -> None:
    fake_router.state.auth_post_override = (HTTPStatus.OK, '{"error": "auth rejected"}')

    with requests.Session() as session, pytest.raises(RuntimeError, match="auth rejected"):
        main.authenticate(session)


def test_authenticate_raises_on_missing_challenge_headers(fake_router: FakeKeeneticServer) -> None:
    fake_router.state.challenge = None

    with requests.Session() as session, pytest.raises(KeyError, match=r"(?i)x-ndm-challenge"):
        main.authenticate(session)


def test_do_post_raises_runtime_error_on_error_body_case_insensitive(
    fake_router: FakeKeeneticServer,
) -> None:
    fake_router.state.require_auth = False
    fake_router.state.host_response = (HTTPStatus.OK, '{"status": "ERROR: unknown policy"}')

    with requests.Session() as session, pytest.raises(RuntimeError, match="ERROR: unknown policy"):
        main.do_post(session, f"{fake_router.base_url}/rci/ip/hotspot/host", {"policy": "Missing"})


def test_set_policy_does_not_save_when_host_update_fails(fake_router: FakeKeeneticServer) -> None:
    fake_router.state.require_auth = False
    fake_router.state.host_response = (HTTPStatus.INTERNAL_SERVER_ERROR, '{"detail": "boom"}')

    with requests.Session() as session, pytest.raises(requests.HTTPError):
        main.set_policy(session, "00:11:22:33:44:55", "VpnPolicy")

    assert [req.path for req in fake_router.state.requests_log] == ["/rci/ip/hotspot/host"]


def test_set_policy_raises_when_configuration_save_fails(fake_router: FakeKeeneticServer) -> None:
    fake_router.state.require_auth = False
    fake_router.state.save_response = (HTTPStatus.OK, '{"message": "save error"}')

    with requests.Session() as session, pytest.raises(RuntimeError, match="save error"):
        main.set_policy(session, "00:11:22:33:44:55", "VpnPolicy")

    assert [req.path for req in fake_router.state.requests_log] == [
        "/rci/ip/hotspot/host",
        "/rci/system/configuration/save",
    ]


# --- Telegram command, text, and callback handlers ---


def test_start_command_serves_device_menu_for_allowed_user(monkeypatch: pytest.MonkeyPatch) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_message_update(app.bot, user_id=ALLOWED_USER_ID, text="/start", is_command=True)

    dispatch_update(app, update)

    assert len(telegram_req.calls) == 1
    endpoint, params = telegram_req.calls[0]
    assert endpoint == "sendMessage"
    assert params["chat_id"] == ALLOWED_USER_ID
    assert params["text"] == "🔄 Select a device:"
    assert params["reply_markup"] == {
        "inline_keyboard": [
            [{"callback_data": "device:0", "text": "Laptop"}],
            [{"callback_data": "device:1", "text": "Phone"}],
        ]
    }


def test_plain_text_serves_device_menu_for_allowed_user(monkeypatch: pytest.MonkeyPatch) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_message_update(app.bot, user_id=ALLOWED_USER_ID, text="menu")

    dispatch_update(app, update)

    assert len(telegram_req.calls) == 1
    endpoint, params = telegram_req.calls[0]
    assert endpoint == "sendMessage"
    assert params["text"] == "🔄 Select a device:"


def test_unknown_command_is_ignored_for_allowed_user(monkeypatch: pytest.MonkeyPatch) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_message_update(app.bot, user_id=ALLOWED_USER_ID, text="/help", is_command=True)

    dispatch_update(app, update)

    assert telegram_req.calls == []


@pytest.mark.parametrize(("text", "is_command"), [("/start", True), ("hello", False)])
def test_unauthorized_user_messages_are_blocked(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, text: str, is_command: bool
) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_message_update(
        app.bot, user_id=UNAUTHORIZED_USER_ID, text=text, is_command=is_command
    )

    with caplog.at_level(logging.WARNING, logger=main.LOGGER.name):
        dispatch_update(app, update)

    assert telegram_req.calls == []
    assert "unauthorized user 999" in caplog.text


def test_handlers_reject_unauthorized_users_directly(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    context = CallbackContext(app)
    start_update = make_message_update(
        app.bot, user_id=UNAUTHORIZED_USER_ID, text="/start", is_command=True
    )
    text_update = make_message_update(app.bot, user_id=None, text="hello")

    with caplog.at_level(logging.WARNING, logger=main.LOGGER.name):
        asyncio.run(main.handle_start(start_update, context))
        asyncio.run(main.handle_text(text_update, context))

    assert telegram_req.calls == []
    assert "Rejected /start from unauthorized user 999" in caplog.text
    assert "Rejected text message from unauthorized user unknown" in caplog.text


def test_unauthorized_callback_is_answered_without_editing_or_calling_router(
    fake_router: FakeKeeneticServer,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_callback_update(app.bot, user_id=UNAUTHORIZED_USER_ID, data="action:0:on")

    with caplog.at_level(logging.WARNING, logger=main.LOGGER.name):
        dispatch_update(app, update)

    assert telegram_req.calls == [("answerCallbackQuery", {"callback_query_id": "cb-1"})]
    assert fake_router.state.requests_log == []
    assert "Rejected callback from unauthorized user 999" in caplog.text


def test_handle_callback_ignores_missing_callback_query(monkeypatch: pytest.MonkeyPatch) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    context = CallbackContext(app)

    asyncio.run(main.handle_callback(Update(update_id=5), context))

    assert telegram_req.calls == []


def test_device_callback_shows_vpn_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_callback_update(app.bot, user_id=ALLOWED_USER_ID, data="device:0")

    dispatch_update(app, update)

    assert [endpoint for endpoint, _ in telegram_req.calls] == [
        "answerCallbackQuery",
        "editMessageText",
    ]
    _, edit_params = telegram_req.calls[1]
    assert edit_params["text"] == "🔄 Choose VPN action for Laptop:"
    assert edit_params["reply_markup"] == {
        "inline_keyboard": [
            [
                {"callback_data": "action:0:on", "text": "🟢 On"},
                {"callback_data": "action:0:off", "text": "🔴 Off"},
            ],
            [{"callback_data": "back", "text": "🔙 Back"}],
        ]
    }


def test_device_callback_reports_unknown_device(monkeypatch: pytest.MonkeyPatch) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_callback_update(app.bot, user_id=ALLOWED_USER_ID, data="device:99")

    dispatch_update(app, update)

    assert [endpoint for endpoint, _ in telegram_req.calls] == [
        "answerCallbackQuery",
        "editMessageText",
    ]
    assert telegram_req.calls[1][1]["text"] == "❌ Unknown device."


def test_back_callback_returns_to_device_menu(monkeypatch: pytest.MonkeyPatch) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_callback_update(app.bot, user_id=ALLOWED_USER_ID, data="back")

    dispatch_update(app, update)

    assert [endpoint for endpoint, _ in telegram_req.calls] == [
        "answerCallbackQuery",
        "editMessageText",
    ]
    _, edit_params = telegram_req.calls[1]
    assert edit_params["text"] == "🔄 Select a device:"
    assert edit_params["reply_markup"] == {
        "inline_keyboard": [
            [{"callback_data": "device:0", "text": "Laptop"}],
            [{"callback_data": "device:1", "text": "Phone"}],
        ]
    }


def test_action_callback_applies_policy_and_returns_device_menu(
    fake_router: FakeKeeneticServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_callback_update(app.bot, user_id=ALLOWED_USER_ID, data="action:0:on")

    dispatch_update(app, update)

    assert len(telegram_req.calls) == 3
    assert telegram_req.calls[0] == (
        "answerCallbackQuery",
        {"callback_query_id": "cb-1", "show_alert": False, "text": "⏳ Applying…"},
    )
    assert telegram_req.calls[1][0] == "editMessageText"
    assert telegram_req.calls[1][1]["text"] == "⏳ Turning on VPN for Laptop…"
    assert telegram_req.calls[2][0] == "editMessageText"
    assert telegram_req.calls[2][1]["text"] == "✅ Turned on VPN for Laptop.\n\n🔄 Select a device:"
    assert "reply_markup" in telegram_req.calls[2][1]

    host_post = fake_router.state.requests_log[2]
    assert host_post.body == {"mac": "00:11:22:33:44:55", "permit": True, "policy": "VpnPolicy"}

    fake_router.state.requests_log.clear()
    telegram_req.calls.clear()
    off_update = make_callback_update(app.bot, user_id=ALLOWED_USER_ID, data="action:1:off")

    dispatch_update(app, off_update)

    assert len(telegram_req.calls) == 3
    assert telegram_req.calls[1][1]["text"] == "⏳ Turning off VPN for Phone…"
    assert telegram_req.calls[2][1]["text"] == (
        "✅ Turned off VPN for Phone.\n\n🔄 Select a device:"
    )
    assert fake_router.state.requests_log[2].body == {
        "mac": "66:77:88:99:aa:bb",
        "permit": True,
        "policy": "DirectPolicy",
    }


def test_action_callback_reports_router_error(
    fake_router: FakeKeeneticServer,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_router.state.host_response = (HTTPStatus.OK, '{"error": "policy denied"}')
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_callback_update(app.bot, user_id=ALLOWED_USER_ID, data="action:1:off")

    with caplog.at_level(logging.ERROR, logger=main.LOGGER.name):
        dispatch_update(app, update)

    assert len(telegram_req.calls) == 3
    assert telegram_req.calls[1][1]["text"] == "⏳ Turning off VPN for Phone…"
    assert telegram_req.calls[2][1]["text"] == (
        '❌ Failed to turn off VPN for Phone: {"error": "policy denied"}'
    )
    assert fake_router.state.requests_log[2].body == {
        "mac": "66:77:88:99:aa:bb",
        "permit": True,
        "policy": "DirectPolicy",
    }
    assert "Failed to apply policy for Phone" in caplog.text


def test_action_callback_malformed_parts_answers_without_edit_or_router_call(
    fake_router: FakeKeeneticServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_callback_update(app.bot, user_id=ALLOWED_USER_ID, data="action:0")

    dispatch_update(app, update)

    assert telegram_req.calls == [("answerCallbackQuery", {"callback_query_id": "cb-1"})]
    assert fake_router.state.requests_log == []


@pytest.mark.parametrize("data", ["action:0:invalid", "action:0:", "action:0:ON"])
def test_action_callback_rejects_unknown_action_without_edit_or_router_call(
    data: str,
    fake_router: FakeKeeneticServer,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_callback_update(app.bot, user_id=ALLOWED_USER_ID, data=data)

    with caplog.at_level(logging.WARNING, logger=main.LOGGER.name):
        dispatch_update(app, update)

    assert fake_router.state.requests_log == []
    assert telegram_req.calls == [("answerCallbackQuery", {"callback_query_id": "cb-1"})]
    assert any(
        record.levelno == logging.WARNING and data in record.getMessage()
        for record in caplog.records
    )


def test_action_callback_unknown_device_reports_error_without_router_call(
    fake_router: FakeKeeneticServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_callback_update(app.bot, user_id=ALLOWED_USER_ID, data="action:99:on")

    dispatch_update(app, update)

    assert [endpoint for endpoint, _ in telegram_req.calls] == [
        "answerCallbackQuery",
        "editMessageText",
    ]
    assert telegram_req.calls[1][1]["text"] == "❌ Unknown device."
    assert fake_router.state.requests_log == []


def test_unrecognized_callback_data_is_ignored(
    fake_router: FakeKeeneticServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, telegram_req = make_bot_app(monkeypatch)
    update = make_callback_update(app.bot, user_id=ALLOWED_USER_ID, data="unexpected")

    dispatch_update(app, update)

    assert telegram_req.calls == []
    assert fake_router.state.requests_log == []


# --- Application builder and entrypoint ---


def test_build_application_registers_handlers() -> None:
    expected = "123456:TEST-BOT-CRED"
    app = main.build_application()

    assert app.bot.token == expected
    assert len(app.handlers.get(0, [])) == 4


def test_run_bot_starts_polling_dropping_pending_updates(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Application, dict[str, Any]]] = []

    def fake_run_polling(app: Application, **kwargs: Any) -> None:
        calls.append((app, dict(kwargs)))

    monkeypatch.setattr(Application, "run_polling", fake_run_polling)

    main.run_bot()

    assert len(calls) == 1
    polled_app, polling_kwargs = calls[0]
    assert polling_kwargs == {"drop_pending_updates": True}
    assert len(polled_app.handlers.get(0, [])) == 4
