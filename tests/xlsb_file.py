"""Writes a small binary Excel workbook (.xlsb), so that the tests need no client file and no Excel. Texts, numbers and dates only."""

import io
import struct
import zipfile
from datetime import date, datetime

_TYPES = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="bin" ContentType="application/vnd.ms-excel.sheet.binary.macroEnabled.main"/>'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>%s</Types>')
_RELS = '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">%s</Relationships>'
_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _record(number, body=b""):
    head = bytes([number]) if number < 128 else bytes([number & 0x7F | 0x80, number >> 7])
    size, length = len(body), b""
    while True:
        length += bytes([size & 0x7F | (0x80 if size > 127 else 0)])
        size >>= 7
        if not size:
            return head + length + body


def _wide(text):
    return struct.pack("<I", len(text.encode("utf-16-le")) // 2) + text.encode("utf-16-le")


def xlsb(**sheets):
    """The bytes of a binary workbook with these sheets, each a list of rows. ``hidden_…`` as a name makes a hidden sheet."""
    strings = {}

    def cell(c, value):
        if isinstance(value, (date, datetime)):
            day = (datetime(value.year, value.month, value.day) - datetime(1899, 12, 30)).days
            return _record(5, struct.pack("<IId", c, 1, day))
        if isinstance(value, bool):
            return _record(4, struct.pack("<IIB", c, 0, value))
        if isinstance(value, int) and abs(value) < 2 ** 29:                     # whole numbers are stored in four bytes
            return _record(2, struct.pack("<IIi", c, 0, value << 2 | 2))
        if isinstance(value, (int, float)):
            return _record(5, struct.pack("<IId", c, 0, float(value)))
        return _record(7, struct.pack("<III", c, 0, strings.setdefault(str(value), len(strings))))

    parts = {}
    for n, rows in enumerate(sheets.values(), 1):
        wide = max((len(r) for r in rows), default=1)
        body = _record(129) + _record(148, struct.pack("<IIII", 0, max(len(rows) - 1, 0), 0, wide - 1)) + _record(145)
        for r, row in enumerate(rows):
            body += _record(0, struct.pack("<IIH", r, 0, 300) + b"\0" * 3 + struct.pack("<I", 0)) + b"".join(cell(c, v) for c, v in enumerate(row) if v is not None)
        parts[f"xl/worksheets/sheet{n}.bin"] = body + _record(146) + _record(130)
    parts["xl/workbook.bin"] = _record(131) + _record(143) + b"".join(
        _record(156, struct.pack("<II", int(name.startswith("hidden_")), n) + _wide(f"rId{n}") + _wide(name.replace("_", " "))) for n, name in enumerate(sheets, 1)) + _record(144) + _record(132)
    parts["xl/sharedStrings.bin"] = _record(159, struct.pack("<II", len(strings), len(strings))) + b"".join(_record(19, b"\0" + _wide(s)) for s in strings) + _record(160)
    styles = b"".join(_record(47, struct.pack("<HHHHH", 0, number, 0, 0, 0) + b"\0" * 6) for number in (0, 14))      # plain, and a date
    parts["xl/styles.bin"] = _record(278) + _record(617, struct.pack("<I", 2)) + styles + _record(618) + _record(279)
    links = "".join(f'<Relationship Id="rId{n}" Type="{_OFFICE}/worksheet" Target="worksheets/sheet{n}.bin"/>' for n in range(1, len(sheets) + 1))
    links += f'<Relationship Id="rId{len(sheets) + 1}" Type="{_OFFICE}/sharedStrings" Target="sharedStrings.bin"/><Relationship Id="rId{len(sheets) + 2}" Type="{_OFFICE}/styles" Target="styles.bin"/>'
    kinds = "".join(f'<Override PartName="/xl/worksheets/sheet{n}.bin" ContentType="application/vnd.ms-excel.worksheet"/>' for n in range(1, len(sheets) + 1)) \
        + '<Override PartName="/xl/sharedStrings.bin" ContentType="application/vnd.ms-excel.sharedStrings"/><Override PartName="/xl/styles.bin" ContentType="application/vnd.ms-excel.styles"/>'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", _TYPES % kinds)
        package.writestr("_rels/.rels", _RELS % f'<Relationship Id="rId1" Type="{_OFFICE}/officeDocument" Target="xl/workbook.bin"/>')
        package.writestr("xl/_rels/workbook.bin.rels", _RELS % links)
        for name, body in parts.items():
            package.writestr(name, body)
    return out.getvalue()


# Four bank accounts of a made-up company. The books and the statements differ for two of them.
BANKS = [["Nirmala Industries Pvt Ltd"], ["Control chart of bank reconciliations as at 31 March 2026"], [],
         ["Sr No", "Bank Name", "Account No", "Account Type", "GL Code", "Balance as per Books", "Balance as per Bank Statement", "Statement Date", "Maturity Date"],
         [1, "State Bank of India", "32145500178", "Current", 110201, 1284500.5, 1310200.5, date(2026, 3, 31)],
         [2, "HDFC Bank", "50200012347781", "Cash credit", 110202, -845000, -845000, date(2026, 3, 31)],
         [3, "ICICI Bank", "000405512876", "Current", 110203, 412350.75, 398350.75, date(2026, 3, 31)],
         [4, "Axis Bank", "911020033445566", "Fixed deposit (6 months)", 110204, 2500000, 2500000, date(2026, 3, 31), date(2026, 7, 15)]]


def bank_accounts():
    return xlsb(Control_chart=BANKS)
