# cleanup.py — Elite RevOps CSV cleaner + fuzzy duplicate suggestions
# Paste this entire file into cleanup.py and save.
# Required libs: phonenumbers (optional but recommended), rapidfuzz
# Install: & .\venv\Scripts\python.exe -m pip install phonenumbers rapidfuzz

import re
import pandas as pd
from pathlib import Path

# optional libraries
try:
    import phonenumbers
    HAS_PHONENUM = True
except Exception:
    HAS_PHONENUM = False

try:
    from rapidfuzz import fuzz
    HAS_RAPIDFUZZ = True
except Exception:
    HAS_RAPIDFUZZ = False

# ---- config ----
FREE_EMAIL_DOMAINS = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com",
    "aol.com", "icloud.com", "protonmail.com", "ymail.com"
}
COUNTRY_TO_REGION = {
    "india": "IN", "ind": "IN", "in": "IN",
    "usa": "US", "united states": "US", "us": "US",
    "uk": "GB", "united kingdom": "GB",
    "canada": "CA", "ca": "CA",
    "australia": "AU", "au": "AU"
}
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

# ---- helpers ----
def is_valid_email(email: str) -> bool:
    if not isinstance(email, str):
        return False
    email = email.strip()
    return bool(EMAIL_RE.match(email))

def tidy_text(col: pd.Series) -> pd.Series:
    return col.astype(str).str.strip().replace({"nan": ""})

def parse_name(fullname: str):
    fullname = (fullname or "").strip()
    if not fullname:
        return "", "", ""
    parts = fullname.split()
    first = parts[0]
    last = parts[-1] if len(parts) > 1 else ""
    initials = "".join([p[0].upper() for p in parts if p])
    return first, last, initials

def guess_region_from_country(country_str: str):
    if not isinstance(country_str, str):
        return None
    k = country_str.strip().lower()
    return COUNTRY_TO_REGION.get(k)

def digits_only(s: str):
    return re.sub(r"\D", "", str(s or ""))

def format_phone_to_e164(raw_phone: str, country_hint: str = None):
    digits = digits_only(raw_phone)
    if not digits:
        return ""
    # handle leading 00 -> +...
    if raw_phone.strip().startswith("00"):
        try_text = "+" + digits.lstrip("0")
    else:
        try_text = None

    region = guess_region_from_country(country_hint) if country_hint else None

    if HAS_PHONENUM:
        # try international style
        if try_text:
            try:
                pn = phonenumbers.parse(try_text, None)
                if phonenumbers.is_valid_number(pn):
                    return phonenumbers.format_number(pn, phonenumbers.PhoneNumberFormat.E164)
            except Exception:
                pass
        # try +digits
        if len(digits) > 10:
            try:
                pn = phonenumbers.parse("+" + digits, None)
                if phonenumbers.is_valid_number(pn):
                    return phonenumbers.format_number(pn, phonenumbers.PhoneNumberFormat.E164)
            except Exception:
                pass
        # try region hint
        tried = set()
        if region:
            tried.add(region)
            try:
                pn = phonenumbers.parse(digits, region)
                if phonenumbers.is_valid_number(pn):
                    return phonenumbers.format_number(pn, phonenumbers.PhoneNumberFormat.E164)
            except Exception:
                pass
        # fallback common regions
        for r in ["IN", "US", "GB", "CA", "AU"]:
            if r in tried:
                continue
            try:
                pn = phonenumbers.parse(digits, r)
                if phonenumbers.is_valid_number(pn):
                    return phonenumbers.format_number(pn, phonenumbers.PhoneNumberFormat.E164)
            except Exception:
                pass

    # fallback: if digits >10 return +digits
    if len(digits) > 10:
        return "+" + digits
    # if 10 digits and region hint, add cc
    if len(digits) == 10 and region:
        region_to_cc = {"IN": "91", "US": "1", "GB": "44", "CA": "1", "AU": "61"}
        cc = region_to_cc.get(region, "")
        return ("+" + cc + digits) if cc else digits
    return digits[-10:]

