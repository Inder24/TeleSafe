# TeleSafe — Product Requirements Document
**Version:** 1.0
**Date:** 2026-04-05
**Status:** Draft

---

## 1. Problem Statement

Telegram hosts millions of public channels and groups. A subset of these are used to distribute child sexual abuse material (CSAM) and violence-against-children content. Telegram does act on reports — removing ~1,400–1,900 groups/channels per day — but the reporting mechanism is manual and per-item. There is no tool that:

- Systematically discovers suspect accounts/channels via keyword search
- Scans profile metadata and accessible content
- Submits in-app reports programmatically via Telegram's own API
- Tracks the reported IDs over time to verify takedown compliance
- Feeds structured reports to NCMEC's CyberTipline and Telegram's abuse team

TeleSafe fills this gap: a desktop tool operated by vetted investigators/NGOs that automates discovery, evidence capture, reporting, and takedown verification.

---

## 2. Goals and Non-Goals

### Goals
- Discover public Telegram channels/users matching configured keyword sets
- Capture and store metadata (IDs, usernames, bio, member count, profile photo hash) — never illegal content itself
- File programmatic abuse reports via Telegram's MTProto API (`account.reportPeer`, `messages.report`)
- Track reported entities and poll them periodically to verify takedown
- Export structured reports for NCMEC CyberTipline submission
- Provide a clean, minimal local UI with SQLite as the data store

### Non-Goals
- No chat/DM monitoring of private accounts
- No scraping of message content at scale
- No downloading or storing of CSAM media (hashes only, never raw files)
- Not a real-time detection system or moderation infrastructure
- Not a public-facing web service

---

## 3. Users

| Role | Description |
|---|---|
| Investigator | Vetted NGO/law-enforcement analyst who runs scans, reviews findings, and submits reports |
| Reviewer | Supervisor who approves/rejects flagged entities before reports are filed |
| Admin | Configures API credentials, keyword lists, and report thresholds |

Single-operator use (one person wearing all three hats) is the primary use case for v1.

---

## 4. Technical Architecture

### 4.1 Stack

| Layer | Choice | Rationale |
|---|---|---|
| Language | Python 3.11+ | Best ecosystem for Telethon and data tooling |
| Telegram Client | **Telethon v1.42+** | Active maintenance, stable docs, raw TL access for report methods, full MTProto user sessions |
| Database | **SQLite via SQLAlchemy** | Zero-infrastructure, sufficient for investigation scale, easy to audit |
| UI | **Textual** (terminal UI) or **Tkinter/CustomTkinter** | Simple, local-only; no web server, no attack surface |
| Scheduling | APScheduler | Background polling for takedown verification |
| Config | `.env` file + dotenv | Keeps credentials out of DB |

> **Why not Bot API?**
> The Telegram Bot API cannot search channels, enumerate members, or file reports. All of these require MTProto via Telethon with a **user account session** (real phone number).

### 4.2 Telegram API Connection

```
my.telegram.org  →  api_id + api_hash
Dedicated phone number  →  user session (stored as .session file)
Telethon AsyncClient  →  all MTProto calls
```

**Rate limiting strategy:**
- Respect all `FLOOD_WAIT_X` errors — sleep for the requested duration
- Cap automated scans at ~200 API calls/day per account
- Use multiple dedicated accounts if higher throughput is needed (each needs its own phone + api_id)
- Add human-like jitter (0.5–3s) between requests

### 4.3 Reporting Pipeline

```
Discovery → Review → Report (Telegram API) → Log → Poll (takedown check)
                         ↓
              NCMEC CyberTipline XML export
              stopCA@telegram.org email draft
```

**Report methods used:**
- `account.reportPeer(peer, InputReportReasonChildAbuse(), message)` — reports a whole channel/user
- `messages.report(peer, [msg_ids], InputReportReasonChildAbuse(), message)` — reports specific messages
- `account.reportProfilePhoto(peer, photo_id, InputReportReasonChildAbuse(), message)` — reports profile photo

---

## 5. Database Schema (SQLite)

### `entities` — the core ledger of discovered/reported accounts

```sql
CREATE TABLE entities (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id   INTEGER NOT NULL UNIQUE,   -- Telegram numeric ID
    access_hash   TEXT,                      -- needed for future API calls
    username      TEXT,
    display_name  TEXT,
    entity_type   TEXT NOT NULL,             -- 'user' | 'channel' | 'group'
    bio           TEXT,
    member_count  INTEGER,
    profile_photo_hash TEXT,                 -- SHA256 of downloaded profile photo
    first_seen_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_scanned_at DATETIME,
    status        TEXT NOT NULL DEFAULT 'pending',
    -- 'pending' | 'flagged' | 'reported' | 'taken_down' | 'still_active' | 'dismissed'
    notes         TEXT,
    discovery_keyword TEXT                   -- which keyword triggered discovery
);
```

### `reports` — one row per filed report

