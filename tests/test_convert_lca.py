import csv

import openpyxl
import pyarrow.parquet as pq
import pytest

from ingest.convert_lca import BATCH, is_personal, main


def workbook(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    book.save(path)


def report(out, name):
    with open(out / name, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@pytest.mark.parametrize("col,personal", [
    ("EMPLOYER_POC_EMAIL", True), ("AGENT_ATTORNEY_LAST_NAME", True), ("EMPLOYER_PHONE", True),
    ("PREPARER_FIRST_NAME", True), ("EMPLOYER_NAME", False), ("AGENT_REPRESENTING_EMPLOYER", False),
    ("LAWFIRM_NAME_BUSINESS_NAME", False),
])
def test_personal_columns(col, personal):
    assert is_personal(col) is personal


def test_convert_keeps_text_and_drops_contacts(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    workbook(raw / "FY2024" / "lca_fy2024.xlsx", [
        ["CASE_NUMBER", "Case Status", "EMPLOYER_POC_EMAIL", "WORKSITE_POSTAL_CODE", "PW_WAGE_LEVEL"],
        ["I-1", "Certified", "a@example.com", "02139", None],
        [None] * 5,
        ["I-1", "Denied", "b@example.com", "10001", "II"],
    ])
    main(raw, out)
    table = pq.read_table(out / "parquet" / "lca_fy2024.parquet")
    assert table.column_names == ["CASE_NUMBER", "CASE_STATUS", "WORKSITE_POSTAL_CODE", "PW_WAGE_LEVEL"]
    assert table["WORKSITE_POSTAL_CODE"].to_pylist() == ["02139", "10001"]
    assert table["PW_WAGE_LEVEL"].to_pylist() == [None, "II"]
    row, = report(out, "files.csv")
    assert (row["rows"], row["personal_removed"], row["repeat_case_numbers"]) == ("2", "1", "1")
    assert "example.com" not in (out / "values.csv").read_text() + (out / "columns.csv").read_text()


def test_rows_survive_batch_boundaries(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    n = BATCH + 1
    (raw / "big.csv").write_text("CASE_NUMBER\n" + "".join(f"I-{i}\n" for i in range(n)))
    main(raw, out)
    assert pq.read_table(out / "parquet" / "big.parquet")["CASE_NUMBER"].to_pylist() == [f"I-{i}" for i in range(n)]


def test_only_selects_years(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    for year in ("FY2019", "FY2020"):
        workbook(raw / year / f"{year}.xlsx", [["CASE_NUMBER"], ["I-1"]])
    main(raw, out, ["fy2019"])
    assert [r["file"] for r in report(out, "files.csv")] == ["FY2019.xlsx"]


def test_refuses_to_write_into_raw(tmp_path):
    with pytest.raises(SystemExit):
        main(tmp_path, tmp_path / "converted")


def test_broken_file_is_reported_and_others_finish(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    workbook(raw / "good.xlsx", [["CASE_NUMBER"], ["I-1"]])
    (raw / "bad.xlsx").write_text("not a workbook")
    with pytest.raises(SystemExit, match="bad.xlsx"):
        main(raw, out)
    assert (out / "parquet" / "good.parquet").exists()
