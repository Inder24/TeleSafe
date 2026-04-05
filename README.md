# TeleSafe

A local desktop tool for vetted investigators and NGOs to systematically discover, document, report, and track child sexual abuse material (CSAM) and child violence content on Telegram.

> **Access**: This tool is intended for use by vetted investigators, NGOs, and law enforcement only. It is not a general-purpose scraping tool.

---

## The Problem

Telegram hosts millions of public channels. A subset distribute CSAM and child violence content. Telegram does act on reports — removing ~1,400–1,900 channels per day — but the reporting process is:

- Manual and per-item
- With no way to track whether a reported account is actually taken down
- With no structured feed into external reporting bodies (NCMEC, IWF)

TeleSafe closes this gap.

---

## What It Does

```
Discover → Review → Report → Track Takedown
                ↓
        Similar-name scan fires automatically after every report
        (bad actors reuse near-identical usernames when banned)
```

### Two discovery tracks

| Track | How |
|---|---|
| Keyword sweep | Searches Telegram public channels/users by keyword |
| ID Queue | Investigator (or contributors) submits a specific Telegram ID or @username for investigation |

### Review queue

Every discovered entity lands in a review queue. The investigator manually reviews each one and either **flags** it (with notes) or **dismisses** it. Nothing is reported without a deliberate human action.

### Reporting

For flagged entities, one click:
- Files `account.reportPeer` via Telegram's MTProto API with `InputReportReasonChildAbuse`
- Generates a pre-filled email draft to `stopCA@telegram.org`
- Generates an NCMEC CyberTipline XML file for submission

### Takedown tracking

A background poller checks reported entities every 24 hours. After 3 consecutive "not found" responses, the entity is marked **taken down**. If still accessible after 14 days, it is flagged for re-escalation.

### Similar-name expansion

After every report, TeleSafe automatically searches for accounts with the same username and display name. Bad actors rarely change names significantly when they recreate accounts — this catches them before they rebuild an audience.

---

## Technical Stack

| Layer | Choice |
|---|---|
| Language | Python 3.11+ |
| Telegram | Telethon (MTProto user session — required for search and reporting) |
| Database | SQLite via SQLAlchemy 2.0 |
| UI | Textual (terminal UI) |
| Scheduling | APScheduler |

> **Why not Bot API?** Telegram's Bot API cannot search channels, enumerate members, or file abuse reports. All of these require MTProto via a user session.

---

## Safety Guarantees

- **No CSAM stored** — profile photos are downloaded into a memory buffer, SHA256-hashed, then immediately discarded. Raw media is never written to disk.
- **No autonomous reporting** — every report requires the investigator to write a description and press a button.
- **Local only** — no web server, no network-exposed ports, no cloud storage. Everything stays on the investigator's machine.
- **Dedicated accounts only** — designed to run on a purpose-specific Telegram phone number, never a personal account.

---

## Installation

```bash
git clone https://github.com/Inder24/TeleSafe.git
cd TeleSafe

python3.11 -m venv .venv
source .venv/bin/activate

pip install -r requirements.txt
```

### First-time setup

1. Go to [my.telegram.org](https://my.telegram.org) → **API Development Tools** → create an app
2. Copy your `App api_id` and `App api_hash`
3. Prepare a dedicated phone number for TeleSafe (not your personal number)

```bash
cp .env.example .env
# Fill in TELEGRAM_API_ID, TELEGRAM_API_HASH, TELEGRAM_PHONE
```

### Run

```bash
python main.py
```

On first launch, the setup screen will prompt for your credentials, send an SMS code to the phone, and save a local session file. Subsequent launches go straight to the main interface.

---

## Interface

```
┌─────────────────────────────────────────────────────────────┐
│  TeleSafe                                      [F5: Scan]   │
├──────────────┬──────────────────────────────────────────────┤
│ > Dashboard  │                                              │
│   Review     │  [ Main content panel ]                      │
│   ID Queue   │                                              │
│   Reports    │                                              │
│   Takedowns  │                                              │
│   Keywords   │                                              │
│   Settings   │                                              │
└──────────────┴──────────────────────────────────────────────┘
```

| Key | Action |
|---|---|
| `F5` | Run a scan (keyword sweep + ID queue) |
| `F` | Flag selected entity (Review Queue) |
| `D` | Dismiss selected entity |
| `V` | Open entity on Telegram in browser |
| `U` | Un-flag (move back to pending) |
| `T` | Toggle keyword active/inactive (Keywords screen) |
| `R` | Refresh current view |

---

## Project Structure

```
TeleSafe/
├── main.py                   # Entry point
├── db/
│   ├── models.py             # SQLAlchemy models (6 tables)
│   └── database.py           # Engine + session factory
├── telegram_client/
│   └── client.py             # Telethon wrapper + auth state machine
├── services/
│   └── scanner.py            # Scanner service (both discovery tracks)
├── ui/
│   ├── app.py                # Main app + Setup/Login screens
│   └── panels/
│       ├── dashboard.py      # Live stats
│       ├── keywords.py       # Keyword management
│       ├── id_queue.py       # ID queue submission
│       └── review_queue.py   # Review, flag, dismiss
├── exports/                  # Generated NCMEC XML files (gitignored)
└── logs/                     # Audit log (gitignored)
```

---

## Database Schema

| Table | Purpose |
|---|---|
| `entities` | Every discovered account/channel — the main ledger |
| `keywords` | Search terms for keyword sweep |
| `id_queue` | Manually submitted Telegram IDs pending investigation |
| `reports` | Every report filed, with Telegram API response |
| `takedown_checks` | History of poller checks per reported entity |
| `scan_runs` | Log of every scan session |

Entity status flow:
```
pending → flagged → reported → taken_down
                             → still_active (re-escalate)
pending → dismissed
```

---

## Reporting Channels

| Channel | Purpose |
|---|---|
| Telegram MTProto `account.reportPeer` | Primary in-app report (automated) |
| `stopCA@telegram.org` | Direct escalation to Telegram Trust & Safety |
| NCMEC CyberTipline | US mandatory/voluntary reporting (XML export in v1, API in v2) |
| IWF Report Portal | UK/EU reporting |

---

## Roadmap

- **v1.0 (current)** — Discovery, review queue, keyword + ID queue management, report filing, NCMEC XML export
- **v1.5** — Takedown polling, re-escalation workflow, PDF report export
- **v2.0** — PhotoDNA hash matching, automated NCMEC CyberTipline API submission, Hive AI text classifier
- **v2.5** — Multi-account session pool, forward-network mapping, INTERPOL-format export

---

## Legal

Operators are responsible for compliance with applicable law in their jurisdiction, including but not limited to:

- **US**: 18 U.S.C. § 2258A (mandatory CSAM reporting for ESPs)
- **UK**: Online Safety Act 2023
- **EU**: CSA Regulation (interim)

Before deploying at scale, coordinate with Telegram's Trust & Safety team at `stopCA@telegram.org` to disclose your tool and its purpose.

---

## Contributing

This tool is in active development. Contributions from vetted researchers and child safety professionals are welcome. Open an issue to start a conversation before submitting a PR.
