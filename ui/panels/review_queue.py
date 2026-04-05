import webbrowser

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Button, DataTable, Input, Label, Select, Static

from db.database import get_session
from db.models import Entity


# ---------------------------------------------------------------------------
# Flag dialog — modal that asks for investigator notes before flagging
# ---------------------------------------------------------------------------

class FlagDialog(ModalScreen):
    """Small modal to collect a note before flagging an entity."""

    DEFAULT_CSS = """
    FlagDialog {
        align: center middle;
    }
    #flag-box {
        width: 60;
        height: auto;
        border: solid $warning;
        padding: 2 3;
        background: $surface;
    }
    #flag-title {
        text-style: bold;
        color: $warning;
        margin-bottom: 1;
    }
    #flag-input { margin-bottom: 1; }
    #flag-buttons { height: 3; }
    #flag-cancel  { margin-right: 1; }
    """

    def __init__(self, username: str):
        super().__init__()
        self.username = username

    def compose(self) -> ComposeResult:
        from textual.containers import Container
        yield Container(
            Static(f"Flag: {self.username or 'this entity'}", id="flag-title"),
            Label("What did you observe? (required)"),
            Input(placeholder="Describe why this account is suspicious...", id="flag-input"),
            Horizontal(
                Button("Cancel", id="flag-cancel"),
                Button("Flag it", variant="warning", id="flag-confirm"),
                id="flag-buttons",
            ),
            id="flag-box",
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "flag-confirm":
            notes = self.query_one("#flag-input", Input).value.strip()
            if not notes:
                self.notify("Please add a note before flagging.", severity="warning")
                return
            self.dismiss(notes)
        else:
            self.dismiss(None)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        notes = event.value.strip()
        if not notes:
            self.notify("Please add a note before flagging.", severity="warning")
            return
        self.dismiss(notes)


# ---------------------------------------------------------------------------
# Review Queue panel
# ---------------------------------------------------------------------------

STATUS_OPTIONS = [
    ("All (pending + flagged)", "all"),
    ("Pending",                 "pending"),
    ("Flagged",                 "flagged"),
    ("Dismissed",               "dismissed"),
]

SOURCE_ICONS = {
    "keyword_search": "kw",
    "id_queue":       "id",
    "similar_name":   "sim",
}

TYPE_ICONS = {
    "user":    "👤",
    "channel": "📢",
    "group":   "👥",
}


class ReviewQueuePanel(Widget):
    BINDINGS = [
        Binding("f",     "flag",    "Flag"),
        Binding("d",     "dismiss", "Dismiss"),
        Binding("v",     "view",    "View on Telegram"),
        Binding("u",     "unflag",  "Un-flag"),
        Binding("r",     "refresh", "Refresh"),
    ]

    DEFAULT_CSS = """
    ReviewQueuePanel {
        layout: vertical;
        padding: 1 2;
    }
    #rq-title { text-style: bold; color: $primary; margin-bottom: 1; }
    #rq-toolbar { height: 3; margin-bottom: 1; }
    #rq-count  { width: auto; content-align: left middle; margin-right: 2; }
    #rq-filter { width: 30; }
    #rq-table  { height: 1fr; }
    #rq-detail {
        height: 6;
        border: solid $panel-lighten-2;
        padding: 0 1;
        margin-top: 1;
        color: $text-muted;
    }
    #rq-hint   { color: $text-muted; margin-top: 1; }
    """

    def __init__(self):
        super().__init__()
        self._selected_entity_id: int | None = None
        self._filter = "all"

    def compose(self) -> ComposeResult:
        yield Static("Review Queue", id="rq-title")
        with Horizontal(id="rq-toolbar"):
            yield Static("", id="rq-count")
            yield Select(
                [(label, val) for label, val in STATUS_OPTIONS],
                value="all",
                id="rq-filter",
            )
        yield DataTable(id="rq-table", cursor_type="row")
        yield Static("", id="rq-detail")
        yield Static(
            "[F] Flag   [D] Dismiss   [U] Un-flag   [V] View on Telegram   [R] Refresh",
            id="rq-hint",
        )

    def on_mount(self) -> None:
        self._build_table()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "rq-filter":
            self._filter = str(event.value)
            self._build_table()

    def _build_table(self) -> None:
        table = self.query_one("#rq-table", DataTable)
        table.clear(columns=True)
        table.add_columns("", "Username", "Display Name", "Members", "Src", "Status", "First Seen")

        count = 0
        try:
            with get_session() as session:
                q = session.query(Entity)
                if self._filter == "all":
                    q = q.filter(Entity.status.in_(["pending", "flagged"]))
                else:
                    q = q.filter_by(status=self._filter)
                entities = q.order_by(Entity.first_seen_at.desc()).all()
                count = len(entities)

                for e in entities:
                    type_icon = TYPE_ICONS.get(e.entity_type, "?")
                    username = f"@{e.username}" if e.username else str(e.telegram_id)
                    display = (e.display_name or "")[:24]
                    members = str(e.member_count) if e.member_count else "—"
                    src = SOURCE_ICONS.get(e.source, e.source or "")
                    status = e.status
                    first_seen = e.first_seen_at.strftime("%Y-%m-%d") if e.first_seen_at else ""

                    table.add_row(
                        type_icon, username, display, members, src, status, first_seen,
                        key=str(e.id),
                    )
        except Exception as err:
            self.notify(f"Error loading queue: {err}", severity="error")

        self.query_one("#rq-count", Static).update(f"{count} entities")

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.row_key and event.row_key.value:
            self._selected_entity_id = int(event.row_key.value)
            self._show_detail(self._selected_entity_id)

    def _show_detail(self, entity_id: int) -> None:
        try:
            with get_session() as session:
                e = session.get(Entity, entity_id)
                if not e:
                    return
                bio = (e.bio or "No bio").replace("\n", " ")[:200]
                keyword = e.discovery_keyword or "—"
                similar_to = f"  |  Similar to entity #{e.related_to_entity_id}" if e.related_to_entity_id else ""
                detail = (
                    f"Keyword: {keyword}{similar_to}\n"
                    f"Bio: {bio}"
                )
            self.query_one("#rq-detail", Static).update(detail)
        except Exception:
            pass

    def action_flag(self) -> None:
        if self._selected_entity_id is None:
            self.notify("Select an entity first.", severity="warning")
            return

        with get_session() as session:
            e = session.get(Entity, self._selected_entity_id)
            if not e:
                return
            if e.status not in ("pending",):
                self.notify(f"Can only flag pending entities (current: {e.status}).", severity="warning")
                return
            username = e.username or str(e.telegram_id)

        self.app.push_screen(FlagDialog(username=username), self._on_flag_result)

    def _on_flag_result(self, notes: str | None) -> None:
        if notes is None:
            return  # user cancelled
        try:
            with get_session() as session:
                e = session.get(Entity, self._selected_entity_id)
                if e:
                    e.status = "flagged"
                    e.notes = notes
                    session.commit()
                    self.notify(f"Flagged — notes saved.")
            self._build_table()
        except Exception as err:
            self.notify(f"Error flagging: {err}", severity="error")

    def action_dismiss(self) -> None:
        if self._selected_entity_id is None:
            self.notify("Select an entity first.", severity="warning")
            return
        try:
            with get_session() as session:
                e = session.get(Entity, self._selected_entity_id)
                if e:
                    if e.status == "reported":
                        self.notify("Cannot dismiss a reported entity.", severity="warning")
                        return
                    e.status = "dismissed"
                    session.commit()
                    self.notify("Dismissed.")
            self._selected_entity_id = None
            self._build_table()
        except Exception as err:
            self.notify(f"Error dismissing: {err}", severity="error")

    def action_unflag(self) -> None:
        if self._selected_entity_id is None:
            self.notify("Select an entity first.", severity="warning")
            return
        try:
            with get_session() as session:
                e = session.get(Entity, self._selected_entity_id)
                if e:
                    if e.status != "flagged":
                        self.notify("Only flagged entities can be un-flagged.", severity="warning")
                        return
                    e.status = "pending"
                    e.notes = None
                    session.commit()
                    self.notify("Un-flagged — moved back to pending.")
            self._build_table()
        except Exception as err:
            self.notify(f"Error un-flagging: {err}", severity="error")

    def action_view(self) -> None:
        if self._selected_entity_id is None:
            self.notify("Select an entity first.", severity="warning")
            return
        try:
            with get_session() as session:
                e = session.get(Entity, self._selected_entity_id)
                if e and e.username:
                    webbrowser.open(f"https://t.me/{e.username}")
                elif e:
                    self.notify("No username — cannot open (no public link).", severity="warning")
        except Exception as err:
            self.notify(f"Error: {err}", severity="error")

    def action_refresh(self) -> None:
        self._build_table()
        self.notify("Refreshed.", timeout=2)
