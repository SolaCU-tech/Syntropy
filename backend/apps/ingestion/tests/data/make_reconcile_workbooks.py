"""Write the small workbooks the reconciliation tests use (ADR-34).

Run from ``backend/`` with ``python -m apps.ingestion.tests.data.make_reconcile_workbooks``.
Needs LibreOffice (``soffice``) to save the formulas' results, as a spreadsheet program
would; CI only reads the committed files.

* ``opening_stock.xlsx``: products with an opening stock, units sold and stock on hand
  (opening - sold), and their sales. The stock count is taken before the sales.
* ``stale_total.xlsx``: sales with a line total formula; one row's saved result is stale
  (the file says 999, the formula gives 2 x 500), as when a value was pasted over.
"""

import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from openpyxl import Workbook

HERE = Path(__file__).resolve().parent


def _saved(path: Path) -> None:
    out = Path(tempfile.mkdtemp())
    subprocess.run(  # noqa: S603 - a fixed LibreOffice command
        [  # noqa: S607
            shutil.which("soffice") or "soffice",
            "--headless",
            "--calc",
            "--convert-to",
            "xlsx",
            "--outdir",
            str(out),
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=300,
    )
    shutil.copy(out / path.name, path)


def opening_stock() -> None:
    wb = Workbook()
    p = wb.active
    p.title = "Products"
    p.append(["Code", "Product", "Opening_Stock", "Units_Sold", "Stock_On_Hand"])
    for i, (name, opening) in enumerate([("Rice 5kg", 40), ("Beans 2kg", 25), ("Oil 1L", 30)], 2):
        p.append(
            [f"P-{i - 1:02d}", name, opening, f"=SUMIF(Sales!B:B,A{i},Sales!C:C)", f"=C{i}-D{i}"]
        )
    s = wb.create_sheet("Sales")
    s.append(["Sale_ID", "Code", "Qty"])
    for n, (code, qty) in enumerate(
        [("P-01", 3), ("P-02", 2), ("P-01", 5), ("P-03", 1), ("P-02", 4), ("P-01", 2)], 1
    ):
        s.append([f"S-{n:03d}", code, qty])
    path = HERE / "opening_stock.xlsx"
    wb.save(path)
    _saved(path)


def stale_total() -> None:
    wb = Workbook()
    s = wb.active
    s.title = "Sales"
    s.append(["Sale_ID", "Item", "Qty", "Price", "Line_Total"])
    rows = [("Bread", 2, 500), ("Milk", 1, 800), ("Eggs", 3, 150), ("Sugar", 2, 700)]
    for n, (item, qty, price) in enumerate(rows, 2):
        s.append([f"S-{n - 1:03d}", item, qty, price, f"=C{n}*D{n}"])
    path = HERE / "stale_total.xlsx"
    wb.save(path)
    _saved(path)
    # Make row 2's saved result stale: 999 instead of 1000.
    tmp = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                text = data.decode()
                text, n = re.subn(
                    r'(<c r="E2"[^>]*><f[^>]*>[^<]*</f><v>)1000(</v>)', r"\g<1>999\g<2>", text
                )
                assert n == 1, "E2's saved result wasn't found"
                data = text.encode()
            dst.writestr(item, data)
    tmp.replace(path)


if __name__ == "__main__":
    opening_stock()
    stale_total()
