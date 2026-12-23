# Madison Courses Wrangler

Turns raw UW–Madison grade-report and course-directory CSVs into two clean,
ready-to-use tables: grade distributions by section, and section meeting/instructor
details.

Most of the source data was tabulated and cleaned by hand from UW-Madison grade and
course reports; a Java prototype established the cleaning rules, and this project
finishes the wrangling in Python with pandas, built with OpenCode and Big Pickle.

We deliberately keep the result as two plain CSV files rather than a relational
database so anyone can open them in a spreadsheet, load them with pandas, or import
them into a tool of their choice.

## Quick start

```bash
venv/bin/pip install -r requirements.txt
venv/bin/python wrangle.py --input-dir /path/to/reports
```

`--input-dir` is required and points to the directory containing the **raw** source
grade and course-directory CSVs. The tool writes:

- `pdgr.csv` — 562,240 rows, one per `(term_code, subject_code, course_number, section)`, with `grades_count`, `ave_gpa`, and counts for each grade category.
- `dir.csv` — 790,325 rows, one per section meeting/instructor row from the course directory, in PDF order.

Every CSV in `--input-dir` whose filename contains `exclud` (case-insensitive)
is skipped. Output paths can be changed with `--pdgr-output` and `--dir-output`
(run `wrangle.py --help` for details).

## Joining the two files

Both files share the key `(term_code, subject_code, course_number, section)`:

```python
import pandas as pd

pdgr = pd.read_csv("pdgr.csv", dtype=str)
directory = pd.read_csv("dir.csv", dtype=str)
both = pdgr.merge(directory, on=["term_code", "subject_code", "course_number", "section"], how="left")
```

Read with `dtype=str` so section codes keep their leading zeros (`001`, `02`, `000A`). `dir.csv` can have multiple rows per section — for example,
one row per co-instructor or meeting time — so a left join expands the section row
to match.

## What the tool does

1. **Reads every CSV as text** and maps its headers to a common schema. Key columns
   stay strings, preserving leading zeros and letter suffixes such as `000A`.
2. **Cleans free text** — replaces embedded newlines and extra spaces in course names
   and instructor names with single spaces.
3. **Normalizes grade reports (PDGR)** — converts grade percentages into counts
   rounded from `# Grades`, keeps blank percentages blank where grades were
   suppressed (`Ave GPA` = `***`), drops the abbreviated subject column, and
   normalizes `***` / `#Num!` GPAs to blank.
4. **Normalizes directory reports (DIR)** — splits `SUBJECT NAME (123)` into
   `subject_code` + `subject`, splits hyphenated times into `start_time` and
   `end_time`, splits facility codes into `facility_id` + `room` with `online` and
   `off_campus` flags, converts day columns (`M`–`X`/`N`) to 0/1 flags, and
   formats instructor names as `First Last` with an optional `instructor_role`.
5. **Collapses duplicate grade-report keys** — when a section appears more than once,
   sums `grades_count` and every `*_count`, recomputes `ave_gpa` as a weighted
   average of the combined A–F counts (4.0 scale), and keeps the first non-blank
   descriptive fields.
6. **Concatenates** each report type in PDF page/row order into its output file.

### Data details worth knowing

- **Headers vary across terms.** Column names are matched positionally against each
  file's actual header, which handles the duplicate `N` header in `1032-PDGR.csv`
  (the second is `NW`) and `S/SD` / `U/UD` in `1204-PDGR.csv`.
- **Term 1032 section detail.** `1032-PDGR.csv` is the only report whose `Section`
  contains multiple numbers (e.g. `001 305`, `001 301 6`): the leading number is the
  lecture section and the rest identify discussion groups. The leading section is
  kept and the grade distributions of its discussion groups are summed.
- **Facilities.** A facility is its first five characters (four-digit building code
  plus optional letter, e.g. `0087A`) and the rest is the room; `ONLINE` and
  `OFF CAMPUS` set the `online` / `off_campus` flags with empty facility and room.
- **Crosslisting.** A single course section can be listed under more than one
  subject code, so the same meeting and instructor appear on multiple rows in
  `dir.csv` and the grade distribution may be split or repeated across
  subject codes in `pdgr.csv`. When analyzing a crosslisted course, group by
  `(term_code, course_number, section)` — or by matching meeting details in
  `dir.csv` — to see all of its subject codes together.

## Requirements

Python 3.10+ and pandas 2.0+ (`requirements.txt`).

*This project is unaffiliated with UW–Madison* 
