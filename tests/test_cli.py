from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from telethon.errors import UnauthorizedError
from typer.testing import CliRunner

from tgcli.cli import app
from tgcli.formatting import ChatData, MessageData, ReactionData

runner = CliRunner()


class TestAuthLogin:
    @patch("tgcli.auth.login", new_callable=AsyncMock)
    def test_login_success(self, mock_login):
        result = runner.invoke(app, ["auth", "login"])

        assert result.exit_code == 0
        assert "Login successful" in result.output

    @patch("tgcli.auth.login", new_callable=AsyncMock, side_effect=RuntimeError("fail"))
    def test_login_failure(self, mock_login):
        result = runner.invoke(app, ["auth", "login"])

        assert result.exit_code == 1


class TestAuthQr:
    @patch("tgcli.auth.login_qr", new_callable=AsyncMock)
    def test_qr_success(self, mock_qr):
        result = runner.invoke(app, ["auth", "qr"])

        assert result.exit_code == 0
        assert "Login successful" in result.output

    @patch(
        "tgcli.auth.login_qr",
        new_callable=AsyncMock,
        side_effect=TimeoutError("No device scanned the QR code within 300s."),
    )
    def test_qr_timeout(self, mock_qr):
        result = runner.invoke(app, ["auth", "qr"])

        assert result.exit_code == 1
        assert "No device scanned" in result.output

    @patch("tgcli.auth.login_qr", new_callable=AsyncMock, side_effect=KeyboardInterrupt)
    def test_qr_ctrl_c_exits_1(self, mock_qr):
        result = runner.invoke(app, ["auth", "qr"])

        assert result.exit_code == 1
        assert "Aborted" in result.output

    def test_qr_code_and_url_go_to_stderr_only(self):
        url = "tg://login?token=AQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"

        async def fake_login_qr(on_url, password, timeout):
            on_url(url)

        with patch("tgcli.auth.login_qr", fake_login_qr):
            result = runner.invoke(app, ["auth", "qr"])

        assert result.exit_code == 0
        assert url in result.stderr
        assert "█" in result.stderr
        assert url not in result.stdout

    @patch("tgcli.auth.login_qr", new_callable=AsyncMock)
    def test_qr_timeout_flag_is_passed_through(self, mock_qr):
        result = runner.invoke(app, ["auth", "qr", "--timeout", "60"])

        assert result.exit_code == 0
        assert mock_qr.await_args.kwargs["timeout"] == 60

    def test_qr_announces_a_fresh_code(self):
        async def fake_login_qr(on_url, password, timeout):
            on_url("tg://login?token=a")
            on_url("tg://login?token=b")

        with patch("tgcli.auth.login_qr", fake_login_qr):
            result = runner.invoke(app, ["auth", "qr"])

        assert result.stderr.count("Code expired. Fresh code") == 1

    def test_qr_shows_password_hint_once(self):
        async def fake_login_qr(on_url, password, timeout):
            password("dog's name")
            password("dog's name")

        with (
            patch("tgcli.auth.login_qr", fake_login_qr),
            patch("getpass.getpass", return_value="pw"),
        ):
            result = runner.invoke(app, ["auth", "qr"])

        assert result.stderr.count("Password hint: dog's name") == 1
        assert "Wrong password. 2 attempt(s) left." in result.stderr


class TestAuthLogout:
    @patch("tgcli.auth.logout", new_callable=AsyncMock)
    def test_logout_success(self, mock_logout):
        result = runner.invoke(app, ["auth", "logout"])

        assert result.exit_code == 0
        assert "Logged out" in result.output


class TestAuthMigrateSession:
    @patch("tgcli.auth.migrate_session")
    def test_migrate_session_success(self, mock_migrate):
        mock_migrate.return_value = {
            "migrated": True,
            "deleted_keychain": False,
            "path": "/tmp/session",
        }

        result = runner.invoke(app, ["auth", "migrate-session"])

        assert result.exit_code == 0
        mock_migrate.assert_called_once_with(delete_keychain=False)
        assert "Session migrated to /tmp/session" in result.output

    @patch("tgcli.auth.migrate_session")
    def test_migrate_session_delete_keychain(self, mock_migrate):
        mock_migrate.return_value = {
            "migrated": True,
            "deleted_keychain": True,
            "path": "/tmp/session",
        }

        result = runner.invoke(app, ["auth", "migrate-session", "--delete-keychain"])

        assert result.exit_code == 0
        mock_migrate.assert_called_once_with(delete_keychain=True)
        assert "Deleted legacy keychain session" in result.output

    @patch("tgcli.auth.migrate_session")
    def test_migrate_session_missing(self, mock_migrate):
        mock_migrate.return_value = {
            "migrated": False,
            "deleted_keychain": False,
            "path": "/tmp/session",
        }

        result = runner.invoke(app, ["auth", "migrate-session"])

        assert result.exit_code == 1
        assert "No keychain session found" in result.output


