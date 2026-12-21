from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime

from rich.markup import escape
from rich.table import Table
from rich.text import Text


@dataclass(frozen=True)
class ChatData:
    id: int
    name: str
    chat_type: str
    unread_count: int
    pinned: bool
    date: datetime | None


@dataclass(frozen=True)
class ReactionData:
    reaction: str
    count: int


@dataclass(frozen=True)
class MessageData:
    id: int
    text: str
    chat_name: str
    sender_name: str
    date: datetime
    sender_username: str | None = None
    sender_id: int | None = None
    reply_to_msg_id: int | None = None
    media_type: str | None = None
    media_filename: str | None = None
    reactions: tuple[ReactionData, ...] = ()


def _truncate(text: str, max_lines: int = 3) -> str:
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text
    return "\n".join(lines[:max_lines]) + " ..."


def format_message_jsonl(msg: MessageData, **flags: bool) -> str:
    """Serialize a MessageData to a single JSON line.

    Extra boolean flags (e.g. target=True, replied_to=True) are merged
    into the dict before serialization.
    """
    d = asdict(msg)
    d["date"] = msg.date.isoformat()
    for key, value in flags.items():
        if value:
            d[key] = True
    return json.dumps(d, ensure_ascii=False)


def _reactions_summary(msg: MessageData) -> str:
    return " ".join(f"{r.reaction} {r.count}" for r in msg.reactions)


def _message_cell(msg: MessageData) -> str:
    parts = [escape(_truncate(msg.text))]
    if msg.media_type:
        parts.append(escape(f"[{msg.media_type}]"))
    if msg.reactions:
        parts.append(escape(f"({_reactions_summary(msg)})"))
    return " ".join(p for p in parts if p)


def format_search_results(messages: list[MessageData]) -> Table:
    """Build a Rich Table for search results."""
    table = Table(show_header=True, header_style="bold")
    table.add_column("Date", style="dim", no_wrap=True)
    table.add_column("Chat")
    table.add_column("Sender")
    table.add_column("Message")

    for msg in messages:
        table.add_row(
            msg.date.strftime("%Y-%m-%d %H:%M"),
            escape(msg.chat_name),
            escape(msg.sender_name),
            _message_cell(msg),
        )

    return table


def format_context(
    messages: list[MessageData],
    target_id: int,
    replied_to: MessageData | None = None,
) -> Text:
    """Build a Rich Text for context view.

    The target message is highlighted. If replied_to is provided, it's
    shown above the target with a separator.
    """
    output = Text()

    if replied_to:
        output.append(
            f"  >> {replied_to.sender_name}: {replied_to.text}\n",
            style="dim italic",
        )
        output.append("  " + "-" * 40 + "\n", style="dim")

    for msg in messages:
        ts = msg.date.strftime("%H:%M")
        line = f"[{ts}] {msg.sender_name}: {msg.text}"
        if msg.reactions:
            line += f" ({_reactions_summary(msg)})"
        line += "\n"
        if msg.id == target_id:
            output.append(line, style="bold yellow")
        else:
            output.append(line)

    return output


def format_chat_jsonl(chat: ChatData) -> str:
    """Serialize a ChatData to a single JSON line."""
    d = asdict(chat)
    if chat.date:
        d["date"] = chat.date.isoformat()
    else:
        d["date"] = None
    return json.dumps(d, ensure_ascii=False)


def format_chats_table(chats: list[ChatData]) -> Table:
    """Build a Rich Table for chat listing."""
    table = Table(show_header=True, header_style="bold")
    table.add_column("Name")
    table.add_column("Type", style="dim")
    table.add_column("Unread", justify="right")
    table.add_column("Last message", style="dim", no_wrap=True)

    for chat in chats:
        unread = str(chat.unread_count) if chat.unread_count else ""
        date = chat.date.strftime("%Y-%m-%d") if chat.date else ""
        table.add_row(escape(chat.name), chat.chat_type, unread, date)

    return table


def format_auth_status(
    authenticated: bool,
    phone: str | None = None,
    session_exists: bool = False,
    session_store: str = "file",
) -> Text:
    """Build a Rich Text for auth status display."""
    output = Text()

    if authenticated:
        output.append("Status: ", style="bold")
        output.append("authenticated\n", style="green")
    else:
        output.append("Status: ", style="bold")
        output.append("not authenticated\n", style="red")

    if phone:
        output.append("Phone: ", style="bold")
        output.append(f"{phone}\n")

    output.append("Session: ", style="bold")
    if session_exists:
        if session_store == "keychain":
            output.append("stored in keychain\n", style="green")
        else:
            output.append("stored locally\n", style="green")
    else:
        output.append(f"none ({session_store})\n", style="red")

    return output


_HALF_BLOCKS = {
    (True, True): "█",
    (True, False): "▀",
    (False, True): "▄",
    (False, False): " ",
}


def format_qr(data: str) -> Text:
    """Render data as a terminal QR code, two module rows per line."""
    import qrcode

    qr = qrcode.QRCode(border=4, error_correction=qrcode.constants.ERROR_CORRECT_L)
    qr.add_data(data)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    if len(matrix) % 2:
        matrix.append([False] * len(matrix[0]))
    lines = [
        "".join(_HALF_BLOCKS[(t, b)] for t, b in zip(top, bottom, strict=True))
        for top, bottom in zip(matrix[::2], matrix[1::2], strict=True)
    ]
    # Pinned colors: dark themes would otherwise invert the code, which scanners reject.
    return Text("\n".join(lines), style="black on white")
