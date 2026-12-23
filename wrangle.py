#!/usr/bin/env python3
"""Clean, normalize and combine the Madison course-data CSVs into two tables.

Grades (PDGR) and section directory details (DIR) are written as two flat CSVs that
share the key (term_code, subject_code, course_number, section):

  - pdgr.csv: one row per section key, with grade counts and weighted average GPA.
  - dir.csv: one row per directory meeting/instructor row, in PDF order.

Usage:
    python wrangle.py --input-dir PATH [--pdgr-output pdgr.csv] [--dir-output dir.csv]
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

KEY = ["term_code", "subject_code", "course_number", "section"]

GRADE_COLUMNS = [
    "a", "ab", "b", "bc", "c", "d", "f",
    "s", "u", "cr", "n", "p", "i", "nw", "nr", "other",
]
LETTER_GRADE_WEIGHTS = {"a": 4.0, "ab": 3.5, "b": 3.0, "bc": 2.5, "c": 2.0, "d": 1.0, "f": 0.0}

DAY_MAP = {
    "M": "monday", "T": "tuesday", "W": "wednesday", "R": "thursday",
    "F": "friday", "S": "saturday", "X": "sunday",
}

PDGR_DESCRIPTIVE = ["academic_group_code", "subject_short_description", "course_name"]
PDGR_NUMERIC = ["grades_count"] + [f"{g}_count" for g in GRADE_COLUMNS]

DIR_COLUMNS = [
    "term_code", "academic_group_code", "subject_code", "subject", "session",
    "course_number", "component", "section", "offer", "start_time", "end_time",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "facility_id", "room", "online", "off_campus", "combined_enrollment",
    "total_enrollment", "employee_id", "instructor_role", "instructor_name",
]
PDGR_COLUMNS = ["term_code", "academic_group_code", "subject_code", "subject_short_description",
                "course_name", "course_number", "section", "grades_count", "ave_gpa"] + \
               [f"{g}_count" for g in GRADE_COLUMNS]

SUBJECT_PAREN_RE = re.compile(r"^(.*?)\s*\(\s*(\d+)\s*\)\s*$")


def read_raw(path: Path) -> tuple[list[str], pd.DataFrame]:
    """Read a CSV as raw strings without letting pandas mangle duplicate headers."""
    with path.open(newline="", encoding="utf-8-sig") as fh:
        raw_headers = next(csv.reader(fh))
    df = pd.read_csv(path, dtype=str, keep_default_na=False, header=None, skiprows=1)
    if len(df.columns) != len(raw_headers):
        raise ValueError(f"{path.name}: expected {len(raw_headers)} columns, got {len(df.columns)}")
    return raw_headers, df


def canonical_headers(raw: list[str]) -> tuple[str, list[str]]:
    """Return (report category, canonical column names) for a raw CSV header.

    Headers are mapped positionally because some terms have duplicate or renamed
    grade columns (e.g. two 'N' columns, or 'S/SD' and 'U/UD').
    """
    lower = [h.strip().lower() for h in raw]
    if "term code" in lower:
        # Positional mapping: 1032-PDGR.csv has two columns literally named 'N'
        # (the second is NW), and 1204-PDGR.csv uses 'S/SD' and 'U/UD'.
        if len(raw) != 28:
            raise ValueError(f"Unexpected PDGR column count: {len(raw)}")
        expected = ["term code", "academic group code", "subject short description",
                    "subject code", "subject abbreviation", "course name", "course number",
                    "section", "# grades", "ave gpa"]
        if lower[:10] != expected:
            raise ValueError(f"Unexpected PDGR leading headers: {raw[:10]}")
        return "PDGR", [
            "term_code", "academic_group_code", "subject_short_description",
            "subject_code", "subject_abbreviation", "course_name", "course_number",
            "section", "grades_count", "ave_gpa",
        ] + [f"percent_{g}" for g in GRADE_COLUMNS] + ["pdf_page_number", "tabula_row_idx"]

    if "term" in lower:
        mapping = {
            "term": "term_code",
            "academic_group_code": "academic_group_code",
            "acad group": "academic_group_code",
            "college": "academic_group_code",
            "subject": "subject_paren_subject_code",
            "subject_short_description": "subject_short_description",
            "sess": "session",
            "session": "session",
            "cat": "course_number",
            "category": "course_number",
            "comp": "component",
            "component": "component",
            "sect": "section",
            "section": "section",
            "offer": "offer",
            "time": "hyphen_separated_times",
            "start time": "start_time",
            "end time": "end_time",
            "facility_id": "facility_id_optional_space_room",
            "facil id": "facility_id_optional_space_room",
            "facility": "facility_id_optional_space_room",
            "comb_enrn": "combined_enrollment",
            "comb enrl": "combined_enrollment",
            "comb enrn": "combined_enrollment",
            "enrl_tot": "total_enrollment",
            "tot enrl": "total_enrollment",
            "enrl tot": "total_enrollment",
            "emplid": "employee_id",
            "instructor role/name": "instructor_last_name_comma_first_name",
            "instructor name": "instructor_name",
            "instructor role / name": "instructor_role_forward_slash_name",
            "pdf page number": "pdf_page_number",
            "pdf_page_number": "pdf_page_number",
            "tabula row index": "tabula_row_idx",
            "tabula_row_index": "tabula_row_idx",
        }
        for day_col, canonical in DAY_MAP.items():
            mapping[day_col.lower()] = canonical
        unknown = [h for h in lower if h not in mapping]
        if unknown:
            raise ValueError(f"Unexpected DIR headers in {raw}: {unknown}")
        return "DIR", [mapping[h] for h in lower]

    raise ValueError(f"Unrecognized report headers: {raw[:5]}")


def clean(df: pd.DataFrame, category: str) -> pd.DataFrame:
    """Tidy free text and normalize section codes."""
    text_cols = [c for c in [
        "course_name", "instructor_last_name_comma_first_name",
        "instructor_name", "instructor_role_forward_slash_name",
    ] if c in df.columns]
    for col in text_cols:
        df[col] = (df[col].str.replace(r"[\r\n]+", " ", regex=True)
                   .str.replace(r" {2,}", " ", regex=True).str.strip())
    if category == "PDGR":
        # Term 1032 lists lecture and discussion groups together, e.g. '001 305'
        # or '001 301 6'. Keep the leading lecture section.
        df["section"] = df["section"].str.strip().str.split(r"\s+").str[0]
    return df


def normalize(df: pd.DataFrame, category: str) -> pd.DataFrame:
    """Split composite fields into normalized columns and convert grade percentages."""
    # The last two columns are PDF provenance; rows are kept in PDF order after dropping them.
    df = df.drop(columns=["pdf_page_number", "tabula_row_idx"])

    if category == "PDGR":
        df = df.drop(columns=["subject_abbreviation"])
        df["ave_gpa"] = df["ave_gpa"].str.strip().replace({"***": "", "#Num!": ""})
        grades_count = pd.to_numeric(df["grades_count"], errors="raise")
        for g in GRADE_COLUMNS:
            raw = df[f"percent_{g}"].str.strip()
            # '.' means zero percent; '' means suppressed/missing (leave blank).
            pct = pd.to_numeric(raw.replace({".": "0", "": np.nan}), errors="raise")
            counts = np.floor((pct / 100.0) * grades_count + 0.5).astype("Int64")
            df[f"{g}_count"] = counts
        return df[PDGR_COLUMNS]

    # --- DIR ---
    # Parse 'SUBJECT NAME (123)' into subject_code + subject.
    parsed = df["subject_paren_subject_code"].str.extract(SUBJECT_PAREN_RE)
    df["subject_code"] = parsed[1].fillna("")
    if "subject_short_description" in df.columns:
        df["subject"] = df["subject_short_description"].str.strip()
    else:
        df["subject"] = parsed[0].fillna("").str.strip()

    if "hyphen_separated_times" in df.columns:
        times = df["hyphen_separated_times"].str.strip()
        parts = times.str.split("-", n=1, expand=True)
        df["start_time"] = parts[0].fillna("").str.strip().where(~times.isin(["", "-"]), "")
        df["end_time"] = (parts[1].fillna("").str.strip() if 1 in parts.columns else "")
        df["end_time"] = df["end_time"].where(~times.isin(["", "-"]), "")
    for col in ["start_time", "end_time"]:
        if col not in df.columns:
            df[col] = ""

    if "offer" not in df.columns:  # 1124-DIR (DirFormat2) has no offer column
        df["offer"] = ""

    for day_col in DAY_MAP.values():
        df[day_col] = (df[day_col].str.strip() != "").astype(int)

    facility = df["facility_id_optional_space_room"].str.strip()
    facility_id, room, online, off_campus = [], [], [], []
    for val in facility:
        low = val.lower()
        if low == "":
            facility_id.append(""); room.append(""); online.append(""); off_campus.append("")
        elif low.startswith("online"):
            facility_id.append(""); room.append(""); online.append(1); off_campus.append(0)
        elif low.startswith("off campu"):  # 'OFF CAMPUS' and truncated 'OFF CAMPU'
            facility_id.append(""); room.append(""); online.append(0); off_campus.append(1)
        else:
            # First 5 chars are the facility (4-digit building + optional letter),
            # remainder is the room. Works for '0140 1175' and '0087A0351'.
            facility_id.append(val[:5].strip()); room.append(val[5:].strip())
            online.append(0); off_campus.append(0)
    df["facility_id"] = facility_id
    df["room"] = room
    df["online"] = online
    df["off_campus"] = off_campus

    if "instructor_last_name_comma_first_name" in df.columns:
        raw = df["instructor_last_name_comma_first_name"].str.strip()
        split = raw.str.split(",", n=1, expand=True)
        first = split[1].fillna("").str.strip() if 1 in split.columns else ""
        last = split[0].fillna("").str.strip()
        flipped = (first + " " + last).str.strip()
        df["instructor_name"] = flipped.where(raw.str.contains(","), raw)
        df["instructor_name"] = df["instructor_name"].where(~raw.isin(["", ","]), "")

    if "instructor_role_forward_slash_name" in df.columns:
        raw = df["instructor_role_forward_slash_name"].str.strip()
        parts = raw.str.split("/", n=1, expand=True)
        valid = (~raw.isin(["", "/"])) & raw.str.contains("/")
        df["instructor_role"] = parts[0].fillna("").str.strip().where(valid, "")
        df["instructor_name"] = (parts[1].fillna("").str.strip() if 1 in parts.columns else "")
        df["instructor_name"] = df["instructor_name"].where(valid, "")
    else:
        df["instructor_role"] = ""
        if "instructor_name" in df.columns:  # 1124-DIR (DirFormat2)
            df["instructor_name"] = df["instructor_name"].str.strip()

    return df[DIR_COLUMNS]


def load_and_normalize(input_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Read all included CSVs, clean and normalize them, and concat per category."""
    files = sorted(p for p in input_dir.glob("*.csv") if "exclud" not in p.name.lower())
    if not files:
        raise FileNotFoundError(f"No included CSV files found in {input_dir}")

    dirs, pdgrs = [], []
    for path in files:
        raw_headers, df = read_raw(path)
        category, headers = canonical_headers(raw_headers)
        df.columns = headers
        df = clean(df, category)
        # Keep rows in PDF page/row order.
        order = np.lexsort((df["tabula_row_idx"].astype(int), df["pdf_page_number"].astype(int)))
        if not np.all(order == np.arange(len(df))):
            df = df.iloc[order].reset_index(drop=True)
        df = normalize(df, category)
        (dirs if category == "DIR" else pdgrs).append(df)

    stats = {
        "files": len(files),
        "dir_files": len(dirs),
        "pdgr_files": len(pdgrs),
        "dir_rows": sum(len(d) for d in dirs),
        "pdgr_rows": sum(len(d) for d in pdgrs),
    }
    return pd.concat(dirs, ignore_index=True), pd.concat(pdgrs, ignore_index=True), stats


