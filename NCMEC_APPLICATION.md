# NCMEC CyberTipline API — Application Guide

## Who to contact

**Primary contact:**
Email: `espteam@ncmec.org`
Subject line: `CyberTipline ESP API Access Request — TeleSafe`

**Secondary / general:**
Phone: 1-800-843-5678 (NCMEC main line, ask for the ESP/Technology team)
Web: https://www.missingkids.org/gethelpnow/cybertipline (scroll to "Electronic Service Providers")

---

## What to expect

- Response within **5–15 business days**
- They will ask follow-up questions about your organization and data handling
- First access is to the **test environment** (exttest.cybertip.org)
- Production credentials issued after test validation
- No fee — the API is free for qualifying organizations

---

## Email template

---

**To:** espteam@ncmec.org
**Subject:** CyberTipline ESP API Access Request — TeleSafe

Dear NCMEC Technology Team,

I am writing to request access to the CyberTipline Reporting API for a child safety investigation tool I am developing called **TeleSafe**.

**About TeleSafe**

TeleSafe is a local desktop tool designed for use by vetted investigators and NGOs to identify, document, and report child sexual abuse material (CSAM) and child violence content distributed via Telegram public channels and user accounts.

The tool:
- Searches Telegram's public channels and user accounts using configured keyword lists
- Captures metadata only (usernames, bios, member counts, profile photo hashes) — no CSAM content is ever downloaded or stored
- Files abuse reports directly via Telegram's MTProto API using the `InputReportReasonChildAbuse` reason
- Tracks whether reported accounts are taken down by Telegram over time
- Generates structured NCMEC CyberTipline reports for mandatory/voluntary submission

**How we intend to use the API**

When TeleSafe files an in-app report to Telegram and confirms a violation, it generates a CyberTipline-formatted report. We would like to submit these reports programmatically via the CyberTipline Reporting API rather than manually through the web portal, to ensure timely and consistent reporting.

We will submit:
- The Telegram URL of the reported account/channel
- The date and time of discovery
- A description of what was observed
- File hashes (SHA256) of profile photos where applicable — we do not submit the images themselves

**Data handling**

- All data is stored locally on the investigator's machine in an encrypted SQLite database
- No CSAM content is stored at any point — only metadata and hashes
- The tool is not a public-facing service and is not distributed openly
- Access is restricted to vetted operators

**Organization details**

Name: Inderpreet Singh
Role: Founder and Developer of TeleSafe
Organization type: Independent researcher
Country of operation: Singapore
Contact: likhariinder@gmail.com

I am happy to provide any additional information, undergo a review process, or arrange a call with your team. I look forward to working with NCMEC on this.

Thank you for the critical work you do.

Sincerely,
Inderpreet Singh
likhariinder@gmail.com

---

## After you receive credentials

NCMEC will provide:
- A username and password for the test environment: `https://exttest.cybertip.org/ispws/`
- Documentation URL: `https://report.cybertip.org/ispws/documentation`

Test your integration against the test environment first. Once NCMEC validates your test submissions, they issue production credentials for `https://report.cybertip.org/ispws/`.

The TeleSafe codebase will have the NCMEC submission endpoint ready in v2 — drop the credentials into `.env` and it activates automatically.
