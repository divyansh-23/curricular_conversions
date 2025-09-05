#!/usr/bin/env python3
"""
generate_course_jsons.py

Usage
-----
python generate_course_jsons.py \
  --dfw-csv "Courses_grades_DFW_numbers_instances.csv" \
  --freq-csv "CurricularAnalytics course frequencies.csv" \
  --out-dfw "dfw.json" \
  --out-freq "frequency.json" \
  [--years 2022 2023] [--su-mode both|s1|s2]

What it does
------------
1) DFW JSON
   - Reads the DFW CSV (columns include: Course, DFW %, DFW # student instances,
     total student course instances) and outputs a dict:
       { "<COURSE>": <dfw_rate_float_between_0_and_1>, ... }
   - If "DFW %" is present (e.g., "12.8%"), it's used directly (converted to a 0–1 float).
   - Otherwise, if both #DFW and total instances are present, it computes: dfw_rate = dfw_count / total.
   - Courses lacking any usable DFW information are skipped.

2) Frequency JSON
   - Reads the simple 4-column CSV with rows like:
        COURSE, FA_or_FA1, SP_or_SP1, SU
     (there is *no header* in the file).
   - Produces a dict with the shape:
        {
          "total terms": ["FA22","FA23","S122","S123","S222","S223","SP22","SP23"],
          "<COURSE>": ["SP22","S122", ...],
          ...
        }
   - Mapping logic for the term cells:
        * 'FA'  -> include both FA for all years provided by --years (e.g., FA22 & FA23)
        * 'FA1' -> include FA for just the *last* year in --years (by default, the latest)
        * 'SP'  -> include SP for all years
        * 'SP1' -> include SP for just the *last* year
        * 'SU'  -> include Summer session S1 and S2 for all years, i.e. S1YY and S2YY
                   (change with --su-mode to 's1' or 's2' to restrict)
     Notes:
        - The source CSV you provided uses “FA”, “FA1”, “SP”, “SP1”, “SU” (no header).
        - This script intentionally sets a deterministic, documented rule for “1” suffix:
          it means “offered in exactly one of the provided years” – we pick the *last year*
          from the --years list.

Assumptions
-----------
- Academic years are two-digit (e.g., 2022 -> '22').
- The frequency CSV has exactly 4 columns per row: [course, FA/FA1/blank, SP/SP1/blank, SU/blank].

Outputs
-------
- `--out-dfw`  : JSON like your sample `fake-dfw.json`
- `--out-freq` : JSON like your sample `fake-frequency.json`
"""

from __future__ import annotations
import argparse
import csv
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Iterable, Tuple, Optional

@dataclass
class Args:
    dfw_csv: Path
    freq_csv: Path
    out_dfw: Path
    out_freq: Path
    years: List[int]
    su_mode: str  # 'both' | 's1' | 's2'


def parse_args() -> Args:
    p = argparse.ArgumentParser(description="Generate DFW and Frequency JSONs from CSV inputs.")
    p.add_argument("--dfw-csv", type=Path, required=True, help="Path to 'Courses_grades_DFW_numbers_instances.csv'")
    p.add_argument("--freq-csv", type=Path, required=True, help="Path to 'CurricularAnalytics course frequencies.csv'")
    p.add_argument("--out-dfw", type=Path, required=True, help="Output path for dfw.json")
    p.add_argument("--out-freq", type=Path, required=True, help="Output path for frequency.json")
    p.add_argument("--years", type=int, nargs="+", default=[2022, 2023],
                   help="Academic years to include (e.g., 2022 2023). The last year is used for '*1' cells.")
    p.add_argument("--su-mode", choices=["both", "s1", "s2"], default="both",
                   help="How to expand 'SU' cells: include both sessions (S1 & S2), only S1, or only S2.")
    ns = p.parse_args()
    return Args(
        dfw_csv=ns.dfw_csv,
        freq_csv=ns.freq_csv,
        out_dfw=ns.out_dfw,
        out_freq=ns.out_freq,
        years=ns.years,
        su_mode=ns.su_mode,
    )


# -------------------- DFW JSON --------------------

def parse_percentage_to_fraction(s: str) -> Optional[float]:
    """Turn strings like '12.8%' into 0.128. Returns None if not parseable."""
    if s is None:
        return None
    s = str(s).strip()
    if not s:
        return None
    try:
        if s.endswith("%"):
            return float(s[:-1].strip()) / 100.0
        # Fallback if the source is already a plain number
        return float(s) / (100.0 if float(s) > 1.0 else 1.0)
    except Exception:
        return None


