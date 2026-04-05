from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import ForeignKey, Integer, String, Text, DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Keyword(Base):
    """Search terms used in Track 1 (keyword sweep) discovery."""
    __tablename__ = "keywords"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    term: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    active: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), nullable=False)


class IdQueue(Base):
    """
    Track 2 discovery: manually submitted Telegram IDs waiting to be scanned.
    The operator (or future contributors) drops IDs here; the scanner picks them
    up on the next scan run.
    """
    __tablename__ = "id_queue"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    telegram_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    username: Mapped[Optional[str]] = mapped_column(String, nullable=True)   # @handle alternative to numeric ID
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), nullable=False)
    submitted_by: Mapped[str] = mapped_column(String, default="operator", nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)         # context note from submitter
    processed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 0=pending, 1=done
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class ScanRun(Base):
    """Log of each scan session — both keyword + ID queue passes."""
    __tablename__ = "scan_runs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), nullable=False)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    keywords_used: Mapped[Optional[str]] = mapped_column(Text, nullable=True)   # JSON array of keyword terms
    queue_ids_processed: Mapped[int] = mapped_column(Integer, default=0)
    entities_found: Mapped[int] = mapped_column(Integer, default=0)
    entities_new: Mapped[int] = mapped_column(Integer, default=0)              # net-new, not already in DB
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class Entity(Base):
    """
    The main ledger. Every discovered Telegram user, channel, or group lives here.

    Status state machine:
        pending → flagged → reported → taken_down
                                    → still_active (re-escalate)
        pending → dismissed
        flagged → pending  (un-flag before reporting)
    """
    __tablename__ = "entities"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    access_hash: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # required for future API calls

    username: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    display_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    entity_type: Mapped[str] = mapped_column(String, nullable=False)           # 'user' | 'channel' | 'group'
    bio: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    member_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    profile_photo_hash: Mapped[Optional[str]] = mapped_column(String, nullable=True)  # SHA256, never the photo

    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), nullable=False)
    last_scanned_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    status: Mapped[str] = mapped_column(String, default="pending", nullable=False)
    # 'pending' | 'flagged' | 'reported' | 'taken_down' | 'still_active' | 'dismissed'

    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)          # investigator's notes

    # Discovery provenance
    source: Mapped[str] = mapped_column(String, default="keyword_search", nullable=False)
    # 'keyword_search' | 'id_queue' | 'similar_name'
    discovery_keyword: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    related_to_entity_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("entities.id"), nullable=True
    )  # set when source='similar_name'

    # Relationships
    reports: Mapped[list[Report]] = relationship("Report", back_populates="entity")
    takedown_checks: Mapped[list[TakedownCheck]] = relationship("TakedownCheck", back_populates="entity")
    similar_entities: Mapped[list[Entity]] = relationship(
        "Entity", foreign_keys=[related_to_entity_id]
    )


class Report(Base):
    """One row per report filed against an entity."""
    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    entity_id: Mapped[int] = mapped_column(Integer, ForeignKey("entities.id"), nullable=False)

    report_type: Mapped[str] = mapped_column(String, nullable=False)
    # 'account' | 'messages' | 'photo'

    message_ids: Mapped[Optional[str]] = mapped_column(Text, nullable=True)    # JSON array if type=messages
    reason: Mapped[str] = mapped_column(String, default="child_abuse", nullable=False)
    report_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)    # investigator's description
    filed_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), nullable=False)

    telegram_response: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # raw API response / error
    telegram_success: Mapped[Optional[int]] = mapped_column(Integer, nullable=True) # 1=ok, 0=error

    ncmec_submitted: Mapped[int] = mapped_column(Integer, default=0)           # 0=no, 1=yes
    ncmec_report_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    ncmec_xml_path: Mapped[Optional[str]] = mapped_column(String, nullable=True)   # path to generated XML file

    # Relationship
    entity: Mapped[Entity] = relationship("Entity", back_populates="reports")


class TakedownCheck(Base):
    """
    History of the poller checking whether a reported entity is still accessible.
    Three consecutive is_accessible=0 → entity marked taken_down.
    """
    __tablename__ = "takedown_checks"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    entity_id: Mapped[int] = mapped_column(Integer, ForeignKey("entities.id"), nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), nullable=False)
    is_accessible: Mapped[int] = mapped_column(Integer, nullable=False)        # 1=still up, 0=gone/restricted
    error_type: Mapped[Optional[str]] = mapped_column(String, nullable=True)   # e.g. 'UsernameInvalidError'
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Relationship
    entity: Mapped[Entity] = relationship("Entity", back_populates="takedown_checks")
