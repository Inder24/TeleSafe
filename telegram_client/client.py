"""
Telegram client wrapper.

Wraps Telethon and owns the session lifecycle. All API calls in TeleSafe
go through this module — nothing else touches Telethon directly.

Auth states:
    DISCONNECTED  →  connect()  →  CONNECTED
    CONNECTED     →  not authorized  →  send_code()  →  CODE_SENT
    CODE_SENT     →  sign_in(code)   →  AUTHORIZED (or needs 2FA)
    2FA needed    →  sign_in_2fa(password) → AUTHORIZED
    AUTHORIZED    →  ready for all API calls
"""

import asyncio
import hashlib
import io
import logging
from enum import Enum, auto
from typing import Optional

from telethon import TelegramClient, errors
from telethon.tl.functions.account import ReportPeerRequest
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.functions.contacts import SearchRequest, ResolveUsernameRequest
from telethon.tl.functions.messages import ReportRequest
from telethon.tl.functions.users import GetFullUserRequest
from telethon.tl.types import (
    InputReportReasonChildAbuse,
    Channel,
    Chat,
    User,
)

logger = logging.getLogger(__name__)


class AuthState(Enum):
    DISCONNECTED = auto()
    CONNECTED = auto()       # connected but not yet authorized
    CODE_SENT = auto()       # waiting for user to enter SMS code
    NEEDS_2FA = auto()       # code accepted but account has 2FA password
    AUTHORIZED = auto()      # fully logged in, ready