# fuzzy helper
def fuzzy_score(a: str, b: str) -> int:
    if not HAS_RAPIDFUZZ:
        # simple fallback: exact match -> 100 else 0
        return 100 if str(a).strip().lower() == str(b).strip().lower() and a else 0
    return int(fuzz.token_sort_ratio(str(a or ""), str(b or "")))

# ---- main pipeline ----
p = Path("input.csv")
if not p.exists():
    raise SystemExit("input.csv not found in current folder. Save your file as input.csv in this folder.")

df = pd.read_csv(p, dtype=str, keep_default_na=False)
initial_rows = len(df)
print("Rows loaded:", initial_rows)

# normalize shape
if df.shape[1] == 1:
    first_col = df.columns[0]
    df = df[first_col].astype(str).str.split(",", expand=True)
    df.columns = ["name", "email", "phone", "company", "country"]
else:
    expected = ["name", "email", "phone", "company", "country"]
    if df.shape[1] >= 5:
        df = df.iloc[:, :5].copy()
        df.columns = expected
    else:
        cols = df.columns.tolist()
        for i in range(len(cols), 5):
            df[i] = ""
        df = df.iloc[:, :5]
        df.columns = expected

# tidy
for c in ["name", "email", "company", "country"]:
    df[c] = tidy_text(df[c])

# uppercase full name (you asked earlier)
df['name'] = df['name'].str.upper()

# email normalize/validate
df['email'] = df['email'].astype(str).str.lower().str.strip()
df['__valid_email'] = df['email'].apply(is_valid_email)
df['email_domain'] = df['email'].apply(lambda e: e.split('@')[-1] if isinstance(e, str) and '@' in e else "")
df['is_corporate'] = df['email_domain'].apply(lambda d: bool(d) and d not in FREE_EMAIL_DOMAINS)
invalid_emails_count = int((df['__valid_email'] == False).sum())

# name parse
df[['first_name', 'last_name', 'initials']] = df['name'].apply(lambda n: pd.Series(parse_name(n)))

# phone: single cleaned column
df['phone_digits'] = df['phone'].apply(digits_only)
df['country_hint'] = df['country'].astype(str).replace({"nan": ""})
df['phone'] = df.apply(lambda r: format_phone_to_e164(r['phone'], r['country_hint']), axis=1)
df = df.drop(columns=['phone_digits', 'country_hint'], errors='ignore')

# drop rows no contact
before_drop = len(df)
df = df[~((df['__valid_email'] == False) & (df['phone'].str.len() == 0))]
dropped_no_contact = before_drop - len(df)

# dedupe by email/phone (exact)
before_dedupe = len(df)
df = df.drop_duplicates(subset=['email', 'phone'], keep='first')
deduped = before_dedupe - len(df)

# prepare final out
out = df.copy()
cols_order = ['name', 'first_name', 'last_name', 'initials', 'email', 'email_domain', 'is_corporate',
              'phone', 'company', 'country']
for c in cols_order:
    if c not in out.columns:
        out[c] = ""
out = out[cols_order]
out.to_csv("output.csv", index=False)

# ---- Fuzzy duplicate detection (suggestions) ----
# Conservative pairwise check (n small; for large n we'd sample/index)
pairs = []
n = len(out)
rows = out.reset_index()  # keep original index in 'index' column
for i in range(n):
    for j in range(i+1, n):
        a = rows.loc[i]
        b = rows.loc[j]
        # compute scores
        name_score = fuzzy_score(a['name'], b['name'])
        email_score = fuzzy_score(a['email'], b['email'])
        phone_match = 100 if (a['phone'] and b['phone'] and a['phone'] == b['phone']) else 0
        # combined heuristic
        combined = max(name_score, email_score, phone_match)
        reason = []
        if name_score >= 85:
            reason.append(f"name:{name_score}")
        if email_score >= 90:
            reason.append(f"email:{email_score}")
        if phone_match:
            reason.append("phone:exact")
        # threshold to consider
        if combined >= 85:
            pairs.append({
                "idx_a": int(a['index']),
                "idx_b": int(b['index']),
                "name_a": a['name'],
                "name_b": b['name'],
                "email_a": a['email'],
                "email_b": b['email'],
                "phone_a": a['phone'],
                "phone_b": b['phone'],
                "score": combined,
                "reason": ";".join(reason) if reason else "similar"
            })