def load_dfw_csv_and_make_dict(dfw_csv: Path) -> Dict[str, float]:
    """
    Return {course: dfw_fraction} using either 'DFW %' or '#DFW / total' when % is missing.
    Skips courses where nothing can be computed.
    """
    out: Dict[str, float] = {}
    with dfw_csv.open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        # identify fuzzy column names (handle extra spaces/punctuation)
        headers = reader.fieldnames or []

        total_col = None
        dfw_percent_col = None
        dfw_count_col = None

        for h in headers:
            if not h:
                continue
            key = h.replace("\ufeff", "").strip().lower()
            if "dfw %" in key or "dfw%" in key:
                dfw_percent_col = h
            if "dfw # student instances" in key or ("# student" in key and "dfw" in key.lower()):
                dfw_count_col = h
            if "total" in key and "student" in key and "instances" in key:
                total_col = h

        # Required 'Course' column (handle potential BOM) 
        course_col = None
        for h in headers:
            if h and h.replace('\ufeff','').strip().lower() == 'course':
                course_col = h
                break
        if course_col is None:
            raise ValueError("Could not find 'Course' column in DFW CSV.")

        for row in reader:
            course = (row.get(course_col) or "").strip()
            if not course:
                continue

            # Try 'DFW %' first
            frac = parse_percentage_to_fraction(row.get(dfw_percent_col)) if dfw_percent_col else None

            # else compute from counts
            if frac is None and dfw_count_col and total_col:
                def to_float(x):
                    try:
                        return float(str(x).replace(",", "").strip())
                    except Exception:
                        return None
                num = to_float(row.get(dfw_count_col))
                den = to_float(row.get(total_col))
                if (num is not None) and (den is not None) and den > 0:
                    frac = num / den

            if frac is None:
                continue

            # Clamp to [0,1] and round a bit for stability
            frac = max(0.0, min(1.0, float(frac)))
            out[course] = round(frac, 6)

    return dict(sorted(out.items(), key=lambda kv: kv[0]))


# -------------------- Frequency JSON --------------------

def years_to_suffixes(years: Iterable[int]) -> List[str]:
    """Convert [2022, 2023] -> ['22','23']"""
    return [str(y)[-2:] for y in years]


def expand_cell_to_terms(cell: Optional[str], years: List[int], su_mode: str) -> List[str]:
    """Map one of {None, '', 'FA', 'FA1', 'SP', 'SP1', 'SU'} to a list of term codes."""
    if cell is None:
        return []
    cell = str(cell).strip().upper()
    if not cell:
        return []

    suffixes = years_to_suffixes(years)
    last_suffix = suffixes[-1]  # most recent year used for '*1'

    terms: List[str] = []

    def add_fa(all_years: bool):
        if all_years:
            terms.extend([f"FA{yy}" for yy in suffixes])
        else:
            terms.append(f"FA{last_suffix}")

    def add_sp(all_years: bool):
        if all_years:
            terms.extend([f"SP{yy}" for yy in suffixes])
        else:
            terms.append(f"SP{last_suffix}")

    def add_su():
        if su_mode == "s1":
            terms.extend([f"S1{yy}" for yy in suffixes])
        elif su_mode == "s2":
            terms.extend([f"S2{yy}" for yy in suffixes])
        else:  # both
            for yy in suffixes:
                terms.append(f"S1{yy}")
                terms.append(f"S2{yy}")

    if cell == "FA":
        add_fa(all_years=True)
    elif cell == "FA1":
        add_fa(all_years=False)
    elif cell == "SP":
        add_sp(all_years=True)
    elif cell == "SP1":
        add_sp(all_years=False)
    elif cell == "SU":
        add_su()

    # Deduplicate while preserving order
    seen = set()
    deduped = []
    for t in terms:
        if t not in seen:
            deduped.append(t)
            seen.add(t)
    return deduped


def load_frequency_csv_and_make_dict(freq_csv: Path, years: List[int], su_mode: str) -> Dict[str, List[str]]:
    """
    Read the 4-column frequency CSV (no header): COURSE, FA/FA1, SP/SP1, SU
    and produce the dict: {"total terms": [...], course: [terms], ...}
    """
    out: Dict[str, List[str]] = {}

    # canonical ordering for "total terms" like your example
    suffixes = years_to_suffixes(years)
    total_terms: List[str] = []
    # Match the sample order: FA, S1, S2, SP (per year buckets)
    total_terms.extend([f"FA{yy}" for yy in suffixes])
    total_terms.extend([f"S1{yy}" for yy in suffixes])
    total_terms.extend([f"S2{yy}" for yy in suffixes])
    total_terms.extend([f"SP{yy}" for yy in suffixes])
    out["total terms"] = total_terms

    with freq_csv.open("r", encoding="utf-8") as f:
        reader = csv.reader(f)
        for row in reader:
            if not row:
                continue
            row = (row + ["", "", "", ""])[:4]
            course = (row[0] or "").strip()
            if not course:
                continue
            fa_cell, sp_cell, su_cell = (row[1] or "").strip(), (row[2] or "").strip(), (row[3] or "").strip()

            terms: List[str] = []
            terms.extend(expand_cell_to_terms(fa_cell, years, su_mode))
            terms.extend(expand_cell_to_terms(sp_cell, years, su_mode))
            terms.extend(expand_cell_to_terms(su_cell, years, su_mode))

            seen = set()
            deduped = []
            for t in terms:
                if t not in seen:
                    deduped.append(t)
                    seen.add(t)

            out[course] = deduped

    ordered = {"total terms": out["total terms"]}
    for k in sorted(k for k in out.keys() if k != "total terms"):
        ordered[k] = out[k]
    return ordered


def main(a: Args) -> None:
    dfw_dict = load_dfw_csv_and_make_dict(a.dfw_csv)
    with a.out_dfw.open("w", encoding="utf-8") as f:
        json.dump(dfw_dict, f, ensure_ascii=False, indent=2)

    freq_dict = load_frequency_csv_and_make_dict(a.freq_csv, a.years, a.su_mode)
    with a.out_freq.open("w", encoding="utf-8") as f:
        json.dump(freq_dict, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main(parse_args())