```sql
CREATE TABLE reports (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id       INTEGER NOT NULL REFERENCES entities(id),
    report_type     TEXT NOT NULL,   -- 'account' | 'message' | 'photo'
    message_ids     TEXT,            -- JSON array of message IDs if type=message
    reason          TEXT NOT NULL DEFAULT 'child_abuse',
    report_text     TEXT,
    filed_at        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    telegram_response TEXT,          -- raw API response or error
    ncmec_submitted INTEGER DEFAULT 0,  -- boolean
    ncmec_report_id TEXT
);
```

### `takedown_checks` — history of polling a reported entity

```sql
CREATE TABLE takedown_checks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id   INTEGER NOT NULL REFERENCES entities(id),
    checked_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    is_accessible INTEGER NOT NULL,   -- 1 = still up, 0 = gone/restricted
    http_status TEXT,
    notes       TEXT
);
```

### `scan_runs` — log of each search session

```sql
CREATE TABLE scan_runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at  DATETIME,
    keywords     TEXT,   -- JSON array
    entities_found INTEGER DEFAULT 0,
    entities_flagged INTEGER DEFAULT 0
);
```

### `keywords` — managed keyword list

```sql
CREATE TABLE keywords (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    term    TEXT NOT NULL UNIQUE,
    active  INTEGER NOT NULL DEFAULT 1,
    added_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

---

## 6. Core Features (v1)

### 6.1 Keyword-Based Discovery

- Maintain a list of search terms (seeded by investigator, stored in `keywords` table)
- On scan start: call `contacts.search(q=keyword, limit=50)` for each active keyword via Telethon
- Also call `messages.searchGlobal(q=keyword)` where quota permits
- Deduplicate results by `telegram_id`; insert new entities into DB with `status='pending'`
- Log the triggering keyword in `discovery_keyword`

### 6.2 Profile Scanner

For each pending entity, fetch:
- Full user/channel metadata via `users.getFullUser` or `channels.getFullChannel`
- Bio (`about`), username, display name, member count (for channels)
- Profile photo: download to temp buffer → compute SHA256 hash → store hash → delete buffer
- Optionally: check profile photo hash against local known-bad hash list

After scan: update `last_scanned_at`, store metadata in `entities` table.

### 6.3 Review Queue (UI)

- List all entities with `status='pending'` or `status='flagged'`
- Per entity: show telegram_id, username, bio preview, member count, discovery keyword, first seen date
- Actions per row:
  - **Flag** — marks as `flagged`, adds to report queue
  - **Dismiss** — marks as `dismissed`, removes from active queue
  - **View on Telegram** — opens `https://t.me/{username}` in browser for manual review

### 6.4 Report Filing

For flagged entities, the investigator adds a report message and clicks **Report**:
1. Calls `account.reportPeer(peer, InputReportReasonChildAbuse(), message)` via Telethon
2. Calls `messages.report` for any specific message IDs captured (optional)
3. Logs the API response in `reports.telegram_response`
4. Updates `entities.status` to `'reported'`
5. Generates a pre-filled email draft to `stopCA@telegram.org` (opens in default mail client)

### 6.5 Takedown Verification (Polling)

- Scheduled job runs every 24 hours (configurable)
- For each entity with `status='reported'`:
  - Attempt `contacts.resolveUsername(username)` or `client.get_entity(telegram_id)`
  - If entity resolves → still active → insert row in `takedown_checks(is_accessible=1)`
  - If entity throws `UsernameInvalidError` or `ChannelPrivateError` → possible takedown → `is_accessible=0`
  - After 3 consecutive `is_accessible=0` checks → update `status='taken_down'`
  - If still accessible after 14 days → update `status='still_active'` → re-queue for escalation

### 6.6 NCMEC CyberTipline Export

- For each `reported` entity: generate a CyberTipline-format XML document
- Fields populated: ESP name ("TeleSafe"), incident type (child pornography / apparent child), URL (`https://t.me/{username}`), date/time, file hash if applicable
- Investigator reviews XML, then submits manually via NCMEC's portal or API (credentials required from NCMEC)
- Mark `reports.ncmec_submitted = 1` after confirmation

> **Note on NCMEC API access:** Full programmatic submission requires credentials requested directly from NCMEC at `cybertipline.org`. For v1, export to XML for manual submission. V2 can automate submission once credentials are obtained.

---

## 7. UI Specification

Minimal, single-window desktop app. No web interface. Sections:

```
┌─────────────────────────────────────────────────────────┐
│  TeleSafe                              [Settings] [Scan] │
├──────────────┬──────────────────────────────────────────┤
│  Navigation  │  Main Panel                               │
│              │                                           │
│  > Dashboard │  [Tab: Review Queue | Reports | Verified] │
│  > Keywords  │                                           │
│  > Scan Runs │  [Table with entity rows]                 │
│  > Reports   │                                           │
│  > Settings  │  [Action buttons: Flag / Dismiss / View]  │
└──────────────┴──────────────────────────────────────────┘
```

**Dashboard:** counts — Pending review, Flagged, Reported this month, Taken down