# Save suggestions CSV
dupes_df = pd.DataFrame(pairs, columns=[
    "idx_a","idx_b","name_a","name_b","email_a","email_b","phone_a","phone_b","score","reason"
])
if len(dupes_df) == 0:
    dupes_df = pd.DataFrame(columns=["idx_a","idx_b","name_a","name_b","email_a","email_b","phone_a","phone_b","score","reason"])
dupes_df.to_csv("duplicates_suggestions.csv", index=False)

# Save report + html
report = {
    "initial_rows": initial_rows,
    "invalid_emails_count": int(invalid_emails_count),
    "rows_dropped_no_contact": int(dropped_no_contact),
    "duplicates_removed": int(deduped),
    "final_rows": len(out),
    "phonenumbers_installed": bool(HAS_PHONENUM),
    "rapidfuzz_installed": bool(HAS_RAPIDFUZZ),
    "fuzzy_pairs_found": len(dupes_df)
}
pd.Series(report).to_csv("report.csv", header=False)

html = []
html.append("<html><head><meta charset='utf-8'><title>Cleanup Report</title></head><body>")
html.append("<h1>Cleanup Report</h1><ul>")
for k,v in report.items():
    html.append(f"<li><strong>{k.replace('_',' ').title()}:</strong> {v}</li>")
html.append("</ul>")
html.append("<h2>Sample rows (top 10)</h2>")
html.append(out.head(10).to_html(index=False))
html.append("</body></html>")
Path("report.html").write_text("\n".join(html), encoding="utf-8")

# console quick report
print("\n=== Quick Report ===")
for k,v in report.items():
    print(f"{k.replace('_',' ').title()}: {v}")
print("====================\n")
print(out.head(10))
print("\nSaved: output.csv, report.csv, report.html, duplicates_suggestions.csv")
# -------------------------
# Enhancements (append-only)
# - Creates user-friendly name fields
# - Adds is_free_email, simple lead_score, timestamp
# - Saves output_enhanced.csv and hubspot_import.csv
# - Writes a tiny log file enhancements.log
# Paste this block at the END of cleanup.py
# -------------------------

from datetime import datetime

# read the cleaned output we already produced
out_path = Path("output.csv")
if not out_path.exists():
    print("Warning: output.csv not found — skipping enhancements.")
