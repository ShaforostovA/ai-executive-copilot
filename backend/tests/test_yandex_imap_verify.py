import imaplib

import pytest

from copilot_api.infrastructure.yandex_imap import (
    YandexIMAPAuthenticationError,
    YandexIMAPClient,
    YandexIMAPError,
)


class FakeIMAP4SSL:
    instances = []
    login_error = None

    def __init__(self, host, port, ssl_context) -> None:
        self.host = host
        self.port = port
        self.ssl_context = ssl_context
        self.login_args = None
        self.select_args = None
        self.uid_calls = []
        self.logout_calls = 0
        self.__class__.instances.append(self)

    def login(self, username, password):
        self.login_args = (username, password)
        if self.__class__.login_error is not None:
            raise self.__class__.login_error

    def select(self, folder, readonly):
        self.select_args = (folder, readonly)
        return "OK", []

    def uid(self, *args):
        self.uid_calls.append(args)
        raise AssertionError("Credential verification must not read messages")

    def logout(self):
        self.logout_calls += 1


@pytest.fixture(autouse=True)
def reset_fake_imap(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeIMAP4SSL.instances = []
    FakeIMAP4SSL.login_error = None
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP4SSL)


@pytest.mark.asyncio
async def test_verify_credentials_uses_read_only_folder_without_message_fetch() -> None:
    client = YandexIMAPClient("imap.example.test", 993)

    await client.verify_credentials("synthetic-email", "synthetic-password", "INBOX")

    connection = FakeIMAP4SSL.instances[0]
    assert connection.login_args == ("synthetic-email", "synthetic-password")
    assert connection.select_args == ("INBOX", True)
    assert connection.uid_calls == []
    assert connection.logout_calls == 1
    assert connection.ssl_context is not None


@pytest.mark.asyncio
async def test_verify_credentials_sanitizes_auth_error_and_logs_out(caplog) -> None:
    FakeIMAP4SSL.login_error = imaplib.IMAP4.error("synthetic-password must not leak")
    client = YandexIMAPClient("imap.example.test", 993)

    with pytest.raises(YandexIMAPAuthenticationError) as error:
        await client.verify_credentials("synthetic-email", "synthetic-password", "INBOX")

    assert str(error.value) == "Mailbox authentication failed."
    assert "synthetic-password" not in str(error.value)
    assert "synthetic-password" not in caplog.text
    assert FakeIMAP4SSL.instances[0].logout_calls == 1


@pytest.mark.asyncio
async def test_verify_credentials_maps_network_error() -> None:
    FakeIMAP4SSL.login_error = OSError("Synthetic network failure")
    client = YandexIMAPClient("imap.example.test", 993)

    with pytest.raises(YandexIMAPError) as error:
        await client.verify_credentials("synthetic-email", "synthetic-password", "INBOX")

    assert str(error.value) == "Mailbox connection failed."
    assert FakeIMAP4SSL.instances[0].logout_calls == 1


@pytest.mark.asyncio
async def test_since_readonly_peek_and_ignore_repeated_uid(monkeypatch):
    def uid(self, *args):
        self.uid_calls.append(args)
        if args[0] == "search":
            return "OK", [b"8 9 9"]
        return "OK", [
            (b"9", b"Date: Thu, 17 Dec 2026 10:00:00 +0000\r\nSubject: test\r\n\r\nmarker")
        ]

    monkeypatch.setattr(FakeIMAP4SSL, "uid", uid)
    monkeypatch.setattr(FakeIMAP4SSL, "response", lambda self, key: (key, [b"42"]), raising=False)
    batch = await YandexIMAPClient("imap.example.test", 993).fetch_new(
        "user", "test", "INBOX", "42", 8, 5, since="2026-12-01"
    )
    assert [item.uid for item in batch.messages] == [9]
    imap = FakeIMAP4SSL.instances[-1]
    assert imap.select_args == ("INBOX", True)
    assert imap.uid_calls == [
        ("search", None, "UID 9:* SINCE 01-Dec-2026"),
        ("fetch", "9", "(BODY.PEEK[])"),
    ]
