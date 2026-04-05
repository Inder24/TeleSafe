# TeleSafe — Technical Design Document
**Version:** 1.1
**Date:** 2026-04-05
**Audience:** Developer(s) building v1

---

## Purpose of This Document

This document explains *what we are building and how it fits together* — the flows, component responsibilities, and data movements. It does not contain code. Read this before writing a single line.

---

## Resolved Decisions

| Question | Decision |
|---|---|
| UI framework | **Textual** — terminal UI, keyboard-driven, zero complexity, no OS GUI dependencies |
| Single vs multi-operator | **Single operator** in v1 — no login system, no user accounts, open the app and you're in |
| NCMEC credentials | **Not yet.** v1 exports NCMEC-formatted XML for manual submission. V2 automates when credentials are obtained (see Section 9 for how to get them) |
| Scan trigger | **Manual only** in v1 — investigator clicks a button, scan runs |
| Discovery model | **Two tracks:** keyword search + manual ID queue (see below) |
| Keyword list | Managed by the operator; editable in the app |

---

## The Mental Model in One Paragraph

TeleSafe is a **local investigation workbench**. It has one connection to the outside world — Telegram's API. Everything else is local: a SQLite database that acts as the case ledger, a terminal UI that lets the investigator drive decisions, and a background scheduler that watches whether Telegram follows through on takedowns. The investigator brings the judgment; the tool handles the API plumbing, the record-keeping, and the report paperwork.

---

## System Map

```
┌─────────────────────────────────────────────────────────────────┐
│                        INVESTIGATOR'S MACHINE                   │
│                                                                 │
│  ┌──────────────┐     ┌─────────────────────────────────────┐  │
│  │   .env file  │────▶│           App Process               │  │
│  │  (api_id,    │     │                                     │  │
│  │   api_hash,  │     │  ┌────────────┐  ┌──────────────┐  │  │
│  │   session)   │     │  │  UI Layer  │  │  Scheduler   │  │  │
│  └──────────────┘     │  │ (Textual)  │  │(APScheduler) │  │  │
│                       │  └─────┬──────┘  └──────┬───────┘  │  │
│  ┌──────────────┐     │        │                │          │  │
│  │  telesafe.db │◀───▶│  ┌─────▼────────────────▼──────┐   │  │
│  │  (SQLite)    │     │  │         Core Services        │   │  │
│  └──────────────┘     │  │                              │   │  │
│                       │  │  Scanner │ Reporter │ Poller  │   │  │
│  ┌──────────────┐     │  └──────────────────┬───────────┘   │  │
│  │  .session    │◀───▶│                     │               │  │
│  │  (Telethon)  │     │  ┌──────────────────▼───────────┐   │  │
│  └──────────────┘     │  │      Telegram Client         │   │  │
│                       │  │  (Telethon MTProto session)   │   │  │
│                       │  └──────────────────────────────┘   │  │
│                       └─────────────────────────────────────┘  │
└──────────────────────────────────┬──────────────────────────────┘
                                   │  MTProto (encrypted)
                                   ▼
                         ┌──────────────────┐
                         │  Telegram Servers│
                         └──────────────────┘
```

---

## Two-Track Discovery Model

This is the core of how TeleSafe finds things to investigate. There are two input tracks, both feeding the same `entities` table.

```
TRACK 1: Keyword Search                TRACK 2: ID Queue
─────────────────────                  ──────────────────
Operator manages keyword list          Anyone can submit a Telegram ID
          │                                      │
          ▼                                      ▼
  contacts.search(keyword)             id_queue table in DB
  → finds channels/users by            (telegram_id, submitted_by, note)
    name/title match                              │
          │                                      │
          └──────────────┬───────────────────────┘
                         ▼
                  Scanner processes each
                  → fetches full profile
                  → saves to entities table (status: pending)
                  → deduplicates by telegram_id
```

**Why two tracks?**
- Keywords find new targets you didn't know existed
- The ID queue handles targets that are already known — someone spotted a specific account and wants it investigated

**The ID queue is the manual intake form.** In v1, only the operator adds IDs. Later, contributors can submit via a shared mechanism (out of scope for v1 — the table structure supports it from day one).

---

## Components

### 1. Telegram Client (the only I/O boundary)

The single adapter between TeleSafe and Telegram. Everything that touches Telegram goes through here and nowhere else.

**What it holds:**
- The authenticated user session (created once, reused forever)
- Rate-limit awareness — sleeps when Telegram says to slow down

