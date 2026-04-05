"""
Scanner Service — Track 1 (keyword sweep) + Track 2 (ID queue).

Usage:
    scanner = ScannerService(client)
    summary = await scanner.run_scan(progress=lambda msg: ...)
    # summary = {"found": int, "new": int, "cancelled": bool}
"""

import json
import logging
from datetime import datetime
from typing import Callable, Optional

from db.database import get_session
from db.models import Entity, IdQueue, Keyword, ScanRun

logger = logging.getLogger(__name__)


class ScannerService:
    def __init__(self, client):
        self.client = client
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    async def run_scan(self, progress: Optional[Callable[[str], None]] = None) -> dict:
        """
        Run a full scan: keyword sweep then ID queue.
        Returns {"found": int, "new": int, "cancelled": bool}.
        """
        self._cancelled = False

        def notify(msg: str) -> None:
            logger.info(msg)
            if progress:
                progress(msg)

        # Open a scan run log entry
        with get_session() as session:
            scan_run = ScanRun(started_at=datetime.utcnow())
            session.add(scan_run)
            session.commit()
            scan_run_id = scan_run.id

        keywords_used: list[str] = []
        total_found = 0
        total_new = 0

        try:
            # ----------------------------------------------------------------
            # Track 1 — Keyword sweep
            # ----------------------------------------------------------------
            with get_session() as session:
                keyword_terms = [
                    k.term for k in session.query(Keyword).filter_by(active=1).all()
                ]

            notify(f"Keyword sweep — {len(keyword_terms)} active keywords")

            for term in keyword_terms:
                if self._cancelled:
                    break
                notify(f"Searching: {term}")
                try:
                    results = await self.client.search_by_keyword(term, limit=50)
                    for entity_dict in results:
                        if self._cancelled:
                            break
                        saved, is_new = await self._process_entity(
                            entity_dict, source="keyword_search", keyword=term
                        )
                        if saved:
                            total_found += 1
                        if is_new:
                            total_new += 1
                except Exception as e:
                    logger.error("Keyword '%s' failed: %s", term, e)
                    notify(f"Error on '{term}': {e}")

                keywords_used.append(term)

            # ----------------------------------------------------------------
            # Track 2 — ID queue
            # ----------------------------------------------------------------
            with get_session() as session:
                queue_rows = [
                    {
                        "id": q.id,
                        "telegram_id": q.telegram_id,
                        "username": q.username,
                    }
                    for q in session.query(IdQueue).filter_by(processed=0).all()
                ]

            notify(f"ID queue — {len(queue_rows)} pending items")

            for item in queue_rows:
                if self._cancelled:
                    break
                label = item["username"] or str(item["telegram_id"] or "?")
                notify(f"Resolving: {label}")
                try:
                    entity_dict = await self.client.resolve_id(
                        telegram_id=item["telegram_id"],
                        username=item["username"],
                    )
                    if entity_dict:
                        saved, is_new = await self._process_entity(
                            entity_dict, source="id_queue", keyword=None
                        )
                        if saved:
                            total_found += 1
                        if is_new:
                            total_new += 1
                    else:
                        notify(f"Could not resolve: {label}")

                    # Mark as processed regardless of result
                    with get_session() as session:
                        q = session.get(IdQueue, item["id"])
                        if q:
                            q.processed = 1
                            q.processed_at = datetime.utcnow()
                            session.commit()

                except Exception as e:
                    logger.error("ID queue item %s failed: %s", label, e)
                    notify(f"Error resolving {label}: {e}")

        finally:
            # Close the scan run log
            with get_session() as session:
                sr = session.get(ScanRun, scan_run_id)
                if sr:
                    sr.finished_at = datetime.utcnow()
                    sr.keywords_used = json.dumps(keywords_used)
                    sr.entities_found = total_found
                    sr.entities_new = total_new
                    session.commit()

        summary = {
            "found": total_found,
            "new": total_new,
            "cancelled": self._cancelled,
        }
        notify(f"Scan done — {total_new} new entities added")
        return summary

    async def _process_entity(
        self,
        entity_dict: dict,
        source: str,
        keyword: Optional[str],
    ) -> tuple[bool, bool]:
        """
        Fetch full profile + photo hash, save to DB.
        Returns (saved: bool, is_new: bool).
        Skips if entity already exists (updates last_scanned_at instead).
        """
        telegram_id = entity_dict.get("telegram_id")
        if not telegram_id:
            return False, False

        # Already known?
        with get_session() as session:
            existing = session.query(Entity).filter_by(telegram_id=telegram_id).first()
            if existing:
                existing.last_scanned_at = datetime.utcnow()
                session.commit()
                return True, False

        # Fetch full profile (bio, member count)
        try:
            entity_dict = await self.client.fetch_full_profile(entity_dict)
        except Exception as e:
            logger.debug("fetch_full_profile failed for %d: %s", telegram_id, e)

        # Hash profile photo — photo bytes are NEVER written to disk
        photo_hash = None
        try:
            photo_hash = await self.client.get_profile_photo_hash(entity_dict)
        except Exception as e:
            logger.debug("photo hash failed for %d: %s", telegram_id, e)

        # Save
        with get_session() as session:
            entity = Entity(
                telegram_id=telegram_id,
                access_hash=entity_dict.get("access_hash"),
                username=entity_dict.get("username"),
                display_name=entity_dict.get("display_name"),
                entity_type=entity_dict.get("entity_type", "user"),
                bio=entity_dict.get("bio"),
                member_count=entity_dict.get("member_count"),
                profile_photo_hash=photo_hash,
                source=source,
                discovery_keyword=keyword,
                last_scanned_at=datetime.utcnow(),
            )
            session.add(entity)
            session.commit()

        return True, True