class TestAuthStatus:
    @patch("tgcli.auth.get_status", new_callable=AsyncMock)
    def test_status_authenticated(self, mock_status):
        mock_status.return_value = {
            "authenticated": True,
            "phone": "+1***99",
            "session_exists": True,
            "session_store": "file",
        }
        result = runner.invoke(app, ["auth", "status"])

        assert result.exit_code == 0
        assert "authenticated" in result.output

    @patch("tgcli.auth.get_status", new_callable=AsyncMock)
    def test_status_not_authenticated(self, mock_status):
        mock_status.return_value = {
            "authenticated": False,
            "phone": None,
            "session_exists": False,
            "session_store": "file",
        }
        result = runner.invoke(app, ["auth", "status"])

        assert result.exit_code == 0
        assert "not authenticated" in result.output

    @patch(
        "tgcli.auth.get_status",
        new_callable=AsyncMock,
        side_effect=SystemExit("credentials not found"),
    )
    def test_status_config_error_exits_1(self, mock_status):
        result = runner.invoke(app, ["auth", "status"])

        assert result.exit_code == 1
        assert "Configuration error" in result.output


class TestAuthSmart:
    """Tests for bare `tg auth` (no subcommand)."""

    @patch("tgcli.auth.get_status", new_callable=AsyncMock)
    @patch("tgcli.config.load_config")
    def test_auth_already_logged_in_shows_status(self, mock_load, mock_status):
        mock_load.return_value = MagicMock()
        mock_status.return_value = {
            "authenticated": True,
            "phone": "+1***99",
            "session_exists": True,
            "session_store": "file",
        }
        result = runner.invoke(app, ["auth"])

        assert result.exit_code == 0
        assert "authenticated" in result.output
        assert "tg auth logout" in result.output

    @patch("tgcli.auth.login", new_callable=AsyncMock)
    @patch("tgcli.auth.get_status", new_callable=AsyncMock)
    @patch("tgcli.config.load_config")
    def test_auth_not_logged_in_triggers_login(
        self, mock_load, mock_status, mock_login
    ):
        mock_load.return_value = MagicMock()
        mock_status.return_value = {
            "authenticated": False,
            "phone": None,
            "session_exists": False,
            "session_store": "file",
        }
        result = runner.invoke(app, ["auth"], input="phone\n")

        assert result.exit_code == 0
        assert "Login successful" in result.output
        mock_login.assert_awaited_once()

    @patch("tgcli.auth.login_qr", new_callable=AsyncMock)
    @patch("tgcli.auth.get_status", new_callable=AsyncMock)
    @patch("tgcli.config.load_config")
    def test_auth_not_logged_in_defaults_to_qr(self, mock_load, mock_status, mock_qr):
        mock_load.return_value = MagicMock()
        mock_status.return_value = {
            "authenticated": False,
            "phone": None,
            "session_exists": False,
            "session_store": "file",
        }
        result = runner.invoke(app, ["auth"], input="\n")

        assert result.exit_code == 0
        assert "Login successful" in result.output
        mock_qr.assert_awaited_once()

    @patch("webbrowser.open")
    @patch("tgcli.auth.login", new_callable=AsyncMock)
    @patch("tgcli.auth.get_status", new_callable=AsyncMock)
    @patch("tgcli.config.write_config")
    @patch(
        "tgcli.config.load_config",
        side_effect=[SystemExit("credentials not found"), None],
    )
    def test_auth_no_config_prompts_and_creates(
        self, mock_load, mock_write, mock_status, mock_login, mock_wb_open
    ):
        mock_write.return_value = "/tmp/config.toml"
        mock_status.return_value = {
            "authenticated": False,
            "phone": None,
            "session_exists": False,
            "session_store": "file",
        }
        # Input: Enter to open browser, api_id, api_hash, phone login method
        result = runner.invoke(app, ["auth"], input="\n123456\nabc123\n2\n")

        assert result.exit_code == 0
        mock_write.assert_called_once_with(123456, "abc123")

    @patch("tgcli.config.load_config", side_effect=ValueError("invalid literal"))
    def test_auth_malformed_config_exits_1(self, mock_load):
        result = runner.invoke(app, ["auth"])

        assert result.exit_code == 1
        assert "Config error" in result.output