**What it does:**
- Sends search queries
- Resolves Telegram IDs and usernames to full entities
- Fetches profile metadata
- Downloads profile photos to a memory buffer (never to disk)
- Files abuse reports
- Checks whether a reported account still exists

**What it does NOT do:**
- Download message media
- Access private chats or DMs
- Take any action the investigator has not explicitly triggered

---

### 2. Core Services

Four services, each with one job:

#### Scanner Service
Responsible for *finding and profiling* things. Runs when the investigator clicks Scan.

Two modes, run sequentially in one scan session:

**Mode A — Keyword sweep:**
- Takes all active keywords from the `keywords` table
- For each keyword: calls `contacts.search(keyword)` → up to 50 results
- Deduplicates against existing DB entries

**Mode B — ID queue processing:**
- Takes all unprocessed rows from the `id_queue` table
- For each: resolves the Telegram ID to a full entity (username, bio, member count, etc.)
- Marks the queue row as processed

Both modes then do the same thing for each new entity found:
- Fetch full profile (bio, username, display name, member count)
- Download profile photo → into memory only → compute SHA256 hash → discard photo
- Save entity to `entities` table with `status = 'pending'`
- Log which keyword or queue entry sourced it

#### Similar-Name Scanner (runs automatically after a report is filed)
Responsible for *finding related accounts* after a confirmed bad actor is reported.

Bad actors rarely put effort into new account names when they get banned — they often just add a number or a letter. This service exploits that.

**Trigger:** Fires automatically after Reporter Service files a report.

**What it does:**
- Takes the display name and username of the just-reported entity
- Runs `contacts.search(display_name)` and `contacts.search(username)` on Telegram
- Any results not already in the DB get added to `entities` with:
  - `status = 'pending'`
  - `source = 'similar_name'`
  - `related_to_entity_id = [the reported entity's DB id]`
- These appear in the Review Queue flagged as "Similar to reported @username" so the investigator knows the context immediately

This turns every single report into a breadcrumb trail to related accounts automatically.

#### Reporter Service
Responsible for *reporting* things. Runs only on explicit investigator action — never autonomous.

- Takes a flagged entity + a report message written by the investigator
- Calls `account.reportPeer` with `ChildAbuse` reason
- Optionally calls `messages.report` if the investigator provided specific message IDs
- Writes the Telegram API response to the DB
- Triggers Similar-Name Scanner automatically (see above)
- Generates a pre-filled email draft to `stopCA@telegram.org` → opens in OS mail client
- Generates NCMEC CyberTipline XML file → saved to `/exports/`
- Updates entity status to `reported`

#### Poller Service
Responsible for *tracking* whether Telegram actually takes things down. Runs on a 24-hour background schedule.

- Queries DB for all entities with `status = 'reported'`
- For each: asks Telegram whether the account/channel still exists
- Records the result with a timestamp in `takedown_checks`
- After 3 consecutive "not found" checks → marks entity `taken_down`
- After 14 days with no takedown → marks entity `still_active` → flags for re-escalation

---

### 3. Database (SQLite)

Six tables. The `entities` table is the heart — everything else orbits it.

```
keywords        → what to search for (Track 1)
id_queue        → telegram IDs submitted for investigation (Track 2)
scan_runs       → log of each scan session
entities        → every discovered account/channel (the main ledger)
reports         → every report filed against an entity
takedown_checks → every time the poller checked if an entity is still up
```

**The `id_queue` table** is new and central to the workflow:

```
id_queue
─────────────────────────────────────────────────────
id              auto-increment
telegram_id     the ID to investigate
submitted_at    when it was added
submitted_by    'operator' (v1), later: contributor name
note            optional context ("seen in channel X")
processed       0/1 — has scanner picked this up yet?
processed_at    when scanner ran it
```

**The `entities` table** carries a `source` column to track how it was found:

```
source: 'keyword_search' | 'id_queue' | 'similar_name'
related_to_entity_id: nullable FK back to entities (for similar-name finds)
```

**Entity state machine:**

```
              ┌─────────────────────────────────────────┐
              │         pending (just discovered)        │
              └──────────────┬──────────────────────────┘
                             │
               ┌─────────────┴──────────────┐
               ▼                            ▼
          [investigator flags]      [investigator dismisses]
               │                            │
               ▼                            ▼
           flagged                      dismissed
               │                   (stays in DB for audit)
               │
          [investigator writes note + clicks Report]
               │
               ▼
           reported
               │
        ┌──────┴──────┐
        ▼             ▼
   taken_down    still_active
  (3× not found) (14d no action)
                      │
               [re-escalate workflow]
```

