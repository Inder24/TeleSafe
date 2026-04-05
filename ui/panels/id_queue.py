from datetime import datetime

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widget import Widget
from textual.widgets import Button, DataTable, Input, Label, Static

from db.database import get_session
from db.models import IdQueue


class IdQueuePanel(Widget):
    BINDINGS = [
        Binding("d", "delete_item", "Delete"),
    ]

    DEFAULT_CSS = """
    IdQueuePanel {
        layout: vertical;
        padding: 1 2;
    }
    #iq-title {
        text-style: bold;
        color: $primary;
        margin-bottom: 1;
    }
    #iq-form {
        height: auto;
        border: solid $panel-lighten-2;
        padding: 1 2;
        margin-bottom: 1;
    }
    #iq-form Label { margin-bottom: 0; }
    #iq-form Input { margin-bottom: 1; }
    #iq-id-input  { margin-right: 1; }
    #iq-add-btn   { width: 18; margin-top: 1; }
    #iq-table     { height: 1fr; }
    #iq-hint      { color: $text-muted; margin-top: 1; }
    #iq-count     { color: $primary; margin-bottom: 1; }
    """

    def compose(self) -> ComposeResult:
        yield Static("ID Queue", id="iq-title")
        yield Static("", id="iq-count")

        with Vertical(id="iq-form"):
            yield Label("Telegram ID or @username:")
            yield Input(placeholder="@username  or  1234567890", id="iq-id-input")
            yield Label("Note (optional — what made this suspicious?):")
            yield Input(placeholder="e.g. spotted in channel X", id="iq-note-input")
            yield Button("Add to Queue", variant="primary", id="iq-add-btn")

        yield DataTable(id="iq-table", cursor_type="row")
        yield Static("[D] Delete selected", id="iq-hint")

    def on_mount(self) -> None:
        self._build_table()

    def _build_table(self) -> None:
        table = self.query_one("#iq-table", DataTable)
        table.clear(columns=True)
        table.add_columns("ID / Username", "Note", "Submitted", "Status")

        pending_count = 0
        try:
            with get_session() as session:
                items = session.query(IdQueue).order_by(IdQueue.submitted_at.desc()).all()
                for item in items:
                    identifier = item.username or str(item.telegram_id or "")
                    note = (item.note or "")[:40]
                    submitted = item.submitted_at.strftime("%Y-%m-%d %H:%M") if item.submitted_at else ""
                    status = "processed" if item.processed else "pending"
                    if not item.processed:
                        pending_count += 1
                    table.add_row(
                        identifier,
                        note,
                        submitted,
                        status,
                        key=str(item.id),
                    )
        except Exception as e:
            self.notify(f"Error loading queue: {e}", severity="error")

        count_widget = self.query_one("#iq-count", Static)
        count_widget.update(f"{pending_count} pending in queue")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "iq-add-btn":
            self._add_to_queue()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id in ("iq-id-input", "iq-note-input"):
            self._add_to_queue()

    def _add_to_queue(self) -> None:
        raw = self.query_one("#iq-id-input", Input).value.strip()
        note = self.query_one("#iq-note-input", Input).value.strip()

        if not raw:
            self.notify("Enter a Telegram ID or @username.", severity="warning")
            return

        # Determine if it's a numeric ID or a @username
        telegram_id = None
        username = None
        if raw.lstrip("@").isdigit():
            telegram_id = int(raw.lstrip("@"))
        else:
            username = raw.lstrip("@")

        try:
            with get_session() as session:
                # Prevent duplicates in the unprocessed queue
                existing = (
                    session.query(IdQueue)
                    .filter_by(processed=0)
                    .filter(
                        (IdQueue.telegram_id == telegram_id) if telegram_id
                        else (IdQueue.username == username)
                    )
                    .first()
                )
                if existing:
                    self.notify(f"'{raw}' is already in the queue.", severity="warning")
                    return

                session.add(IdQueue(
                    telegram_id=telegram_id,
                    username=username,
                    note=note or None,
                    submitted_at=datetime.utcnow(),
                    submitted_by="operator",
                ))
                session.commit()

            self.query_one("#iq-id-input", Input).value = ""
            self.query_one("#iq-note-input", Input).value = ""
            self._build_table()
            self.notify(f"Added '{raw}' to the queue.")
        except Exception as e:
            self.notify(f"Error adding to queue: {e}", severity="error")

    def action_delete_item(self) -> None:
        table = self.query_one("#iq-table", DataTable)
        if table.row_count == 0:
            return
        if not hasattr(self, "_selected_item_id") or self._selected_item_id is None:
            self.notify("Select a row first.", severity="warning")
            return
        try:
            with get_session() as session:
                item = session.get(IdQueue, self._selected_item_id)
                if item:
                    session.delete(item)
                    session.commit()
            self._selected_item_id = None
            self._build_table()
            self.notify("Removed from queue.")
        except Exception as e:
            self.notify(f"Error deleting item: {e}", severity="error")

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.row_key and event.row_key.value:
            self._selected_item_id = int(event.row_key.value)