class TestChats:
    @patch("tgcli.client.create_client")
    @patch("tgcli.client.list_chats", new_callable=AsyncMock)
    def test_chats_jsonl_includes_id(self, mock_list_chats, mock_create):
        mock_create.return_value = AsyncMock()
        mock_list_chats.return_value = [
            ChatData(
                id=123,
                name="Mira Vale | Example",
                chat_type="user",
                unread_count=0,
                pinned=False,
                date=None,
            )
        ]

        result = runner.invoke(app, ["chats"])

        assert result.exit_code == 0
        assert json.loads(result.stdout)["id"] == 123
        assert result.stderr == ""

    @patch("tgcli.client.create_client")
    def test_chats_lists_entity_id_from_dialog(self, mock_create):
        async def dialogs(**kwargs):
            yield SimpleNamespace(
                id=-1000000000123,
                name="Mira Vale | Example",
                entity=SimpleNamespace(id=123),
                unread_count=0,
                pinned=False,
                date=None,
            )

        client = AsyncMock()
        client.iter_dialogs = MagicMock(side_effect=dialogs)
        mock_create.return_value = client

        result = runner.invoke(app, ["chats", "--filter", "mira"])

        assert result.exit_code == 0
        assert json.loads(result.stdout)["id"] == 123
        assert result.stderr == ""

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.list_chats", new_callable=AsyncMock)
    def test_chats_unauthorized_exits_2(self, mock_list_chats, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        mock_list_chats.side_effect = UnauthorizedError(None, None)

        result = runner.invoke(app, ["chats"])

        assert result.exit_code == 2
        assert "Not authenticated" in result.output


class TestRead:
    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_jsonl_default(self, mock_read, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        mock_read.return_value = [
            MessageData(
                id=1,
                text="hello",
                chat_name="Group",
                sender_name="Alice",
                sender_username="alice_user",
                sender_id=1001,
                date=datetime(2025, 6, 15, 12, 0, tzinfo=UTC),
            ),
        ]
        result = runner.invoke(app, ["read", "Group"])

        assert result.exit_code == 0
        line = json.loads(result.output.strip())
        assert line["text"] == "hello"
        assert line["sender_name"] == "Alice"
        assert line["sender_username"] == "alice_user"
        assert line["sender_id"] == 1001

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_pretty(self, mock_read, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        mock_read.return_value = [
            MessageData(
                id=1,
                text="hello world",
                chat_name="Group",
                sender_name="Bob",
                date=datetime(2025, 6, 15, 12, 0, tzinfo=UTC),
            ),
        ]
        result = runner.invoke(app, ["read", "Group", "--pretty"])

        assert result.exit_code == 0
        assert "hello world" in result.output

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_no_results(self, mock_read, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        mock_read.return_value = []

        result = runner.invoke(app, ["read", "Group"])

        assert result.exit_code == 0
        assert "No messages found" in result.output

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_query_no_match_stops_at_scan_cap(self, mock_read, mock_create):
        client = AsyncMock()
        mock_create.return_value = client

        async def _capped(*args, scan, on_scan_cap, **kwargs):
            on_scan_cap(scan, datetime(2025, 6, 1, 12, 0, tzinfo=UTC))
            return []

        mock_read.side_effect = _capped

        result = runner.invoke(
            app, ["read", "Group", "--query", "fooms", "--scan", "10"]
        )

        assert result.exit_code == 0
        assert "No messages found" in result.output
        back_to = (
            datetime(2025, 6, 1, 12, 0, tzinfo=UTC).astimezone().strftime("%Y-%m-%d")
        )
        assert (
            f"scan cap reached: 10 messages read back to {back_to}; "
            "narrow with --after or raise --scan"
        ) in result.output
        assert mock_read.call_args.kwargs["scan"] == 10

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_scan_defaults_to_2000(self, mock_read, mock_create):
        mock_create.return_value = AsyncMock()
        mock_read.return_value = []

        result = runner.invoke(app, ["read", "Group", "-q", "x"])

        assert result.exit_code == 0
        assert mock_read.call_args.kwargs["scan"] == 2000
        assert "scan cap reached" not in result.output

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_unauthorized_exits_2(self, mock_read, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        mock_read.side_effect = UnauthorizedError(None, None)

        result = runner.invoke(app, ["read", "Group"])

        assert result.exit_code == 2
        assert "Not authenticated" in result.output

    @patch(
        "tgcli.client.create_client", side_effect=SystemExit("credentials not found")
    )
    def test_read_config_error_exits_1(self, mock_create):
        result = runner.invoke(app, ["read", "Group"])

        assert result.exit_code == 1
        assert "Configuration error" in result.output

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_head(self, mock_read, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        mock_read.return_value = [
            MessageData(
                id=1,
                text="oldest",
                chat_name="Group",
                sender_name="Alice",
                date=datetime(2025, 6, 15, 12, 0, tzinfo=UTC),
            ),
        ]
        result = runner.invoke(app, ["read", "Group", "--head"])

        assert result.exit_code == 0
        mock_read.assert_awaited_once()
        call_kwargs = mock_read.call_args[1]
        assert call_kwargs["reverse"] is True

    def test_read_invalid_date(self):
        result = runner.invoke(app, ["read", "Group", "--after", "not-a-date"])

        assert result.exit_code == 1
        assert "Invalid date format" in result.output

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_query_flag(self, mock_read, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        mock_read.return_value = []
        result = runner.invoke(app, ["read", "Group", "--query", "hello"])

        assert result.exit_code == 0
        mock_read.assert_awaited_once()
        call_kwargs = mock_read.call_args[1]
        assert call_kwargs["query"] == "hello"

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_q_shorthand(self, mock_read, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        mock_read.return_value = []
        result = runner.invoke(app, ["read", "Group", "-q", "hello"])

        assert result.exit_code == 0
        call_kwargs = mock_read.call_args[1]
        assert call_kwargs["query"] == "hello"

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_from_flag(self, mock_read, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        mock_read.return_value = []
        result = runner.invoke(app, ["read", "Group", "--from", "Alice"])

        assert result.exit_code == 0
        mock_read.assert_awaited_once()
        call_kwargs = mock_read.call_args[1]
        assert call_kwargs["from_"] == "Alice"

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_query_and_from(self, mock_read, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        mock_read.return_value = []
        result = runner.invoke(app, ["read", "Group", "-q", "hello", "--from", "Alice"])

        assert result.exit_code == 0
        call_kwargs = mock_read.call_args[1]
        assert call_kwargs["query"] == "hello"
        assert call_kwargs["from_"] == "Alice"


class TestMediaFields:
    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_jsonl_without_media(self, mock_read, mock_create):
        mock_create.return_value = AsyncMock()
        mock_read.return_value = [
            MessageData(
                id=1,
                text="hello",
                chat_name="Group",
                sender_name="Alice",
                date=datetime(2025, 6, 15, 12, 0, tzinfo=UTC),
            ),
        ]
        result = runner.invoke(app, ["read", "Group"])

        assert result.exit_code == 0
        line = json.loads(result.output.strip())
        assert line["media_type"] is None
        assert line["media_filename"] is None
        assert line["reactions"] == []
        assert list(line)[-3:] == ["media_type", "media_filename", "reactions"]

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_jsonl_with_media(self, mock_read, mock_create):
        mock_create.return_value = AsyncMock()
        mock_read.return_value = [
            MessageData(
                id=1,
                text="see attached",
                chat_name="Group",
                sender_name="Alice",
                date=datetime(2025, 6, 15, 12, 0, tzinfo=UTC),
                media_type="document",
                media_filename="report.pdf",
            ),
        ]
        result = runner.invoke(app, ["read", "Group"])

        assert result.exit_code == 0
        line = json.loads(result.output.strip())
        assert line["media_type"] == "document"
        assert line["media_filename"] == "report.pdf"

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_pretty_marks_media_without_filename(self, mock_read, mock_create):
        mock_create.return_value = AsyncMock()
        mock_read.return_value = [
            MessageData(
                id=1,
                text="",
                chat_name="Group",
                sender_name="Alice",
                date=datetime(2025, 6, 15, 12, 0, tzinfo=UTC),
                media_type="photo",
                media_filename="secret.jpg",
            ),
        ]
        result = runner.invoke(app, ["read", "Group", "--pretty"])

        assert result.exit_code == 0
        assert "[photo]" in result.output
        assert "secret.jpg" not in result.output

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_pretty_escapes_attacker_markup(self, mock_read, mock_create):
        mock_create.return_value = AsyncMock()
        mock_read.return_value = [
            MessageData(
                id=1,
                text="hi [/bold] [link=file:///etc/passwd]click[/link]",
                chat_name="[red]Group",
                sender_name="[bold]Alice",
                date=datetime(2025, 6, 15, 12, 0, tzinfo=UTC),
            ),
        ]
        result = runner.invoke(app, ["read", "Group", "--pretty"])

        assert result.exit_code == 0
        assert "[/bold]" in result.output
        assert "[red]Group" in result.output


class TestReactionFields:
    @patch("tgcli.client.create_client")
    @patch("tgcli.client.read_messages", new_callable=AsyncMock)
    def test_read_jsonl_and_pretty_with_reactions(self, mock_read, mock_create):
        mock_create.return_value = AsyncMock()
        mock_read.return_value = [
            MessageData(
                id=1,
                text="ship it",
                chat_name="Group",
                sender_name="Alice",
                date=datetime(2025, 6, 15, 12, 0, tzinfo=UTC),
                reactions=(ReactionData("👍", 3), ReactionData("custom:42", 1)),
            ),
        ]
        result = runner.invoke(app, ["read", "Group"])

        assert result.exit_code == 0
        line = json.loads(result.output.strip())
        assert line["reactions"] == [
            {"reaction": "👍", "count": 3},
            {"reaction": "custom:42", "count": 1},
        ]

        result = runner.invoke(app, ["read", "Group", "--pretty"])
        assert result.exit_code == 0
        assert "(👍 3 custom:42 1)" in result.output


class TestMedia:
    @patch("tgcli.client.create_client")
    @patch("tgcli.client.download_media", new_callable=AsyncMock)
    def test_media_prints_json(self, mock_download, mock_create):
        mock_create.return_value = AsyncMock()
        mock_download.return_value = ("/tmp/out/report.pdf", "document")

        result = runner.invoke(app, ["media", "Group", "10", "--out", "/tmp/out"])

        assert result.exit_code == 0
        line = json.loads(result.output.strip())
        assert line == {
            "id": 10,
            "path": "/tmp/out/report.pdf",
            "media_type": "document",
        }
        mock_download.assert_awaited_once()
        assert mock_download.call_args[0][1:] == ("Group", 10, "/tmp/out")
        assert mock_download.call_args[1] == {
            "allow_archives": False,
            "max_bytes": 100 * 1024 * 1024,
        }

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.download_media", new_callable=AsyncMock)
    def test_media_allow_archives_flag(self, mock_download, mock_create):
        mock_create.return_value = AsyncMock()
        mock_download.return_value = ("/tmp/out/data.zip", "document")

        result = runner.invoke(
            app, ["media", "Group", "10", "--allow-archives", "--max-size", "5"]
        )

        assert result.exit_code == 0
        assert mock_download.call_args[1] == {
            "allow_archives": True,
            "max_bytes": 5 * 1024 * 1024,
        }

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.download_media", new_callable=AsyncMock)
    def test_media_no_attachment_exits_1(self, mock_download, mock_create):
        mock_create.return_value = AsyncMock()
        mock_download.side_effect = ValueError("Message 10 has no downloadable media.")

        result = runner.invoke(app, ["media", "Group", "10"])

        assert result.exit_code == 1
        assert "no downloadable media" in result.output

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.download_media", new_callable=AsyncMock)
    def test_media_unauthorized_exits_2(self, mock_download, mock_create):
        mock_create.return_value = AsyncMock()
        mock_download.side_effect = UnauthorizedError(None, None)

        result = runner.invoke(app, ["media", "Group", "10"])

        assert result.exit_code == 2
        assert "Not authenticated" in result.output


class TestContext:
    @patch("tgcli.client.create_client")
    @patch("tgcli.client.get_context", new_callable=AsyncMock)
    def test_context_pretty(self, mock_context, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        mock_context.return_value = (
            [
                MessageData(
                    id=10,
                    text="target msg",
                    chat_name="Group",
                    sender_name="Alice",
                    date=datetime(2025, 6, 15, 12, 0, tzinfo=UTC),
                ),
            ],
            10,
            None,
        )
        result = runner.invoke(app, ["context", "Group", "10", "--pretty"])

        assert result.exit_code == 0
        assert "target msg" in result.output

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.get_context", new_callable=AsyncMock)
    def test_context_jsonl_default(self, mock_context, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        replied = MessageData(
            id=9,
            text="original",
            chat_name="Group",
            sender_name="Bob",
            date=datetime(2025, 6, 15, 11, 0, tzinfo=UTC),
        )
        mock_context.return_value = (
            [
                MessageData(
                    id=9,
                    text="original",
                    chat_name="Group",
                    sender_name="Bob",
                    date=datetime(2025, 6, 15, 11, 0, tzinfo=UTC),
                ),
                MessageData(
                    id=10,
                    text="target msg",
                    chat_name="Group",
                    sender_name="Alice",
                    date=datetime(2025, 6, 15, 12, 0, tzinfo=UTC),
                    reply_to_msg_id=9,
                ),
            ],
            10,
            replied,
        )
        result = runner.invoke(app, ["context", "Group", "10"])

        assert result.exit_code == 0
        lines = result.output.strip().splitlines()
        assert len(lines) == 2
        first = json.loads(lines[0])
        assert first["text"] == "original"
        assert first.get("replied_to") is True
        assert "target" not in first
        second = json.loads(lines[1])
        assert second["text"] == "target msg"
        assert second.get("target") is True
        assert "replied_to" not in second

    @patch("tgcli.client.create_client")
    @patch("tgcli.client.get_context", new_callable=AsyncMock)
    def test_context_unauthorized_exits_2(self, mock_context, mock_create):
        client = AsyncMock()
        mock_create.return_value = client
        mock_context.side_effect = UnauthorizedError(None, None)

        result = runner.invoke(app, ["context", "Group", "10"])

        assert result.exit_code == 2
        assert "Not authenticated" in result.output

    @patch(
        "tgcli.client.create_client", side_effect=SystemExit("credentials not found")
    )
    def test_context_config_error_exits_1(self, mock_create):
        result = runner.invoke(app, ["context", "Group", "10"])

        assert result.exit_code == 1
        assert "Configuration error" in result.output


class TestChatResolutionFailures:
    @pytest.mark.parametrize("exact", [False, True])
    @patch("tgcli.client.create_client")
    def test_read_resolution_notice_keeps_stdout_jsonl(self, mock_create, exact):
        name = "Mira Vale" if exact else "Mira Vale | Example"
        entity = SimpleNamespace(id=123, first_name=name, last_name=None)
        message = SimpleNamespace(
            id=10,
            text="hello",
            date=datetime(2025, 6, 15, tzinfo=UTC),
            reply_to=None,
            media=None,
            sender_id=123,
            get_sender=AsyncMock(return_value=entity),
        )

        async def dialogs():
            yield SimpleNamespace(name=name, entity=entity)

        async def messages(*args, **kwargs):
            yield message

        client = AsyncMock()
        client.iter_dialogs = MagicMock(side_effect=dialogs)
        client.iter_messages = MagicMock(side_effect=messages)
        mock_create.return_value = client

        result = runner.invoke(app, ["read", "Mira Vale"])

        assert result.exit_code == 0
        assert json.loads(result.stdout)["chat_name"] == name
        assert result.stderr == (
            "" if exact else 'Resolved "Mira Vale" -> "Mira Vale | Example"\n'
        )

    @pytest.mark.parametrize("command", ["read", "context", "media"])
    @pytest.mark.parametrize(
        ("query", "names", "candidates"),
        [
            (
                "Mira Vale",
                ["Mira Vale | Example", "Mira Vale | Studio"],
                ["Mira Vale | Example", "Mira Vale | Studio"],
            ),
            ("zzzzzz", ["Project Alpha"], []),
            ("mira vlae", ["Mira Vale"], ["Mira Vale"]),
        ],
    )
    @patch("tgcli.client.create_client")
    def test_actual_resolver_errors_emit_json_to_stderr(
        self, mock_create, command, query, names, candidates
    ):
        async def dialogs():
            for index, name in enumerate(names):
                yield SimpleNamespace(name=name, entity=SimpleNamespace(id=index))

        client = AsyncMock()
        client.iter_dialogs = MagicMock(side_effect=dialogs)
        mock_create.return_value = client
        args = [command, query]
        if command != "read":
            args.append("10")

        result = runner.invoke(app, args)

        assert result.exit_code == 1
        assert result.stdout == ""
        assert f'Cannot find chat "{query}"' in result.stderr
        json_lines = [
            line for line in result.stderr.splitlines() if line.startswith("{")
        ]
        assert len(json_lines) == 1
        assert json.loads(json_lines[0]) == {
            "error": "chat_not_found",
            "query": query,
            "candidates": candidates,
        }
        human_lines = result.stderr.splitlines()[:-1]
        for candidate in candidates:
            assert json.dumps(candidate) in [line.rstrip("?") for line in human_lines]
        client.iter_dialogs.assert_called_once_with()

    @pytest.mark.parametrize("command", ["read", "context", "media"])
    @patch("tgcli.client.create_client")
    def test_structured_error_preserves_long_and_special_names(
        self, mock_create, command
    ):
        from tgcli.client import ChatResolutionError

        query = 'Mira "[red]" \\ 雪\n' + "long name " * 30
        candidates = [query + " Example", query + " Studio"]
        mock_create.return_value = AsyncMock()
        operation = {
            "read": "read_messages",
            "context": "get_context",
            "media": "download_media",
        }[command]
        args = [command, query] + ([] if command == "read" else ["10"])
        with patch(
            f"tgcli.client.{operation}",
            new_callable=AsyncMock,
            side_effect=ChatResolutionError(query, candidates),
        ):
            result = runner.invoke(app, args)

        assert result.exit_code == 1
        assert result.stdout == ""
        lines = [line for line in result.stderr.splitlines() if line.startswith("{")]
        assert len(lines) == 1
        assert json.loads(lines[0]) == {
            "error": "chat_not_found",
            "query": query,
            "candidates": candidates,
        }

    @pytest.mark.parametrize("chat_id", ["123", "-123", "-1000000000123"])
    @patch("tgcli.client.create_client")
    def test_numeric_chat_id_reaches_resolver(self, mock_create, chat_id):
        async def messages(*args, **kwargs):
            if False:
                yield

        client = AsyncMock()
        client.iter_messages = MagicMock(side_effect=messages)
        mock_create.return_value = client

        result = runner.invoke(app, ["read", "--", chat_id])

        assert result.exit_code == 0
        client.get_entity.assert_awaited_once_with(int(chat_id))
        client.iter_dialogs.assert_not_called()


class TestHelp:
    @pytest.mark.parametrize("command", ["read", "chats"])
    def test_help_describes_substring_and_numeric_ids(self, command):
        result = runner.invoke(app, [command, "--help"])

        assert result.exit_code == 0
        plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output).lower()
        assert "substring" in plain
        assert "id" in plain
        assert "name matching" in plain

    def test_main_help(self):
        result = runner.invoke(app, ["--help"])

        assert result.exit_code == 0
        assert "search" not in result.output.lower()
        assert "read" in result.output.lower()
        assert "context" in result.output.lower()
        assert "auth" in result.output.lower()
        assert "JSONL" in result.output
        assert "sender_username" in result.output
        assert "sender_id" in result.output
        assert "media_type" in result.output
        assert "media" in result.output

    def test_read_help_describes_sender_filter_and_schema(self):
        result = runner.invoke(app, ["read", "--help"])

        assert result.exit_code == 0
        assert "bare username" in result.output
        assert "numeric user ID" in result.output
        assert "sender_username" in result.output
        assert "sender_id" in result.output
        assert "media_type" in result.output
        assert "media_filename" in result.output

    def test_context_help_describes_jsonl_flags(self):
        result = runner.invoke(app, ["context", "--help"])

        assert result.exit_code == 0
        assert "same message fields" in result.output
        assert "target" in result.output
        assert "replied_to" in result.output
        assert "media_type" in result.output
        assert "media_filename" in result.output

    def test_media_help(self):
        result = runner.invoke(app, ["media", "--help"])

        assert result.exit_code == 0
        assert "media_type" in result.output
        # CI renders help with color, and Rich splits option names into
        # several style spans, so strip ANSI codes before matching.
        plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
        assert "--out" in plain
        assert "--allow-archives" in plain
        assert "--max-size" in plain
        assert "no downloadable media" in plain

    def test_auth_help(self):
        result = runner.invoke(app, ["auth", "--help"])

        assert result.exit_code == 0
        assert "login" in result.output.lower()
        assert "logout" in result.output.lower()
        assert "migrate-session" in result.output.lower()
        assert "status" in result.output.lower()