State is **append-only** except for `flagged → pending` (un-flag before reporting). You cannot un-report.

---

### 4. UI Layout (Textual — terminal)

```
┌────────────────────────────────────────────────────────────────┐
│  TeleSafe                                        [F5: Scan Now] │
├────────────────┬───────────────────────────────────────────────┤
│ > Dashboard    │                                               │
│   Review Queue │  [ Content panel changes per section ]        │
│   ID Queue     │                                               │
│   Reports      │                                               │
│   Takedowns    │                                               │
│   Keywords     │                                               │
│   Settings     │                                               │
└────────────────┴───────────────────────────────────────────────┘
│  Status bar: Last scan: 2h ago | Pending: 12 | Reported: 4     │
└────────────────────────────────────────────────────────────────┘
```

| Section | What the investigator sees / does |
|---|---|
| **Dashboard** | Counts: Pending, Flagged, Reported this month, Taken down, Similar-name finds |
| **Review Queue** | Table of `pending` and `flagged` entities. Actions: Flag / Dismiss / View in Telegram. Entities sourced from similar-name scans show a "[Similar to @x]" badge |
| **ID Queue** | Add new Telegram IDs to investigate. See queue status (pending / processed). This is where contributors submit IDs |
| **Reports** | All filed reports with Telegram response, NCMEC export status, email draft button |
| **Takedowns** | Reported entities with their check history — confirmed down vs still active |
| **Keywords** | Add / disable / delete keywords. See how many entities each keyword has surfaced |
| **Settings** | api_id, api_hash, phone number, session file path, poll interval |

---

## The Six Flows

### Flow 0: First-Time Setup

```
Open TeleSafe → Settings screen
  → Enter: api_id, api_hash, phone number
  → App sends login request to Telegram
  → Telegram sends SMS code to phone
  → Enter code in app
  → Telethon saves .session file to disk
  → Authenticated — no re-login needed until session expires
  → Add initial keywords
  → App is ready
```

The `.session` file is the most sensitive file in the system. It must:
- Never be committed to version control
- Be readable only by the OS user running TeleSafe (chmod 600)
- Live on an encrypted volume

---

### Flow 1: Add an ID to the Queue (Track 2)

```
Investigator opens ID Queue tab
  → Pastes a Telegram ID (or @username) into the input field
  → Optionally adds a note ("found this in channel X, looks suspicious")
  → Clicks Add
  → Row inserted into id_queue with processed=0
  → ID Queue badge increments
  → Nothing happens yet — scanner picks it up on next scan
```

This is also the entry point for contributors in future versions. The table is designed to record `submitted_by` from day one even though v1 only ever writes 'operator'.

---

### Flow 2: Run a Scan (both tracks)

```
Investigator clicks [F5: Scan Now]
  │
  ├─ Scanner opens a progress view in the UI
  │
  ├─ TRACK 1 — Keyword sweep:
  │     For each active keyword:
  │       Call contacts.search(keyword) → up to 50 results
  │       For each result:
  │         Telegram ID already in entities DB? → skip
  │         New? → fetch full profile + hash photo → save as pending
  │       Short random delay before next keyword (rate limit protection)
  │
  ├─ TRACK 2 — ID Queue:
  │     For each unprocessed row in id_queue:
  │       Resolve telegram_id to full profile via Telegram API
  │       Already in entities DB? → mark queue row processed, skip dedup
  │       New? → fetch full profile + hash photo → save as pending
  │       Mark queue row as processed
  │
  ├─ Log scan run to scan_runs table (start, end, counts)
  │
  └─ UI: Review Queue badge updates with new pending count
         Progress view shows summary: "Found 8 new entities (6 keyword, 2 queue)"
```

**Rate limiting:** Between every API call, there is a small random delay (0.5–3 seconds). If Telegram returns a `FLOOD_WAIT` error, the scanner pauses for the requested time and resumes. The progress view shows the pause so the investigator knows why it slowed down.

---

### Flow 3: Review Queue