else:
    df_enh = pd.read_csv(out_path, dtype=str, keep_default_na=False)

    # 1) Title-cased friendly names (keeps original uppercase 'name' intact)
    def title_safe(s: str) -> str:
        s = str(s or "").strip()
        return s.title() if s else ""

    df_enh['first_name_title'] = df_enh['first_name'].apply(title_safe)
    df_enh['last_name_title']  = df_enh['last_name'].apply(title_safe)

    # 2) is_free_email (True if domain in our free list)
    df_enh['is_free_email'] = df_enh['email_domain'].apply(lambda d: (d or "").lower() in FREE_EMAIL_DOMAINS)

    # 3) Simple lead score heuristic (0-100):
    #    - start 0
    #    - +40 if corporate email
    #    - +30 if valid phone present
    #    - +30 if valid email (regex passed earlier)
    def compute_lead_score(row):
        score = 0
        if row.get('is_corporate') in [True, 'True', 'true', 1]: score += 40
        if isinstance(row.get('phone'), str) and len(str(row['phone']).strip()) > 0: score += 30
        if row.get('__valid_email') in [True, 'True', 'true', 1]: score += 30
        return min(100, score)

    # NOTE: __valid_email exists in core dataframe before final drop; if it's missing, recompute quickly:
    if '__valid_email' not in df_enh.columns:
        df_enh['__valid_email'] = df_enh['email'].apply(is_valid_email)

    df_enh['lead_score'] = df_enh.apply(compute_lead_score, axis=1)

    # 4) add processed timestamp
    now_iso = datetime.utcnow().isoformat(timespec='seconds') + "Z"
    df_enh['processed_at'] = now_iso

    # 5) Save enhanced CSV
    enhanced_path = Path("output_enhanced.csv")
    df_enh.to_csv(enhanced_path, index=False)

    # 6) Create HubSpot-friendly import (Email, First Name, Last Name, Phone, Company)
    hubspot_cols = ['email', 'first_name_title', 'last_name_title', 'phone', 'company']
    hub_df = df_enh.rename(columns={
        'first_name_title': 'First Name',
        'last_name_title': 'Last Name',
        'email': 'Email',
        'phone': 'Phone',
        'company': 'Company'
    })[['Email', 'First Name', 'Last Name', 'Phone', 'Company']]
    hubspot_path = Path("hubspot_import.csv")
    hub_df.to_csv(hubspot_path, index=False)

    # 7) Log summary to enhancements.log
    log_lines = []
    log_lines.append(f"Enhancements run at: {now_iso}")
    log_lines.append(f"Enhanced rows: {len(df_enh)}")
    log_lines.append(f"Output enhanced file: {enhanced_path.name}")
    log_lines.append(f"HubSpot import file: {hubspot_path.name}")
    log_lines.append(f"Sample lead_score counts:")
    score_counts = df_enh['lead_score'].value_counts().sort_index()
    for sc, cnt in score_counts.items():
        log_lines.append(f"  score {sc}: {cnt}")
    Path("enhancements.log").write_text("\n".join(log_lines), encoding="utf-8")

    # 8) Print a short summary to console
    print("\n=== Enhancements Summary ===")
    print(f"Enhanced rows: {len(df_enh)}")
    print(f"Saved: {enhanced_path.name}, {hubspot_path.name}, enhancements.log")
    print("===========================\n")
# -----------------------
# CRM-grade Auto-Merge (append-only)
# Paste this entire block at the END of cleanup.py
# Outputs: merged_output.csv (auto-merged), manual_review.csv (for ambiguous groups), merge_log.txt
# -----------------------

import json
from collections import defaultdict, Counter

# helper: union-find (disjoint set) to group related indices
class DSU:
    def __init__(self):
        self.p = {}
    def find(self, a):
        if a not in self.p:
            self.p[a] = a
        if self.p[a] != a:
            self.p[a] = self.find(self.p[a])
        return self.p[a]
    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra == rb: return
        self.p[rb] = ra

# read required files (must exist from core pipeline)
out_path = Path("output.csv")
dupe_path = Path("duplicates_suggestions.csv")
if not out_path.exists():
    print("merged: output.csv not found, skipping merge.")
