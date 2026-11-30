# PermitFlow AI – Automated Building Permit Compliance Engine

PermitFlow AI reads building permit application PDFs, extracts the key fields and checks every application against configurable compliance rules. It outputs a clean spreadsheet and a plain-language report for planning officers.

It works as a standalone Python tool and as an **AI agent skill** (Claude Code, Codex, Cursor and other agents that use the SKILL.md standard). See `SKILL.md`.

## What it checks

| Check | Result if it fails |
|---|---|
| Required fields filled (applicant, TIN, site address, structure type, valuation, date, signature) | 🚨 Flagged |
| TIN matches the expected format (default: FIRS `12345678-0001`) | 🚨 Flagged |
| Structure type allowed in the zoning district | 🚨 Flagged |
| Number of floors within the zone limit | 🚨 Flagged |
| Application date not in the future | 🚨 Flagged |
| Project value above the review threshold | ⚠️ Needs review |
| Same TIN or site address used in another application | ⚠️ Needs review |
| Scanned PDF with no readable text | ⚠️ Needs review |

All labels and rules live in `config/default_config.json`, so you can adapt it to a new form or local regulations without changing code.

## Quick start

```bash
pip install pdfplumber pandas
python scripts/permitflow.py --input samples --out permitflow_demo --today 2026-11-30
```

Output (in `permitflow_demo/`):
- `permitflow_results.csv`: one row per application, with status and reasons
- `permitflow_results.json`: the same data in structured form
- `permitflow_report.md`: a readable summary report

## Features

- Reads **all pages**, not just page 1
- Handles **different form wording** ("Applicant Name" / "Name of Applicant", "TIN" / "Tax ID", and so on), two fields on one line, and values on the line below a label
- Understands money like `NGN 1.2 billion`, `₦750M` and `N 18,500,000`, and dates like `5th November 2026`
- **Corrections file** (`--overrides`) to fill in values a person or AI agent read from scanned pages, then re-run the checks
- Fully **offline**: no network calls, no paid APIs

## Structure

```text
├── SKILL.md                    # Instructions for AI agents
├── scripts/permitflow.py       # Extraction + compliance engine
├── config/default_config.json  # Field labels and compliance rules
└── samples/                    # Six fictional permit PDFs (two form layouts)
```

## Tech stack

Python 3, pdfplumber, pandas.

---
Built by Obong Otuinyang. Automated checks support, but do not replace, a planning officer's decision.