```
Investigator opens Review Queue
  → Sees table sorted by first_seen_at (newest first)
  → Columns: Type, Username, Display Name, Member Count,
             Source (keyword / queue / similar-name), Bio preview, Status
  → Similar-name entities show "[Similar to @reported_username]" badge

Per row, investigator can:

  [V] View on Telegram
        → opens t.me/username in browser
        → investigator manually checks the account in Telegram app

  [F] Flag
        → writes a short note: what they observed, why it's suspicious
        → status → 'flagged'
        → entity stays in queue, moves to top

  [D] Dismiss
        → status → 'dismissed'
        → entity leaves queue (stays in DB for audit)

  [U] Un-flag (only for flagged entities)
        → status → 'pending'
        → investigator changes their mind before reporting
```

Nothing reaches Telegram in this flow. All local.

---

### Flow 4: File a Report

```
Investigator selects a flagged entity in the Review Queue
  → Clicks [R] Report
  → Report dialog opens:

      Entity: @username (channel, 1,240 members)
      Source: keyword "example" | Similar to: @related_username

      Report type: [x] Account   [ ] Messages   [ ] Profile photo
      Message IDs: (paste specific message IDs if reporting messages)

      Report description:
      ┌───────────────────────────────────────────────────┐
      │ [text field — investigator describes what they    │
      │  saw and why this account violates policy]        │
      └───────────────────────────────────────────────────┘

      [Cancel]                               [Submit Report]

  → Investigator writes description and clicks Submit Report

  ├─ Calls account.reportPeer(entity, ChildAbuse, description)
  │     → Telegram returns: success or error
  │     → Response saved to reports table
  │
  ├─ If message IDs were provided:
  │     Calls messages.report(entity, [ids], ChildAbuse, description)
  │
  ├─ Entity status → 'reported'
  │
  ├─ Similar-Name Scanner fires automatically:
  │     contacts.search(username) + contacts.search(display_name)
  │     New results → entities table (pending, source=similar_name)
  │     → UI: "3 similar accounts added to Review Queue"
  │
  ├─ Email draft generated and opened in OS mail client:
  │     To: stopCA@telegram.org
  │     Subject: CSAM Report — @username (ID: 12345678)
  │     Body: entity details + report description + t.me link
  │     → Investigator reviews and sends manually
  │
  └─ NCMEC XML file generated:
        Saved to exports/cybertip_001_2026-04-05.xml
        → Investigator submits manually at report.cybertip.org
        → After submission: mark ncmec_submitted=1 in Reports tab
```

The investigator controls two gates: writing the description and clicking Submit. No automation fires a report without deliberate human action.

---

### Flow 5: Takedown Verification (24h background)

```
[Background — runs every 24 hours]
  │
  ├─ Fetch all entities where status = 'reported'
  │
  ├─ For each:
  │     Ask Telegram: does @username / this telegram_id still exist?
  │     │
  │     ├─ EXISTS:
  │     │     Record: is_accessible=1, checked_at=now
  │     │     If days_since_report >= 14:
  │     │       status → 'still_active'
  │     │       UI flags for re-escalation
  │     │
  │     └─ NOT FOUND (UsernameInvalidError / ChannelPrivateError):
  │           Record: is_accessible=0, checked_at=now
  │           Count consecutive is_accessible=0 checks
  │           If count >= 3:
  │             status → 'taken_down'
  │             takedown confirmed ✓
  │
  └─ Takedown Tracker in UI updates automatically
```

---

### Flow 6: Similar-Name Expansion (automatic, post-report)

This is the strategy for finding replacement accounts created by the same bad actor.

```
Entity @badactor123 just reported
  │
  ├─ Extract: username = "badactor123", display_name = "Bad Actor"
  │
  ├─ contacts.search("badactor123") → returns e.g.:
  │     @badactor124, @badactor_123, @badactor1234
  │
  ├─ contacts.search("Bad Actor") → returns e.g.:
  │     "Bad Actor Official", "Bad Actor 2"
  │
  ├─ For each result not already in DB:
  │     Save to entities with:
  │       status = 'pending'
  │       source = 'similar_name'
  │       related_to_entity_id = [id of @badactor123]
  │       discovery_keyword = 'similar_name:@badactor123'
  │
  └─ These appear in Review Queue with badge: "[Similar to @badactor123]"
     Investigator reviews them just like any other pending entity
```

Why this works: when Telegram bans a CSAM channel, the operator typically creates a new one within hours using a nearly identical name. The similar-name scan catches these before they build a new audience.

---

## Complete Data Flow

