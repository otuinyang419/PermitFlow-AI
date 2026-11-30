---
name: permitflow-ai
description: Extract key fields from building permit application PDFs and check each one against compliance rules (missing TIN or signature, invalid TIN format, zoning violations, floor limits, future dates, high-value projects, duplicate applications). Use when the user wants to process, audit, screen or tabulate building or planning permit applications, or turn a folder of permit PDFs into a spreadsheet with compliance flags.
---

# PermitFlow AI - Building Permit Compliance Engine

PermitFlow AI turns a folder of building permit application PDFs into:

- `permitflow_results.csv`: one row per application with every extracted field, a status (COMPLIANT / NEEDS REVIEW / FLAGGED) and the reasons
- `permitflow_results.json`: the same data, structured for you to read
- `permitflow_report.md`: a plain-language report a planning officer can read

The script does the bulk, repeatable work. You (the agent) handle anything the script cannot read and adapt the settings to the user's own form.

**Privacy and safety:** the script runs fully offline. It makes no network calls and only reads the PDFs it is pointed at. It writes only to the output folder.

## Requirements

Python 3.8+ with `pdfplumber` and `pandas`:

```bash
pip install pdfplumber pandas
```

## Workflow

### 1. Run the engine

```bash
python <skill_dir>/scripts/permitflow.py --input <folder_or_pdfs> --out <output_folder> --dump-text
```

- `--input` accepts one or more folders (searched recursively) or PDF files.
- `--dump-text` saves each PDF's raw text to `<out>/text/` so you can inspect it.
- `--config` points to a custom settings file (see step 3). The default is `config/default_config.json`.
- `--today YYYY-MM-DD` sets the date used for the future-date check (useful for re-running old batches).

### 2. Check what the script could not read

Open `permitflow_results.json` and look for:

- **"Unreadable PDF"** issues: the file is a scanned image with no text layer. If you can view PDFs or images, read the page yourself. Otherwise tell the user the file needs OCR.
- **"Missing required field"** issues: either the form really left it blank, or the form uses a label the settings don't know. Check `<out>/text/<file>.txt` to tell which.

If a value is genuinely present in the document but was missed, write it to a corrections file and re-run:

```json
{
  "Permit_07.pdf": { "tin": "12345678-0001", "signature": "J. Doe" }
}
```

```bash
python <skill_dir>/scripts/permitflow.py --input <folder> --out <output_folder> --overrides corrections.json
```

Corrected rows are marked `corrected = yes` in the CSV. **Only enter values you actually read in the document. Never guess or invent a value.** If a field is truly blank, leave it blank so it gets flagged.

### 3. Adapt to the user's form and local rules (when needed)

If many fields are missing because the user's form uses different wording, copy `config/default_config.json`, add the form's exact labels to the matching field lists under `"fields"`, and run with `--config`. The engine matches `Label:` patterns. It is case-insensitive, handles several labels on one line, and handles values on the line below a label.

The rules under `"rules"` can be changed without touching code:

| Setting | What it does |
|---|---|
| `required_fields` | Fields that must be filled, otherwise the application is FLAGGED |
| `tin_pattern` | Regex the TIN must match (default: Nigerian FIRS format `12345678-0001`) |
| `valuation_review_threshold` | Projects above this value are marked NEEDS REVIEW |
| `max_floors_by_zone` | Floor limits per zone |
| `allowed_structures_by_zone` | Structure types allowed in each zone |
| `flag_duplicate_tin`, `flag_duplicate_site_address` | Flag possible duplicate applications |

Ask the user for their local rules if they mention specific regulations. Don't invent regulatory limits. The defaults are examples.

### 4. Report back

Summarise for the user: how many were checked, how many flagged, the most common problems, and which applications need attention first. Point them to the CSV and report. Make clear that the automated checks support, but do not replace, an officer's decision.

## Statuses

- **FLAGGED**: at least one critical problem (missing required field, invalid TIN, zoning breach, future-dated application)
- **NEEDS REVIEW**: no critical problems, but something a person should check (high value, possible duplicate, unreadable value, unknown zone, scanned PDF)
- **COMPLIANT**: passed every configured check

## Try it

Six fictional sample permits are in `samples/`. They use two different form layouts:

```bash
python <skill_dir>/scripts/permitflow.py --input <skill_dir>/samples --out ./permitflow_demo --today 2026-11-30
```

Expected result: 1 compliant, 1 needs review, 4 flagged.