def collapse_pdgr(df: pd.DataFrame) -> pd.DataFrame:
    """Make KEY unique by summing grade counts and recomputing the weighted GPA."""
    collapsed = (df[KEY + PDGR_DESCRIPTIVE].replace("", pd.NA)
                 .groupby(KEY, sort=False)[PDGR_DESCRIPTIVE].first().fillna(""))

    numeric = df[KEY + PDGR_NUMERIC].copy()
    for col in PDGR_NUMERIC:
        numeric[col] = pd.to_numeric(numeric[col].replace("", np.nan), errors="raise")
    sums = numeric.groupby(KEY, sort=False)[PDGR_NUMERIC].sum(min_count=1)
    for col in PDGR_NUMERIC:
        collapsed[col] = sums[col].astype("Int64")

    # Recompute average GPA from the combined letter-grade counts (A..F, 4.0 scale).
    weight = sum(w * collapsed[f"{g}_count"].fillna(0).astype(float)
                 for g, w in LETTER_GRADE_WEIGHTS.items())
    denom = sum(collapsed[f"{g}_count"].fillna(0).astype(float) for g in LETTER_GRADE_WEIGHTS)
    collapsed["ave_gpa"] = (weight / denom).where(denom > 0).round(3)

    return collapsed.reset_index()[PDGR_COLUMNS]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True,
                        help="Directory containing the source grade and directory CSVs")
    parser.add_argument("--pdgr-output", type=Path, default=Path("pdgr.csv"),
                        help="PDGR output (one row per section key)")
    parser.add_argument("--dir-output", type=Path, default=Path("dir.csv"),
                        help="DIR output (one row per DIR row, in PDF order)")
    args = parser.parse_args()

    dirs, pdgrs, stats = load_and_normalize(args.input_dir)
    sections = collapse_pdgr(pdgrs)
    sections.to_csv(args.pdgr_output, index=False)
    dirs.to_csv(args.dir_output, index=False)

    print(f"Processed {stats['files']} files ({stats['dir_files']} DIR, {stats['pdgr_files']} PDGR)")
    print(f"DIR rows: {stats['dir_rows']} -> {args.dir_output} ({len(dirs.columns)} columns)")
    print(f"PDGR rows: {stats['pdgr_rows']} -> {len(sections)} section keys -> {args.pdgr_output} "
          f"({len(sections.columns)} columns)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