class TeleSafeClient:
    """
    Async wrapper around Telethon's TelegramClient.

    Instantiate once and share across the app. Call connect() at startup,
    then check auth_state to decide whether to show the login flow.
    """

    def __init__(self, session_path: str, api_id: int, api_hash: str, phone: str):
        self.phone = phone
        self.auth_state = AuthState.DISCONNECTED
        self._phone_code_hash: Optional[str] = None  # returned by Telegram after sending SMS

        self._client = TelegramClient(
            session=session_path,
            api_id=api_id,
            api_hash=api_hash,
        )

    # -------------------------------------------------------------------------
    # Connection & Auth
    # -------------------------------------------------------------------------

    async def connect(self) -> AuthState:
        """Connect to Telegram and determine current auth state."""
        await self._client.connect()
        if await self._client.is_user_authorized():
            self.auth_state = AuthState.AUTHORIZED
        else:
            self.auth_state = AuthState.CONNECTED
        return self.auth_state

    async def send_code(self) -> None:
        """
        Request Telegram to send an SMS code to self.phone.
        Call this when auth_state == CONNECTED.
        """
        result = await self._client.send_code_request(self.phone)
        self._phone_code_hash = result.phone_code_hash
        self.auth_state = AuthState.CODE_SENT

    async def sign_in(self, code: str) -> AuthState:
        """
        Submit the SMS code. Returns AUTHORIZED or NEEDS_2FA.
        Call this when auth_state == CODE_SENT.
        """
        try:
            await self._client.sign_in(
                phone=self.phone,
                code=code,
                phone_code_hash=self._phone_code_hash,
            )
            self.auth_state = AuthState.AUTHORIZED
        except errors.SessionPasswordNeededError:
            self.auth_state = AuthState.NEEDS_2FA
        return self.auth_state

    async def sign_in_2fa(self, password: str) -> AuthState:
        """
        Submit the 2FA cloud password.
        Call this when auth_state == NEEDS_2FA.
        """
        await self._client.sign_in(password=password)
        self.auth_state = AuthState.AUTHORIZED
        return self.auth_state

    async def disconnect(self) -> None:
        await self._client.disconnect()
        self.auth_state = AuthState.DISCONNECTED

    def _require_auth(self) -> None:
        if self.auth_state != AuthState.AUTHORIZED:
            raise RuntimeError("Not authorized — complete login flow first.")

    # -------------------------------------------------------------------------
    # Search & Discovery
    # -------------------------------------------------------------------------

    async def search_by_keyword(self, keyword: str, limit: int = 50) -> list[dict]:
        """
        contacts.search — finds channels/users whose name or username
        contains the keyword. Returns a list of normalized entity dicts.
        """
        self._require_auth()
        await self._jitter()

        try:
            result = await self._client(SearchRequest(q=keyword, limit=limit))
        except errors.FloodWaitError as e:
            logger.warning("Flood wait: sleeping %ds for keyword '%s'", e.seconds, keyword)
            await asyncio.sleep(e.seconds)
            result = await self._client(SearchRequest(q=keyword, limit=limit))

        entities = []
        for obj in result.users + result.chats:
            parsed = self._parse_entity(obj)
            if parsed:
                entities.append(parsed)
        return entities

    async def resolve_id(self, telegram_id: int = None, username: str = None) -> Optional[dict]:
        """
        Resolve a known Telegram ID or @username to a full entity dict.
        Returns None if the account no longer exists.
        """
        self._require_auth()
        await self._jitter()

        try:
            if username:
                result = await self._client(ResolveUsernameRequest(username.lstrip("@")))
                # result.peer points to user or channel; merge from result.users / result.chats
                obj = (result.users + result.chats)[0] if (result.users or result.chats) else None
            else:
                obj = await self._client.get_entity(telegram_id)

            return self._parse_entity(obj) if obj else None

        except (errors.UsernameInvalidError, errors.UsernameNotOccupiedError,
                errors.ChannelPrivateError, ValueError):
            return None
        except errors.FloodWaitError as e:
            logger.warning("Flood wait resolving entity: sleeping %ds", e.seconds)
            await asyncio.sleep(e.seconds)
            return await self.resolve_id(telegram_id=telegram_id, username=username)

    async def fetch_full_profile(self, entity_dict: dict) -> dict:
        """
        Fetch the full profile for an entity (bio, member count, etc.)
        and merge into the entity dict.
        """
        self._require_auth()
        await self._jitter()

        telegram_id = entity_dict["telegram_id"]
        entity_type = entity_dict["entity_type"]

        try:
            obj = await self._client.get_entity(telegram_id)

            if entity_type in ("channel", "group"):
                full = await self._client(GetFullChannelRequest(channel=obj))
                entity_dict["bio"] = full.full_chat.about or ""
                entity_dict["member_count"] = full.full_chat.participants_count
            else:
                full = await self._client(GetFullUserRequest(id=obj))
                entity_dict["bio"] = full.full_user.about or ""

        except (errors.ChannelPrivateError, errors.UserIdInvalidError, ValueError) as e:
            logger.debug("Could not fetch full profile for %d: %s", telegram_id, e)

        return entity_dict

    async def get_profile_photo_hash(self, entity_dict: dict) -> Optional[str]:
        """
        Download the profile photo into a memory buffer, compute SHA256, discard bytes.
        Returns the hex digest, or None if no photo / download failed.
        The photo is NEVER written to disk.
        """
        self._require_auth()

        try:
            obj = await self._client.get_entity(entity_dict["telegram_id"])
            buf = io.BytesIO()
            result = await self._client.download_profile_photo(obj, file=buf)
            if result is None:
                return None

            photo_bytes = buf.getvalue()
            digest = hashlib.sha256(photo_bytes).hexdigest()

            # Explicitly zero out the buffer — photo bytes must not linger in memory
            buf.truncate(0)
            del photo_bytes

            return digest

        except Exception as e:
            logger.debug("Profile photo hash failed for %s: %s", entity_dict.get("username"), e)
            return None

    # -------------------------------------------------------------------------
    # Reporting
    # -------------------------------------------------------------------------

    async def report_account(self, entity_dict: dict, message: str) -> dict:
        """
        account.reportPeer — reports the whole account/channel for child abuse.
        Returns a dict with 'success' (bool) and 'raw_response' (str).
        """
        self._require_auth()
        await self._jitter()

        try:
            peer = await self._client.get_input_entity(entity_dict["telegram_id"])
            result = await self._client(ReportPeerRequest(
                peer=peer,
                reason=InputReportReasonChildAbuse(),
                message=message,
            ))
            return {"success": bool(result), "raw_response": str(result)}

        except errors.FloodWaitError as e:
            await asyncio.sleep(e.seconds)
            return await self.report_account(entity_dict, message)
        except Exception as e:
            logger.error("report_account failed for %s: %s", entity_dict.get("username"), e)
            return {"success": False, "raw_response": str(e)}

    async def report_messages(self, entity_dict: dict, message_ids: list[int], message: str) -> dict:
        """
        messages.report — reports specific messages within a channel for child abuse.
        """
        self._require_auth()
        await self._jitter()

        try:
            peer = await self._client.get_input_entity(entity_dict["telegram_id"])
            result = await self._client(ReportRequest(
                peer=peer,
                id=message_ids,
                reason=InputReportReasonChildAbuse(),
                message=message,
            ))
            return {"success": bool(result), "raw_response": str(result)}

        except errors.FloodWaitError as e:
            await asyncio.sleep(e.seconds)
            return await self.report_messages(entity_dict, message_ids, message)
        except Exception as e:
            logger.error("report_messages failed for %s: %s", entity_dict.get("username"), e)
            return {"success": False, "raw_response": str(e)}

    # -------------------------------------------------------------------------
    # Takedown check
    # -------------------------------------------------------------------------

    async def check_exists(self, entity_dict: dict) -> tuple[bool, Optional[str]]:
        """
        Check whether a reported entity still exists on Telegram.
        Returns (is_accessible: bool, error_type: str | None).
        """
        self._require_auth()
        await self._jitter()

        username = entity_dict.get("username")
        telegram_id = entity_dict["telegram_id"]

        try:
            if username:
                await self._client(ResolveUsernameRequest(username.lstrip("@")))
            else:
                await self._client.get_entity(telegram_id)
            return True, None

        except errors.UsernameInvalidError:
            return False, "UsernameInvalidError"
        except errors.UsernameNotOccupiedError:
            return False, "UsernameNotOccupiedError"
        except errors.ChannelPrivateError:
            return False, "ChannelPrivateError"
        except errors.FloodWaitError as e:
            await asyncio.sleep(e.seconds)
            return await self.check_exists(entity_dict)
        except Exception as e:
            logger.debug("check_exists error for %d: %s", telegram_id, e)
            return False, type(e).__name__

    # -------------------------------------------------------------------------
    # Internal helpers
    # -------------------------------------------------------------------------

    @staticmethod
    def _parse_entity(obj) -> Optional[dict]:
        """Normalise a raw Telethon User/Channel/Chat into a plain dict."""
        if obj is None:
            return None

        if isinstance(obj, User):
            if obj.bot:
                return None  # skip bots
            return {
                "telegram_id": obj.id,
                "access_hash": str(obj.access_hash) if obj.access_hash else None,
                "username": obj.username,
                "display_name": " ".join(filter(None, [obj.first_name, obj.last_name])),
                "entity_type": "user",
                "bio": None,          # needs getFullUser
                "member_count": None,
            }

        if isinstance(obj, Channel):
            entity_type = "channel" if obj.broadcast else "group"
            return {
                "telegram_id": obj.id,
                "access_hash": str(obj.access_hash) if obj.access_hash else None,
                "username": obj.username,
                "display_name": obj.title,
                "entity_type": entity_type,
                "bio": None,          # needs getFullChannel
                "member_count": None,
            }

        if isinstance(obj, Chat):
            return {
                "telegram_id": obj.id,
                "access_hash": None,
                "username": None,
                "display_name": obj.title,
                "entity_type": "group",
                "bio": None,
                "member_count": obj.participants_count,
            }

        return None

    @staticmethod
    async def _jitter(min_s: float = 0.5, max_s: float = 2.5) -> None:
        """Human-like random delay between API calls to avoid flood detection."""
        import random
        await asyncio.sleep(random.uniform(min_s, max_s))
