"""
TeleSafe — entry point.

Run with:
    python main.py

On first run (no .env): shows SetupScreen to collect credentials.
On subsequent runs: connects to Telegram and goes straight to MainApp
if already authorized, or to LoginScreen if the session expired.
"""

import asyncio
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from textual.app import App, ComposeResult

from db.database import init_db
from telegram_client.client import AuthState, TeleSafeClient
from ui.app import LoginScreen, MainApp, SetupScreen

logging.basicConfig(
    filename="logs/telesafe.log",
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
)
logger = logging.getLogger(__name__)


class TeleSafe(App):
    """Root Textual application."""

    TITLE = "TeleSafe"
    SUB_TITLE = "Child Safety Investigation Tool"

    # Shared Telegram client — mounted at startup, used by all services
    tg: "TeleSafeClient | None" = None

    def on_mount(self) -> None:
        self.call_later(self._startup)

    async def _startup(self) -> None:
        # Initialise DB (creates tables if missing)
        db_path = os.getenv("DATABASE_PATH", "telesafe.db")
        init_db(db_path)
        logger.info("Database initialised at %s", db_path)

        # Decide which screen to show
        env_exists = Path(".env").exists()
        if not env_exists:
            await self.push_screen(SetupScreen())
            return

        # Credentials exist — try to connect
        await self._connect_and_route()

    async def _connect_and_route(self) -> None:
        load_dotenv(override=True)

        api_id_raw = os.getenv("TELEGRAM_API_ID", "")
        api_hash = os.getenv("TELEGRAM_API_HASH", "")
        phone = os.getenv("TELEGRAM_PHONE", "")
        session_path = os.getenv("SESSION_FILE", "telesafe.session")

        if not all([api_id_raw, api_hash, phone]):
            self.notify("Credentials missing — please complete setup.", severity="error")
            await self.push_screen(SetupScreen())
            return

        self.tg = TeleSafeClient(
            session_path=session_path,
            api_id=int(api_id_raw),
            api_hash=api_hash,
            phone=phone,
        )

        try:
            state = await self.tg.connect()
            logger.info("Telegram connection state: %s", state)
        except Exception as e:
            logger.error("Failed to connect to Telegram: %s", e)
            self.notify(f"Connection failed: {e}", severity="error")
            return

        if state == AuthState.AUTHORIZED:
            await self.push_screen(MainApp())
        else:
            # Need to send the SMS code first
            await self.tg.send_code()
            await self.push_screen(LoginScreen(phone=phone))

    async def handle_sign_in(self, value: str, is_2fa: bool) -> None:
        """Called by LoginScreen after the user enters their code / 2FA password."""
        if self.tg is None:
            return

        login_screen = self.screen  # the currently visible LoginScreen
        try:
            if is_2fa:
                state = await self.tg.sign_in_2fa(value)
            else:
                state = await self.tg.sign_in(value)
        except Exception as e:
            logger.error("Sign-in error: %s", e)
            if hasattr(login_screen, "set_status"):
                login_screen.set_status(f"Error: {e}")
            return

        if state == AuthState.AUTHORIZED:
            logger.info("Authentication successful")
            await self.push_screen(MainApp())
        elif state == AuthState.NEEDS_2FA:
            phone = os.getenv("TELEGRAM_PHONE", "")
            await self.push_screen(LoginScreen(phone=phone, needs_2fa=True))
        else:
            if hasattr(login_screen, "set_status"):
                login_screen.set_status("Unexpected auth state — please restart.")


if __name__ == "__main__":
    # Ensure log and export dirs exist
    Path("logs").mkdir(exist_ok=True)
    Path("exports").mkdir(exist_ok=True)

    app = TeleSafe()
    app.run()