**Review Queue:** sortable table — columns: Entity Type, Username, Display Name, Member Count, Discovery Keyword, Bio (truncated), First Seen, Status

**Reports:** table of filed reports with date, entity, API response status, NCMEC submitted flag

**Verified Takedowns:** entities confirmed taken down with first/last check dates

**Keywords:** add/remove/enable-disable keywords; show how many entities each has surfaced

**Settings:** API credentials (api_id, api_hash, session file path), scan frequency, polling interval

---

## 8. Legal and Ethical Safeguards (Non-Negotiable)

1. **No CSAM storage** — Profile photos downloaded only to temp RAM buffer for hashing; never written to disk. Message media never downloaded.
2. **Hash-only evidence** — Store SHA256 of profile photos, not the images themselves.
3. **Access control** — Single-user local app; no network-exposed endpoints; DB file should be encrypted at rest (SQLCipher or OS-level full-disk encryption).
4. **Operator vetting** — Tool should only be distributed to vetted NGOs, law enforcement, or researchers. Not open-sourced without careful consideration.
5. **Audit log** — Every API call, flag decision, and report filed is logged with timestamp and operator notes.
6. **Legal counsel** — Before deploying in any jurisdiction, review obligations under 18 U.S.C. § 2258A (US), Online Safety Act 2023 (UK), or equivalent national law.
7. **Coordinate with Telegram** — Email `stopCA@telegram.org` to disclose the tool and its purpose before operating at scale. This reduces risk of account restrictions.
8. **Dedicated accounts only** — Never use personal Telegram accounts. Use purpose-specific phone numbers registered for this tool.

---

## 9. Reporting Channels Reference

| Channel | Purpose | How |
|---|---|---|
| Telegram in-app / MTProto `account.reportPeer` | Primary automated report | Telethon `InputReportReasonChildAbuse()` |
| `stopCA@telegram.org` | Out-of-band escalation to Telegram T&S | Email with channel link + description |
| `@SearchReport` bot | Report Telegram search terms surfacing CSAM | Manual |
| NCMEC CyberTipline | Mandatory/voluntary US reporting | XML export → `report.cybertip.org/ispws/` |
| IWF Report Portal | EU/UK reporting | `report.iwf.org.uk/org/` |

---

## 10. Phased Roadmap

### Phase 1 — Core MVP (v1.0)
- [ ] Telethon user session auth + credential management
- [ ] Keyword-based discovery via `contacts.search`
- [ ] Profile metadata scanner
- [ ] SQLite schema + SQLAlchemy models
- [ ] Basic Textual/CustomTkinter UI: review queue, flag/dismiss actions
- [ ] Programmatic report filing via `account.reportPeer`
- [ ] `stopCA@telegram.org` email draft generation
- [ ] Manual NCMEC XML export

### Phase 2 — Verification & Tracking (v1.5)
- [ ] Takedown polling scheduler (APScheduler)
- [ ] Takedown verification dashboard
- [ ] Re-escalation workflow for entities still active after 14 days
- [ ] Export reports as PDF for legal/law-enforcement handoff

### Phase 3 — Hash Matching (v2.0)
- [ ] PhotoDNA integration (requires Tech Coalition/NCMEC licensing)
- [ ] Temp-buffer profile photo hash matching against known-CSAM hash list
- [ ] Automated NCMEC CyberTipline API submission (requires NCMEC API credentials)
- [ ] Hive AI CSAM text classifier for bio/channel description screening

### Phase 4 — Scale (v2.5)
- [ ] Multi-account session pool for higher scan throughput
- [ ] `messages.searchGlobal` integration with Stars quota management
- [ ] Forward-network mapping (which channels forward content to which)
- [ ] Structured data export for law enforcement / INTERPOL

---

## 11. Key Dependencies and Contacts

| Dependency | How to Obtain |
|---|---|
| Telegram `api_id` + `api_hash` | Register at `my.telegram.org` |
| Dedicated phone number for sessions | Any SIM; VoIP numbers often blocked by Telegram |
| PhotoDNA license | Apply via Tech Coalition: `[email protected]` |
| NCMEC CyberTipline API credentials | Contact NCMEC at `cybertipline.org` |
| IWF hash list access | Contact IWF at `iwf.org.uk` |
| Thorn Safer API (commercial alternative) | Contact `safer.io` |

---

## 12. Risks

| Risk | Mitigation |
|---|---|
| Telegram account restrictions / bans | Use dedicated accounts; low scan rates; coordinate with Telegram T&S |
| MTProto ToS gray area for automated user sessions | Disclose to Telegram; keep rates human-scale |
| Legal liability for encountering CSAM | Never store content; consult legal counsel; follow mandatory reporting laws |
| False positives causing incorrect reports | Two-step review (flag → human review → report); dismissal workflow |
| Session file compromise | Encrypt at rest; restrict file permissions; use 2FA on all Telegram accounts |

---

*Document owner: TeleSafe project team*
*Next review: Before Phase 1 dev kickoff*
