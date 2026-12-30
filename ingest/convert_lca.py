"""Convert raw DOL LCA workbooks to Parquet and profile them, on your own machine.

    python -m ingest.convert_lca RAW_FOLDER OUT_FOLDER [--only FY2019 FY2024]

Reads every .xlsx and .csv under RAW_FOLDER, one row at a time, and never writes there.
OUT_FOLDER gets parquet/<file>.parquet (all text, personal contact columns removed),
files.csv, columns.csv and values.csv. Types and business rules belong in silver.
"""
import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path

import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq

BATCH = 20_000
# Contact details of people. Firm names and yes/no flags are kept.
PERSONAL = re.compile(r"POC|CONTACT|PREPARER|ATTORNEY|EMAIL|PHONE")
KEEP = re.compile(r"LAWFIRM|LAW_FIRM|REPRESENTING_EMPLOYER")
# Low-cardinality columns worth counting. Matches names with _1.._10 suffixes too.
COUNTED = re.compile(r"^(CASE_STATUS|STATUS|VISA_CLASS|(PW_|WAGE_)?(WAGE_)?UNIT(_OF_PAY)?|PW_WAGE_LEVEL|FULL_TIME_POSITION)(_\d+)?$")


def clean(name):
    return re.sub(r"\W+", "_", str(name or "").strip().upper()).strip("_")


def is_personal(col):
    return bool(PERSONAL.search(col)) and not KEEP.search(col)


def rows_of(path):
    if path.suffix.lower() == ".csv":
        with open(path, newline="", encoding="utf-8-sig", errors="replace") as f:
            yield from csv.reader(f)
        return
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    if len(book.sheetnames) > 1:
        print(f"  note: {len(book.sheetnames)} sheets, reading only '{book.sheetnames[0]}'")
    sheet = book[book.sheetnames[0]]
    sheet.reset_dimensions()  # some exports declare the wrong size
    yield from sheet.iter_rows(values_only=True)
    book.close()


def unique(names):
    seen, out = Counter(), []
    for i, n in enumerate(names):
        n = n or f"UNNAMED_{i + 1}"
        seen[n] += 1
        out.append(n if seen[n] == 1 else f"{n}__DUP{seen[n]}")
    return out


def process(path, out):
    rows = rows_of(path)
    cols = unique([clean(c) for c in next(rows)])
    kept = [(i, c) for i, c in enumerate(cols) if not is_personal(c)]
    schema = pa.schema([(c, pa.string()) for _, c in kept])
    case_col = next((i for i, c in enumerate(cols) if c in ("CASE_NUMBER", "CASE_NO")), None)
    counts = {c: Counter() for _, c in kept if COUNTED.match(c)}
    filled, cases, n, dup, batch = Counter(), set(), 0, 0, []

    target = out / "parquet" / f"{path.stem}.parquet"
    partial = target.with_suffix(".partial")
    with pq.ParquetWriter(partial, schema, compression="zstd") as writer:
        def flush():
            if batch:
                arrays = [pa.array(v, pa.string()) for v in zip(*batch)]
                writer.write_table(pa.Table.from_arrays(arrays, schema=schema))
                batch.clear()

        for row in rows:
            cells = [str(v).strip() if v is not None else "" for v in row]
            if not any(cells):
                continue
            cells += [""] * (len(cols) - len(cells))
            n += 1
            if case_col is not None:
                dup += cells[case_col] in cases
                cases.add(cells[case_col])
            for i, c in kept:
                if cells[i]:
                    filled[c] += 1
                if c in counts:
                    counts[c][cells[i] or "(blank)"] += 1
            batch.append([cells[i] or None for i, _ in kept])
            if len(batch) >= BATCH:
                flush()
                print(f"  {n:,} rows", end="\r")
        flush()
    partial.replace(target)
    dropped = [c for c in cols if is_personal(c)]
    print(f"  {n:,} rows, {len(kept)} columns kept, {len(dropped)} personal columns removed")
    return dict(name=path.name, rows=n, cols=cols, dropped=dropped, filled=filled,
                counts=counts, dup=dup if case_col is not None else "no case column")


def write(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def main(raw, out, only=()):
    raw, out = Path(raw).resolve(), Path(out).resolve()
    if out == raw or raw in out.parents:
        sys.exit("The output folder must be outside the raw folder.")
    files = sorted(p for p in raw.rglob("*")
                   if p.suffix.lower() in (".xlsx", ".csv") and not p.name.startswith("~$")
                   and (not only or any(o.lower() in str(p.relative_to(raw)).lower() for o in only)))
    if not files:
        sys.exit(f"No matching .xlsx or .csv files in {raw}")
    if len({p.stem.lower() for p in files}) < len(files):
        sys.exit("Two files share a name, so their outputs would collide. Convert them in separate runs.")
    (out / "parquet").mkdir(parents=True, exist_ok=True)
    done, failed = [], []
    for p in files:
        print(p.name)
        try:
            done.append(process(p, out))
        except Exception as e:  # keep going, report at the end
            failed.append(p.name)
            print(f"  FAILED: {type(e).__name__}: {e}")

    write(out / "files.csv", ["file", "rows", "columns", "personal_removed", "repeat_case_numbers"],
          [[d["name"], d["rows"], len(d["cols"]), len(d["dropped"]), d["dup"]] for d in done])
    every = sorted({c for d in done for c in d["cols"]})
    write(out / "columns.csv", ["column", "files_with_it", "removed"] + [d["name"] for d in done],
          [[c, sum(c in d["cols"] for d in done), "yes" if is_personal(c) else ""] +
           ["" if c not in d["cols"] else "removed" if is_personal(c)
            else f"{d['filled'][c] / max(d['rows'], 1):.1%} filled" for d in done] for c in every])
    write(out / "values.csv", ["file", "column", "value", "rows"],
          [[d["name"], c, v, k] for d in done for c, ctr in d["counts"].items()
           for v, k in ctr.most_common(30)])
    print(f"\n{len(done)} files done, {sum(d['rows'] for d in done):,} rows. Reports are in {out}")
    if failed:
        sys.exit("Failed: " + ", ".join(failed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Convert and profile raw DOL LCA files.")
    parser.add_argument("raw")
    parser.add_argument("out")
    parser.add_argument("--only", nargs="+", default=(), metavar="TEXT",
                        help="convert only files whose path contains one of these, such as FY2019")
    args = parser.parse_args()
    main(args.raw, args.out, args.only)