```
                    ┌─────────────┐     ┌─────────────┐
                    │  keywords   │     │  id_queue   │
                    └──────┬──────┘     └──────┬──────┘
                           │                   │
                           └────────┬──────────┘
                                    ▼
                             Scanner Service
                                    │
                    ┌───────────────┼───────────────┐
                    ▼               ▼               ▼
              contacts.search  resolve ID     fetch profile
              (Telegram API)  (Telegram API) (Telegram API)
                    │               │               │
                    └───────────────┴───────────────┘
                                    │
                              dedup by telegram_id
                                    │
                        ┌───────────▼───────────┐
                        │   entities (pending)   │
                        └───────────┬───────────┘
                                    │
                         [Investigator reviews]
                                    │
                        ┌───────────┴───────────┐
                        ▼                       ▼
                    dismissed               flagged
                  (audit only)                  │
                                   [Investigator reports]
                                                │
                              ┌─────────────────┼─────────────────┐
                              ▼                 ▼                 ▼
                      Telegram API        email draft        NCMEC XML
                  account.reportPeer   (OS mail client)    (local file)
                              │
                     entities (reported)
                              │
                       ┌──────┴────────────────────────────┐
                       ▼                                   ▼
              Similar-Name Scanner                  Poller Service
         (runs immediately post-report)           (runs every 24h)
                       │                                   │
           new entities → pending              takedown_checks table
           with source=similar_name                        │
                                              ┌────────────┴────────────┐
                                              ▼                         ▼
                                         taken_down               still_active
                                       (3× not found)         (14d no removal)
```

---

## File Layout on Disk

```
TeleSafe/
├── .env                  ← api_id, api_hash, phone number (NEVER commit)
├── telesafe.session      ← Telethon session (NEVER commit)
├── telesafe.db           ← SQLite database
├── exports/              ← generated NCMEC XML files, email drafts
│   └── cybertip_001_2026-04-05.xml
└── logs/
    └── telesafe.log      ← audit log of all actions with timestamps
```

Both `.env` and `.session` must be in `.gitignore` from the first commit.

---

## Getting NCMEC CyberTipline API Credentials

This is not hard — it requires a short application process, not a technical setup.

1. Go to [cybertipline.org](https://www.missingkids.org/gethelpnow/cybertipline)
2. Navigate to the "Electronic Service Providers" section → "ESP Reporting"
3. Email NCMEC's technology team explaining:
   - What TeleSafe is (a local investigation tool for NGO/law enforcement use)
   - That it scans Telegram for CSAM and files reports
   - That you want API access to submit CyberTipline reports programmatically
4. NCMEC will respond within 1–3 weeks, request more details about your organization, and issue a username/password for the test environment first
5. After testing, they issue production credentials

**v1 does not block on this.** The XML export flow works without credentials — you just submit the XML file manually at their portal. When credentials arrive, v2 automates the submission step.

---

## Telegram API Calls Reference

| Flow | API Method | What it does |
|---|---|---|
| Setup | SendCodeRequest + SignInRequest | Authenticate user session |
| Scan (Track 1) | contacts.search | Search by keyword → channels/users |
| Scan (Track 2) | contacts.resolveUsername / get_entity | Resolve known ID to profile |
| Scan (both) | users.getFullUser / channels.getFullChannel | Fetch full profile metadata |
| Scan (both) | GetProfilePhotosRequest + download | Profile photo bytes → memory only |
| Similar-name | contacts.search | Search by name after a report |
| Report | account.reportPeer | Report whole account for child abuse |
| Report | messages.report | Report specific messages |
| Report | account.reportProfilePhoto | Report profile photo specifically |
| Poll | contacts.resolveUsername | Check if entity still exists |

---

## What We Are NOT Building (Explicit Boundaries)

- **No message content scraping.** We search for channels by keyword; we never archive or read their posts.
- **No media download.** Profile photos exist in RAM for milliseconds. No other media is touched.
- **No autonomous reporting.** Every report requires the investigator to write a description and press a button.
- **No web interface.** Textual terminal app only. No ports open.
- **No cloud storage.** DB, session, and exports live entirely on the investigator's machine.
- **No automatic email sending.** The email draft is opened — the investigator reviews and sends it.
- **No DM or private channel access.** Only public entities are scanned.

---

*This document should be read alongside PRD.md.*
*v1.1 — Updated to reflect: UI=Textual, single-operator, two-track discovery model, similar-name expansion strategy, NCMEC credential path.*
