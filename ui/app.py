"""
TeleSafe — Textual UI

Screens:
    SetupScreen   — shown on first run: enter api_id, api_hash, phone
    LoginScreen   — enter SMS code (and optionally 2FA password)
    MainApp       — the main workspace shown after auth

Navigation (MainApp):
    Dashboard | Review Queue | ID Queue | Reports | Takedowns | Keywords | Settings
"""

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import (
    Button,
    Footer,
    Header,
    Input,
    Label,
    ListItem,
    ListView,
    Placeholder,
    Static,
)

from ui.panels.dashboard import DashboardPanel
from ui.panels.keywords import KeywordsPanel
from ui.panels.id_queue import IdQueuePanel
from ui.panels.review_queue import ReviewQueuePanel

# ---------------------------------------------------------------------------
# Setup screen (first-time credentials entry)
# ---------------------------------------------------------------------------

class SetupScreen(Screen):
    """
    Shown when no .env / credentials exist yet.
    Collects api_id, api_hash, phone number and saves them to .env.
    """

    CSS = """
    SetupScreen {
        align: center middle;
    }
    #setup-box {
        width: 60;
        height: auto;
        border: solid $primary;
        padding: 2 4;
    }
    #setup-box Label {
        margin-bottom: 1;
    }
    #setup-box Input {
        margin-bottom: 1;
    }
    #setup-title {
        text-align: center;
        text-style: bold;
        margin-bottom: 2;
        color: $primary;
    }
    #setup-hint {
        margin-top: 1;
        color: $text-muted;
        text-align: center;
    }
    """

    def compose(self) -> ComposeResult:
        yield Container(
            Static("TeleSafe — First-Time Setup", id="setup-title"),
            Label("Telegram API ID  (from my.telegram.org)"),
            Input(placeholder="12345678", id="api-id"),
            Label("Telegram API Hash"),
            Input(placeholder="abcdef1234...", id="api-hash", password=True),
            Label("Dedicated phone number  (E.164 format)"),
            Input(placeholder="+12125550100", id="phone"),
            Button("Save & Connect", variant="primary", id="save-btn"),
            Static("Credentials are saved to .env and never leave this machine.", id="setup-hint"),
            id="setup-box",
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save-btn":
            api_id = self.query_one("#api-id", Input).value.strip()
            api_hash = self.query_one("#api-hash", Input).value.strip()
            phone = self.query_one("#phone", Input).value.strip()

            if not all([api_id, api_hash, phone]):
                self.notify("All three fields are required.", severity="error")
                return

            self._save_env(api_id, api_hash, phone)
            self.app.switch_screen(LoginScreen(phone=phone))

    @staticmethod
    def _save_env(api_id: str, api_hash: str, phone: str) -> None:
        lines = [
            f"TELEGRAM_API_ID={api_id}\n",
            f"TELEGRAM_API_HASH={api_hash}\n",
            f"TELEGRAM_PHONE={phone}\n",
            "SESSION_FILE=telesafe.session\n",
            "DATABASE_PATH=telesafe.db\n",
            "POLL_INTERVAL_HOURS=24\n",
        ]
        with open(".env", "w") as f:
            f.writelines(lines)


# ---------------------------------------------------------------------------
# Login screen (SMS code + optional 2FA)
# ---------------------------------------------------------------------------

class LoginScreen(Screen):
    """
    Handles the Telegram SMS code entry (and 2FA if the account has it).
    On success, switches to MainApp.
    """

    CSS = """
    LoginScreen {
        align: center middle;
    }
    #login-box {
        width: 60;
        height: auto;
        border: solid $primary;
        padding: 2 4;
    }
    #login-title {
        text-align: center;
        text-style: bold;
        margin-bottom: 2;
        color: $primary;
    }
    #login-box Input { margin-bottom: 1; }
    #status-msg { margin-top: 1; color: $warning; }
    """

    def __init__(self, phone: str, needs_2fa: bool = False):
        super().__init__()
        self.phone = phone
        self.needs_2fa = needs_2fa

    def compose(self) -> ComposeResult:
        title = "Enter 2FA Password" if self.needs_2fa else "Enter SMS Code"
        placeholder = "Cloud password" if self.needs_2fa else "12345"
        hint = (
            f"Enter the 2FA cloud password for {self.phone}."
            if self.needs_2fa
            else f"Telegram sent a code to {self.phone}. Enter it below."
        )
        yield Container(
            Static(f"TeleSafe — {title}", id="login-title"),
            Label(hint),
            Input(placeholder=placeholder, id="code-input",
                  password=self.needs_2fa),
            Button("Confirm", variant="primary", id="confirm-btn"),
            Static("", id="status-msg"),
            id="login-box",
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "confirm-btn":
            value = self.query_one("#code-input", Input).value.strip()
            if not value:
                self.notify("Please enter the code.", severity="error")
                return
            # Delegate actual sign-in to the app's async handler
            self.app.call_later(self.app.handle_sign_in, value, self.needs_2fa)

    def set_status(self, message: str) -> None:
        self.query_one("#status-msg", Static).update(message)


# ---------------------------------------------------------------------------
# Main app — sidebar navigation + content area
# ---------------------------------------------------------------------------

SECTIONS = [
    ("dashboard",    "  Dashboard"),
    ("review",       "  Review Queue"),
    ("id_queue",     "  ID Queue"),
    ("reports",      "  Reports"),
    ("takedowns",    "  Takedowns"),
    ("keywords",     "  Keywords"),
    ("settings",     "  Settings"),
]


class MainApp(Screen):
    """
    The primary workspace. Sidebar on the left; content panel on the right.
    All sections are placeholders in this skeleton — each will be built out
    as a separate widget/screen.
    """

    CSS = """
    MainApp {
        layout: horizontal;
    }
    #sidebar {
        width: 22;
        height: 100%;
        background: $panel;
        border-right: solid $primary-darken-2;
        padding: 1 0;
    }
    #sidebar-title {
        text-align: center;
        text-style: bold;
        color: $primary;
        margin-bottom: 1;
        padding: 0 1;
    }
    #nav-list {
        background: $panel;
    }
    #nav-list > ListItem {
        padding: 0 2;
    }
    #nav-list > ListItem:hover {
        background: $primary-darken-2;
    }
    #nav-list > ListItem.--highlight {
        background: $primary;
    }
    #content {
        width: 1fr;
        height: 100%;
        padding: 1 2;
    }
    """

    BINDINGS = [
        Binding("f5", "scan", "Scan Now"),
        Binding("q", "quit", "Quit"),
    ]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal():
            with Vertical(id="sidebar"):
                yield Static("TeleSafe", id="sidebar-title")
                yield ListView(
                    *[ListItem(Label(label), id=f"nav-{key}") for key, label in SECTIONS],
                    id="nav-list",
                )
            with Container(id="content"):
                yield DashboardPanel()
        yield Footer()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        item_id = event.item.id  # e.g. "nav-dashboard"
        section = item_id.replace("nav-", "") if item_id else "dashboard"
        self._show_section(section)

    def _show_section(self, section: str) -> None:
        content = self.query_one("#content", Container)
        content.remove_children()
        panels = {
            "dashboard": DashboardPanel,
            "review":    ReviewQueuePanel,
            "id_queue":  IdQueuePanel,
            "reports":   ReportsPanel,
            "takedowns": TakedownsPanel,
            "keywords":  KeywordsPanel,
            "settings":  SettingsPanel,
        }
        panel_class = panels.get(section, DashboardPanel)
        content.mount(panel_class())

    def action_scan(self) -> None:
        tg = getattr(self.app, "tg", None)
        if tg is None:
            self.notify("Not connected to Telegram.", severity="error")
            return
        self.notify("Scan started…", timeout=3)
        self._run_scan()

    @work(exclusive=True)
    async def _run_scan(self) -> None:
        from services.scanner import ScannerService
        tg = getattr(self.app, "tg", None)
        if tg is None:
            return
        scanner = ScannerService(tg)
        summary = await scanner.run_scan(
            progress=lambda msg: self.app.notify(msg, timeout=4)
        )
        msg = f"Scan complete — {summary['new']} new entities found."
        if summary["cancelled"]:
            msg = "Scan cancelled."
        self.app.notify(msg, timeout=6)
        # Refresh content panel if it's one of the affected views
        content = self.query_one("#content", Container)
        current = content.children
        if current and isinstance(current[0], (ReviewQueuePanel, DashboardPanel)):
            content.remove_children()
            content.mount(current[0].__class__())


# ---------------------------------------------------------------------------
# Remaining placeholder panels (built out in Phase 2)
# ---------------------------------------------------------------------------

class ReportsPanel(Placeholder):
    DEFAULT_CSS = "ReportsPanel { height: 100%; }"

    def __init__(self):
        super().__init__(label="Reports — coming in Phase 2")


class TakedownsPanel(Placeholder):
    DEFAULT_CSS = "TakedownsPanel { height: 100%; }"

    def __init__(self):
        super().__init__(label="Takedown Tracker — coming in Phase 2")


class SettingsPanel(Placeholder):
    DEFAULT_CSS = "SettingsPanel { height: 100%; }"

    def __init__(self):
        super().__init__(label="Settings — coming in Phase 2")
