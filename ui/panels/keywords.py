from datetime import datetime

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widget import Widget
from textual.widgets import Button, DataTable, Input, Label, Static

from db.database import get_session
from db.models import Entity, Keyword


class KeywordsPanel(Widget):
    BINDINGS = [
        Binding("t", "toggle_keyword", "Toggle Active"),
        Binding("d", "delete_keyword", "Delete"),
    ]

    DEFAULT_CSS = """
    KeywordsPanel {
        layout: vertical;
        padding: 1 2;
    }
    #kw-title {
        text-style: bold;
        color: $primary;
        margin-bottom: 1;
    }
    #kw-add-row {
        height: 3;
        margin-bottom: 1;
    }
    #kw-input {
        width: 1fr;
        margin-right: 1;
    }
    #kw-add-btn {
        width: 12;
    }
    #kw-table {
        height: 1fr;
    }
    #kw-hint {
        color: $text-muted;
        margin-top: 1;
    }
    """

    def __init__(self):
        super().__init__()
        self._selected_keyword_id: int | None = None

    def compose(self) -> ComposeResult:
        yield Static("Keywords", id="kw-title")
        with Horizontal(id="kw-add-row"):
            yield Input(placeholder="Enter keyword to search on Telegram...", id="kw-input")
            yield Button("Add", variant="primary", id="kw-add-btn")
        yield DataTable(id="kw-table", cursor_type="row")
        yield Static("[T] Toggle active   [D] Delete", id="kw-hint")

    def on_mount(self) -> None:
        self._build_table()

    def _build_table(self) -> None:
        table = self.query_one("#kw-table", DataTable)
        table.clear(columns=True)
        table.add_columns("Keyword", "Active", "Added", "Entities Found")

        try:
            with get_session() as session:
                keywords = session.query(Keyword).order_by(Keyword.added_at.desc()).all()
                for kw in keywords:
                    count = (
                        session.query(Entity)
                        .filter_by(discovery_keyword=kw.term)
                        .count()
                    )
                    active_str = "✓ yes" if kw.active else "✗ no"
                    added_str = kw.added_at.strftime("%Y-%m-%d") if kw.added_at else ""
                    table.add_row(
                        kw.term,
                        active_str,
                        added_str,
                        str(count),
                        key=str(kw.id),
                    )
        except Exception as e:
            self.notify(f"Error loading keywords: {e}", severity="error")

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.row_key and event.row_key.value:
            self._selected_keyword_id = int(event.row_key.value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "kw-add-btn":
            self._add_keyword()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "kw-input":
            self._add_keyword()

    def _add_keyword(self) -> None:
        inp = self.query_one("#kw-input", Input)
        term = inp.value.strip().lower()
        if not term:
            return
        try:
            with get_session() as session:
                exists = session.query(Keyword).filter_by(term=term).first()
                if exists:
                    self.notify(f"'{term}' already in keyword list.", severity="warning")
                    return
                session.add(Keyword(term=term, active=1, added_at=datetime.utcnow()))
                session.commit()
            inp.value = ""
            self._build_table()
            self.notify(f"Added keyword: {term}")
        except Exception as e:
            self.notify(f"Error adding keyword: {e}", severity="error")

    def action_toggle_keyword(self) -> None:
        if self._selected_keyword_id is None:
            self.notify("Select a keyword first.", severity="warning")
            return
        try:
            with get_session() as session:
                kw = session.get(Keyword, self._selected_keyword_id)
                if kw:
                    kw.active = 0 if kw.active else 1
                    session.commit()
                    state = "active" if kw.active else "inactive"
                    self.notify(f"'{kw.term}' is now {state}.")
            self._build_table()
        except Exception as e:
            self.notify(f"Error toggling keyword: {e}", severity="error")

    def action_delete_keyword(self) -> None:
        if self._selected_keyword_id is None:
            self.notify("Select a keyword first.", severity="warning")
            return
        try:
            with get_session() as session:
                kw = session.get(Keyword, self._selected_keyword_id)
                if kw:
                    self.notify(f"Deleted keyword: {kw.term}")
                    session.delete(kw)
                    session.commit()
            self._selected_keyword_id = None
            self._build_table()
        except Exception as e:
            self.notify(f"Error deleting keyword: {e}", severity="error")
