"""Extract field labels from local OFLC record layout tables."""

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LayoutField:
    """An official field label and its location in the source PDF."""

    name: str
    page: int
    ordinal: int


def read_layout(path: Path) -> tuple[list[LayoutField], list[str]]:
    """Read ruled, two-logical-column FIELD NAME / DESCRIPTION tables.

    PDF extraction can split the field-name area into several physical cells.
    Report unexpected labels instead of silently normalizing them into matches.
    """
    import pdfplumber

    fields = []
    issues = []
    with pdfplumber.open(path) as document:
        for number, page in enumerate(document.pages, 1):
            found = False
            words = page.extract_words()
            for grid in page.find_tables():
                table = grid.extract()
                start = next(
                    (index for index, row in enumerate(table)
                     if "FIELD NAME" in " ".join(cell or "" for cell in row[:-1])),
                    None,
                )
                if start is None:
                    continue
                found = True
                for index, row in enumerate(table[start + 1:], start + 1):
                    names = "\n".join(cell.strip() for cell in row[:-1] if cell and cell.strip())
                    _, top, _, bottom = grid.rows[index].bbox
                    for name in names.splitlines():
                        # A long label can cross the PDF's drawn column boundary.
                        # Recover the token only when it begins in this field row.
                        label_cell = next(
                            cell for value, cell in zip(row[:-1], grid.rows[index].cells)
                            if value and name in value.splitlines() and cell is not None
                        )
                        full = {
                            word["text"] for word in words
                            if label_cell[0] <= word["x0"] < label_cell[2]
                            and top <= word["top"] < bottom and word["text"].startswith(name)
                        }
                        if len(full) == 1:
                            name = full.pop()
                        if re.fullmatch(r"[A-Z][A-Z0-9_/-]*", name):
                            fields.append(LayoutField(name, number, len(fields) + 1))
                        else:
                            issues.append(f"PDF page {number}: unparsed field label {name!r}")
            if not found and "FIELD NAME" in (page.extract_text() or ""):
                issues.append(f"PDF page {number}: field table could not be extracted")
    if not fields:
        raise ValueError(f"No field table extracted from {path.name}")
    return fields, issues
