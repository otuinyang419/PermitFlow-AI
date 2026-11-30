#!/usr/bin/env python3
"""
PermitFlow AI - building permit extraction and compliance engine.

Reads building permit application PDFs, pulls out the key fields,
checks each application against configurable compliance rules, and
writes a results table (CSV + JSON) and a plain-language report (Markdown).

Runs fully offline. No network calls. Only reads the files you point it at
and writes to the output folder you choose.

Usage:
    python permitflow.py --input ./permits --out ./permitflow_output
    python permitflow.py --input ./permits --config my_rules.json --dump-text
    python permitflow.py --input ./permits --overrides fixes.json

Requires: pdfplumber, pandas
"""

import argparse
import json
import re
import sys
from datetime import datetime, date
from pathlib import Path

try:
    import pdfplumber
    import pandas as pd
except ImportError:
    sys.exit("Missing packages. Install them with:  pip install pdfplumber pandas")

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = SCRIPT_DIR.parent / "config" / "default_config.json"

DATE_FORMATS = [
    "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d/%m/%y",
    "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%B %d %Y",
]


# ----------------------------------------------------------------------------
# Config
# ----------------------------------------------------------------------------

def load_config(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    # Build one list of (alias, field) pairs, longest alias first so that
    # "Tax Identification Number (TIN)" wins over "TIN".
    pairs = []
    for field, aliases in cfg["fields"].items():
        for alias in aliases:
            pairs.append((alias, field))
    pairs.sort(key=lambda p: len(p[0]), reverse=True)
    cfg["_label_pairs"] = pairs
    return cfg


# ----------------------------------------------------------------------------
# Extraction
# ----------------------------------------------------------------------------

def read_pdf_text(path):
    """Return (full_text, page_count). Reads every page."""
    pages = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            pages.append(page.extract_text() or "")
        count = len(pdf.pages)
    # A form-feed line marks page breaks so values never jump across pages.
    return "\n\f\n".join(pages), count


def find_labels(line, label_pairs):
    """Find every 'Label:' in a line. Returns sorted, non-overlapping
    list of (start, end_of_colon, field)."""
    hits = []
    taken = []
    for alias, field in label_pairs:
        pattern = r"(?<![A-Za-z])" + re.escape(alias) + r"\s*[:：]"
        for m in re.finditer(pattern, line, flags=re.IGNORECASE):
            s, e = m.start(), m.end()
            if any(s < te and e > ts for ts, te in taken):
                continue
            taken.append((s, e))
            hits.append((s, e, field))
    hits.sort()
    return hits


def is_blank(value, blank_markers):
    if value is None:
        return True
    v = str(value).strip()
    if not v:
        return True
    up = v.upper()
    for marker in blank_markers:
        m = marker.upper()
        if up == m or (m.startswith("[") and up.startswith(m)) or (m == "__" and set(v) <= set("_ ")):
            return True
    return False


def extract_fields(text, cfg):
    """Label-based extraction. Handles several 'Label: value' pairs on one
    line and values that sit on the line after their label."""
    lines = [l.strip() if l != "\f" else "\f" for l in text.split("\n")]
    found = {}
    for i, line in enumerate(lines):
        hits = find_labels(line, cfg["_label_pairs"])
        for n, (s, e, field) in enumerate(hits):
            end = hits[n + 1][0] if n + 1 < len(hits) else len(line)
            value = line[e:end].strip(" :\t")
            # Value may be on the next line if nothing follows the label.
            if not value and i + 1 < len(lines):
                nxt = lines[i + 1].strip()
                if (nxt and nxt != "\f" and ":" not in nxt and len(nxt) <= 80
                        and not nxt.endswith(".") and not find_labels(nxt, cfg["_label_pairs"])):
                    value = nxt
            if field not in found or is_blank(found[field], cfg["blank_markers"]):
                found[field] = value
    return found


def parse_money(value, cfg):
    if is_blank(value, cfg["blank_markers"]):
        return None
    v = str(value).strip()
    for sym in sorted(cfg["currency_symbols"], key=len, reverse=True):
        v = re.sub(r"(?<![A-Za-z])" + re.escape(sym) + r"(?![A-Za-z])", "", v, flags=re.IGNORECASE)
    v = v.replace(",", "").strip()
    multiplier = 1
    m = re.search(r"(billion|bn|million|m|thousand|k)\b", v, flags=re.IGNORECASE)
    if m:
        word = m.group(1).lower()
        multiplier = {"billion": 1e9, "bn": 1e9, "million": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3}[word]
        v = v[:m.start()]
    num = re.search(r"\d+(\.\d+)?", v)
    return float(num.group()) * multiplier if num else None


def parse_date(value, blank_markers):
    if is_blank(value, blank_markers):
        return None
    v = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", str(value).strip())
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


def parse_int(value):
    m = re.search(r"\d+", str(value or ""))
    return int(m.group()) if m else None


# ----------------------------------------------------------------------------
# Compliance rules
# ----------------------------------------------------------------------------

FIELD_NAMES = {"tin": "TIN", "applicant_name": "applicant name", "site_address": "site address",
               "structure_type": "structure type", "application_date": "application date"}


def nice(field):
    return FIELD_NAMES.get(field, field.replace("_", " "))


def norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def check_record(rec, cfg, today):
    """Return list of (severity, category, message). Severity: CRITICAL or REVIEW."""
    rules = cfg["rules"]
    blanks = cfg["blank_markers"]
    issues = []

    if rec.get("_no_text"):
        issues.append(("REVIEW", "Unreadable PDF", "No readable text layer (likely a scanned image). Needs manual or OCR reading."))
        return issues

    # 1. Required fields
    for field in rules.get("required_fields", []):
        if is_blank(rec.get(field), blanks):
            issues.append(("CRITICAL", "Missing required field", f"Missing required field: {nice(field)}"))

    # 2. TIN format
    tin = rec.get("tin")
    pattern = rules.get("tin_pattern")
    if pattern and not is_blank(tin, blanks):
        if not re.match(pattern, re.sub(r"\s", "", str(tin))):
            issues.append(("CRITICAL", "Invalid TIN format", f"TIN '{tin}' does not match the expected format"))

    # 3. Valuation
    val = rec.get("valuation_amount")
    if not is_blank(rec.get("valuation"), blanks) and val is None:
        issues.append(("REVIEW", "Unreadable valuation", f"Valuation '{rec.get('valuation')}' could not be read as a number"))
    threshold = rules.get("valuation_review_threshold")
    if val is not None and threshold and val > threshold:
        issues.append(("REVIEW", "High-value project", f"High-value project ({val:,.0f}) is above the review threshold ({threshold:,.0f})"))

    # 4. Date
    if not is_blank(rec.get("application_date"), blanks):
        d = rec.get("application_date_parsed")
        if d is None:
            issues.append(("REVIEW", "Unreadable date", f"Application date '{rec.get('application_date')}' could not be read"))
        elif d > today:
            issues.append(("CRITICAL", "Future-dated application", f"Application date {d.isoformat()} is in the future"))

    # 5. Zoning: allowed structure type and floor limits
    zone = rec.get("zone")
    if not is_blank(zone, blanks):
        allowed_map = {norm(k): v for k, v in rules.get("allowed_structures_by_zone", {}).items()}
        floors_map = {norm(k): v for k, v in rules.get("max_floors_by_zone", {}).items()}
        z = norm(zone)
        structure = rec.get("structure_type")
        if z in allowed_map and not is_blank(structure, blanks):
            allowed = [norm(a) for a in allowed_map[z]]
            st = norm(structure)
            if not any(a in st or st in a for a in allowed):
                issues.append(("CRITICAL", "Structure type not allowed in zone", f"Structure type '{structure}' is not allowed in the {zone} zone"))
        floors = parse_int(rec.get("floors"))
        if z in floors_map and floors is not None and floors > floors_map[z]:
            issues.append(("CRITICAL", "Too many floors for zone", f"{floors} floors exceeds the {zone} zone limit of {floors_map[z]}"))
        if z not in allowed_map and z not in floors_map:
            issues.append(("REVIEW", "Zone not in rules", f"Zone '{zone}' is not in the rules settings, so zoning was not checked"))

    return issues


def add_duplicate_issues(records, cfg):
    rules = cfg["rules"]
    blanks = cfg["blank_markers"]
    checks = []
    if rules.get("flag_duplicate_tin"):
        checks.append(("tin", "TIN"))
    if rules.get("flag_duplicate_site_address"):
        checks.append(("site_address", "site address"))
    for field, label in checks:
        groups = {}
        for r in records:
            v = r.get(field)
            if not is_blank(v, blanks):
                groups.setdefault(norm(v), []).append(r)
        for group in groups.values():
            if len(group) > 1:
                names = [g["file_name"] for g in group]
                for r in group:
                    others = ", ".join(n for n in names if n != r["file_name"])
                    r["_issues"].append(("REVIEW", f"Possible duplicate (same {label})", f"Same {label} as {others} (possible duplicate application)"))


# ----------------------------------------------------------------------------
# Output
# ----------------------------------------------------------------------------

def status_for(issues):
    sev = {i[0] for i in issues}
    if "CRITICAL" in sev:
        return "FLAGGED"
    if "REVIEW" in sev:
        return "NEEDS REVIEW"
    return "COMPLIANT"


def write_report(records, out_dir, cfg):
    total = len(records)
    counts = {k: sum(1 for r in records if r["status"] == k) for k in ("FLAGGED", "NEEDS REVIEW", "COMPLIANT")}
    lines = [
        "# PermitFlow AI - Compliance Report",
        "",
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "",
        "## Summary",
        "",
        f"- Applications checked: **{total}**",
        f"- Flagged (must be fixed before approval): **{counts['FLAGGED']}**",
        f"- Needs review (a person should check): **{counts['NEEDS REVIEW']}**",
        f"- Compliant: **{counts['COMPLIANT']}**",
        "",
    ]

    # Most common problems
    tally = {}
    for r in records:
        for _sev, cat, _msg in r["_issues"]:
            tally[cat] = tally.get(cat, 0) + 1
    if tally:
        lines += ["## Most common problems", ""]
        for k, v in sorted(tally.items(), key=lambda kv: -kv[1])[:8]:
            lines.append(f"- {k} - {v}")
        lines.append("")

    for label in ("FLAGGED", "NEEDS REVIEW"):
        group = [r for r in records if r["status"] == label]
        if not group:
            continue
        lines += [f"## {label.title()} applications", ""]
        for r in group:
            who = r.get("applicant_name") or "Unknown applicant"
            lines.append(f"### {r['file_name']} - {who}")
            for sev, _cat, msg in r["_issues"]:
                tag = "🚨" if sev == "CRITICAL" else "⚠️"
                lines.append(f"- {tag} {msg}")
            lines.append("")

    ok = [r for r in records if r["status"] == "COMPLIANT"]
    if ok:
        lines += ["## Compliant applications", ""]
        for r in ok:
            lines.append(f"- {r['file_name']} - {r.get('applicant_name') or ''}")
        lines.append("")

    lines += [
        "---",
        "Rules come from the settings file. Automated checks support, but do not replace, a planning officer's decision.",
    ]
    (out_dir / "permitflow_report.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="PermitFlow AI - permit extraction and compliance checks")
    ap.add_argument("--input", required=True, nargs="+", help="PDF files or folders containing PDFs")
    ap.add_argument("--out", default="permitflow_output", help="Output folder (default: permitflow_output)")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG), help="Settings JSON (field labels and rules)")
    ap.add_argument("--overrides", help="JSON of corrected field values: {\"file.pdf\": {\"tin\": \"...\"}}")
    ap.add_argument("--dump-text", action="store_true", help="Also save each PDF's raw text to <out>/text/")
    ap.add_argument("--today", help="Treat this date (YYYY-MM-DD) as today, for date checks")
    args = ap.parse_args()

    cfg = load_config(args.config)
    today = date.fromisoformat(args.today) if args.today else date.today()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    overrides = {}
    if args.overrides:
        with open(args.overrides, encoding="utf-8") as f:
            overrides = json.load(f)

    pdfs = []
    for item in args.input:
        p = Path(item)
        if p.is_dir():
            pdfs += sorted(p.rglob("*.pdf")) + sorted(p.rglob("*.PDF"))
        elif p.suffix.lower() == ".pdf" and p.exists():
            pdfs.append(p)
    pdfs = sorted(set(pdfs))
    if not pdfs:
        sys.exit("No PDF files found in the input you gave.")

    print(f"Scanning {len(pdfs)} permit PDF(s)...")
    records = []
    for path in pdfs:
        rec = {"file_name": path.name}
        try:
            text, pages = read_pdf_text(path)
        except Exception as exc:  # damaged or encrypted file
            rec.update({"pages": 0, "_no_text": True, "_issues": [("REVIEW", "Unreadable PDF", f"Could not open PDF: {exc}")]})
            records.append(rec)
            continue
        rec["pages"] = pages
        if args.dump_text:
            (out_dir / "text").mkdir(exist_ok=True)
            (out_dir / "text" / (path.stem + ".txt")).write_text(text, encoding="utf-8")
        if len(text.strip()) < 20:
            rec["_no_text"] = True
        else:
            rec.update(extract_fields(text, cfg))
        # Corrections supplied by a person or the AI agent take priority.
        if path.name in overrides:
            rec.update(overrides[path.name])
            rec["_no_text"] = False
            rec["corrected"] = "yes"
        rec["valuation_amount"] = parse_money(rec.get("valuation"), cfg)
        rec["application_date_parsed"] = parse_date(rec.get("application_date"), cfg["blank_markers"])
        rec["_issues"] = check_record(rec, cfg, today)
        records.append(rec)

    add_duplicate_issues(records, cfg)

    for r in records:
        r["status"] = status_for(r["_issues"])
        r["issue_count"] = len(r["_issues"])
        r["issues"] = " | ".join(f"{s}: {m}" for s, _c, m in r["_issues"])

    field_cols = list(cfg["fields"].keys())
    cols = ["file_name", "status", "issue_count", "issues"] + field_cols + ["valuation_amount", "pages"]
    if any(r.get("corrected") for r in records):
        cols.append("corrected")
    df = pd.DataFrame(records)
    for c in cols:
        if c not in df.columns:
            df[c] = None
    df = df[cols]
    for c in field_cols:
        df[c] = df[c].apply(lambda v: None if is_blank(v, cfg["blank_markers"]) else v)
    df.to_csv(out_dir / "permitflow_results.csv", index=False, encoding="utf-8-sig")

    json_records = []
    for r in records:
        json_records.append({
            "file_name": r["file_name"],
            "status": r["status"],
            "issues": [{"severity": s, "category": c, "message": m} for s, c, m in r["_issues"]],
            "fields": {f: r.get(f) for f in field_cols},
            "valuation_amount": r.get("valuation_amount"),
        })
    (out_dir / "permitflow_results.json").write_text(json.dumps(json_records, indent=2, ensure_ascii=False), encoding="utf-8")

    write_report(records, out_dir, cfg)

    counts = df["status"].value_counts().to_dict()
    print(f"Done. Compliant: {counts.get('COMPLIANT', 0)} | Needs review: {counts.get('NEEDS REVIEW', 0)} | Flagged: {counts.get('FLAGGED', 0)}")
    print(f"Results written to: {out_dir.resolve()}")


if __name__ == "__main__":
    main()