else:
    out_df = pd.read_csv(out_path, dtype=str, keep_default_na=False).reset_index()  # keep original index as 'index'
    # ensure 'index' column exists in duplicates_suggestions if generated earlier
    if not dupe_path.exists():
        print("duplicates_suggestions.csv not found — no fuzzy pairs. Nothing to merge.")
        # write trivial outputs: copy output.csv to merged_output.csv
        out_df.drop(columns=['index'], errors=True).to_csv("merged_output.csv", index=False)
        Path("merge_log.txt").write_text("No duplicates_suggestions.csv found; no merges performed.\n", encoding="utf-8")
    else:
        dupes = pd.read_csv(dupe_path, dtype=str, keep_default_na=False)
        # if empty, short-circuit
        if dupes.shape[0] == 0:
            out_df.drop(columns=['index'], errors=True).to_csv("merged_output.csv", index=False)
            Path("merge_log.txt").write_text("duplicates_suggestions.csv empty; no merges performed.\n", encoding="utf-8")
        else:
            # Build DSU groups from idx_a / idx_b (they refer to original index values)
            dsu = DSU()
            max_score_by_pair = {}
            phone_exact_pairs = set()
            for _, row in dupes.iterrows():
                try:
                    ia = int(row.get("idx_a", "") or -1)
                    ib = int(row.get("idx_b", "") or -1)
                except:
                    continue
                if ia < 0 or ib < 0: 
                    continue
                dsu.union(ia, ib)
                # track max score for the pair's linkage
                try:
                    score = int(row.get("score", "0") or 0)
                except:
                    score = 0
                max_score_by_pair[(ia, ib)] = score
                # phone exact detection (strong signal)
                if str(row.get("reason","")).lower().find("phone:exact") >= 0:
                    phone_exact_pairs.add((ia, ib))

            # gather groups as root -> members list
            groups = defaultdict(list)
            for orig_idx in out_df['index'].tolist():
                root = dsu.find(int(orig_idx)) if orig_idx in dsu.p else dsu.find(int(orig_idx))  # ensure registration
            # collect all indices mentioned in DSU or in duplicates file
            mentioned = set()
            for k in dsu.p.keys():
                mentioned.add(dsu.find(k))
                mentioned.add(k)
            # for each index in out_df that is in dsu.p (or same as any keys), group it
            for idx in out_df['index'].tolist():
                i = int(idx)
                if i in dsu.p:
                    groups[dsu.find(i)].append(i)

            # Remove groups with single member (not duplicates)
            groups = {root: members for root, members in groups.items() if len(members) > 1}

            # classify groups for auto-merge vs manual-review
            auto_groups = []
            manual_groups = []
            for root, members in groups.items():
                # compute max pair score inside the group
                max_score = 0
                phone_exact = False
                for i in members:
                    for j in members:
                        if i >= j: continue
                        s = max_score_by_pair.get((i,j), max_score_by_pair.get((j,i), 0))
                        max_score = max(max_score, int(s or 0))
                        if (i,j) in phone_exact_pairs or (j,i) in phone_exact_pairs:
                            phone_exact = True
                # Rules:
                # - if phone_exact -> auto merge
                # - elif max_score >= 90 -> auto merge
                # - elif 85 <= max_score < 90 -> manual review
                # - else -> manual review (conservative)
                if phone_exact or max_score >= 90:
                    auto_groups.append((root, members, max_score))
                else:
                    manual_groups.append((root, members, max_score))

            # function to choose best value from candidate rows for a column
            def choose_best_value(rows_subset, col):
                """
                Heuristics per column:
                - email: prefer valid corporate (not free email), else valid, else most common
                - phone: prefer non-empty E.164 longest / validated (if phonenumbers available)
                - name/company/country: most common non-empty; if tie choose the longest
                """
                values = [str(r.get(col,"") or "").strip() for r in rows_subset]
                values = [v for v in values if v != ""]
                if not values:
                    return ""
                # email special
                if col == "email":
                    # prefer corporate valid email
                    corporate_valid = [v for v in values if is_valid_email(v) and (v.split('@')[-1] not in FREE_EMAIL_DOMAINS)]
                    if corporate_valid:
                        # if several, pick the one that matches the most other emails (highest token similarity)
                        return Counter(corporate_valid).most_common(1)[0][0]
                    valid_emails = [v for v in values if is_valid_email(v)]
                    if valid_emails:
                        return Counter(valid_emails).most_common(1)[0][0]
                    return Counter(values).most_common(1)[0][0]
                if col == "phone":
                    # prefer exact validated E.164 (phonenumbers) or longer strings
                    candidates = []
                    for v in values:
                        if not v: continue
                        valid = False
                        if HAS_PHONENUM:
                            try:
                                pn = phonenumbers.parse(v, None)
                                valid = phonenumbers.is_valid_number(pn)
                            except Exception:
                                valid = False
                        candidates.append((v, valid, len(v)))
                    # prefer valid True, then longest length
                    candidates.sort(key=lambda x: (1 if x[1] else 0, x[2]), reverse=True)
                    return candidates[0][0]
                # default: prefer most common, then longest
                common = Counter(values).most_common()
                top_val, top_count = common[0]
                # check tie for count -> choose longest
                ties = [v for v,cnt in common if cnt == top_count]
                if len(ties) == 1:
                    return top_val
                return max(ties, key=len)

            # helper to fetch rows from out_df by original index
            idx_to_row = {int(r['index']): r for _, r in out_df.iterrows()}

            merged_rows = []
            manual_review_records = []
            merge_log_lines = []

            processed_indices = set()
            # Process auto-merge groups
            for root, members, max_score in auto_groups:
                rows = [idx_to_row[m] for m in members if m in idx_to_row]
                # choose merged values for each column
                merged = {}
                for col in ['name','email','phone','company','country']:
                    merged[col] = choose_best_value(rows, col)
                # recompute name parts
                fn, ln, init = parse_name(merged.get('name',''))
                merged['first_name'] = fn
                merged['last_name'] = ln
                merged['initials'] = init
                # keep meta: merged_from
                merged['merged_from'] = ",".join(map(str, sorted(members)))
                merged_rows.append(merged)
                processed_indices.update(members)
                merge_log_lines.append(f"AUTO_MERGED root={root} members={members} reason=max_score={max_score}")

            # Groups sent to manual review (no auto-merge)
            for root, members, max_score in manual_groups:
                rows = [idx_to_row[m] for m in members if m in idx_to_row]
                # build a manual-review record that contains all candidate values for quick review
                record = {
                    "group_root": root,
                    "members": ",".join(map(str,members)),
                    "max_score": max_score
                }
                # include candidates as JSON for quick look
                for col in ['name','email','phone','company','country']:
                    candidates = list({str(idx_to_row[m].get(col,"") or "") for m in members if m in idx_to_row})
                    record[f"{col}_candidates"] = json.dumps(candidates, ensure_ascii=False)
                manual_review_records.append(record)
                merge_log_lines.append(f"MANUAL_REVIEW root={root} members={members} reason=max_score={max_score}")

            # Rows that were not part of any group remain as-is
            remaining_rows = []
            for _, r in out_df.iterrows():
                orig_idx = int(r['index'])
                if orig_idx in processed_indices:
                    continue
                # if not in any group, keep original row (drop 'index' col)
                remaining_rows.append({
                    'name': r.get('name',''),
                    'first_name': r.get('first_name',''),
                    'last_name': r.get('last_name',''),
                    'initials': r.get('initials',''),
                    'email': r.get('email',''),
                    'email_domain': r.get('email_domain',''),
                    'is_corporate': r.get('is_corporate',''),
                    'phone': r.get('phone',''),
                    'company': r.get('company',''),
                    'country': r.get('country',''),
                    'merged_from': str(orig_idx)
                })

            # create final merged dataframe (auto-merged + remaining)
            merged_combined = []
            # include auto-merged rows
            for m in merged_rows:
                merged_combined.append({
                    'name': m.get('name',''),
                    'first_name': m.get('first_name',''),
                    'last_name': m.get('last_name',''),
                    'initials': m.get('initials',''),
                    'email': m.get('email',''),
                    'email_domain': m.get('email','').split('@')[-1] if m.get('email') else "",
                    'is_corporate': (m.get('email','').split('@')[-1] not in FREE_EMAIL_DOMAINS) if m.get('email') else False,
                    'phone': m.get('phone',''),
                    'company': m.get('company',''),
                    'country': m.get('country',''),
                    'merged_from': m.get('merged_from','')
                })
            # include unchanged rows
            merged_combined.extend(remaining_rows)

            merged_df = pd.DataFrame(merged_combined, columns=[
                'name','first_name','last_name','initials','email','email_domain','is_corporate',
                'phone','company','country','merged_from'
            ])
            # save merged output and manual review file
            merged_df.to_csv("merged_output.csv", index=False)
            pd.DataFrame(manual_review_records).to_csv("manual_review.csv", index=False)
            Path("merge_log.txt").write_text("\n".join(merge_log_lines), encoding="utf-8")

            # print quick summary
            print("\n=== Merge Summary ===")
            print(f"Auto-merged groups: {len(auto_groups)}")
            print(f"Groups sent to manual review: {len(manual_groups)}")
            print(f"Final rows after merge (merged_output.csv): {len(merged_df)}")
            print("=====================\n")
