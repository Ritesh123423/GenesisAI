"""Hold-out assignments for the final measurement. Written by the independent examiner.

DO NOT READ THIS FILE WHILE BUILDING THE ASSISTANT. It is only to be run by the evaluator.
"""

from __future__ import annotations

import csv
import random
import zipfile
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from tests.blind.case import Case, Figure, Flag, Key

BOLD = Font(bold=True)
STAMP = datetime(2026, 12, 1, 9, 0, 0)


# ---------------------------------------------------------------- writing files

def _r(x, places=2) -> float:
    return float(Decimal(repr(x)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def _lakh(n: float, places: int = 0) -> str:
    """12,34,567.00 style."""
    whole, _, dec = f"{n:.{places}f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    out = ",".join(parts + [tail])
    return out + ("." + dec if dec else "")


def _dt(d: date) -> datetime:
    return datetime(d.year, d.month, d.day)


def _put(ws, rows, start=1, bold=()):
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            if v is None:
                continue
            c = ws.cell(row=start + i, column=1 + j, value=_dt(v) if type(v) is date else v)
            if type(v) is date:
                c.number_format = "dd-mm-yyyy"
            if start + i in bold:
                c.font = BOLD
    return start + len(rows)


def _widths(ws, *ws_widths):
    for i, w in enumerate(ws_widths):
        ws.column_dimensions[chr(65 + i)].width = w


def _save(wb: Workbook, path: Path):
    wb.properties.creator = "Accounts"
    wb.properties.created = wb.properties.modified = STAMP
    wb.save(path)


def _docx(path: Path, blocks: list):
    """blocks: a string is a paragraph ('# ' starts a heading), a list of lists is a table."""
    body = []

    def para(text, bold=False, size=22):
        rp = f"<w:rPr>{'<w:b/>' if bold else ''}<w:sz w:val=\"{size}\"/></w:rPr>"
        return f"<w:p><w:pPr><w:spacing w:after=\"120\"/></w:pPr><w:r>{rp}<w:t xml:space=\"preserve\">{escape(text)}</w:t></w:r></w:p>"

    for b in blocks:
        if isinstance(b, str):
            body.append(para(b[2:], True, 28) if b.startswith("# ") else para(b))
            continue
        border = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="auto"/>'
                         for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
        grid = "".join('<w:gridCol w:w="2200"/>' for _ in b[0])
        rows = "".join("<w:tr>" + "".join(
            f'<w:tc><w:tcPr><w:tcW w:w="2200" w:type="dxa"/></w:tcPr>{para(str(c), i == 0)}</w:tc>' for c in r) + "</w:tr>"
            for i, r in enumerate(b))
        body.append(f'<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/><w:tblBorders>{border}</w:tblBorders></w:tblPr>'
                    f"<w:tblGrid>{grid}</w:tblGrid>{rows}</w:tbl>")
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
           + "".join(body) + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr></w:body></w:document>')
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
             'wordprocessingml.document.main+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            'officeDocument" Target="word/document.xml"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in (("[Content_Types].xml", types), ("_rels/.rels", rels), ("word/document.xml", doc)):
            z.writestr(zipfile.ZipInfo(name, (2026, 12, 1, 9, 0, 0)), text)


def _pdf(path: Path, lines: list[str]):
    """One A4 page of real text."""
    def esc(s):
        return s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")

    ops = ["BT", "/F1 10 Tf", "15 TL", "50 790 Td"]
    for line in lines:
        if line.startswith("# "):
            ops += ["/F2 13 Tf", f"({esc(line[2:])}) Tj", "T*", "/F1 10 Tf"]
        else:
            ops += [f"({esc(line)}) Tj", "T*"]
    stream = "\n".join(ops + ["ET"]).encode("latin-1")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(bytes(out))


def _csv(path: Path, rows: list[list]):
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)


def _days(a: date, b: date) -> list[date]:
    return [a + timedelta(d) for d in range((b - a).days + 1)]


def _gap(topic: str, near: int) -> str:
    """A regex for: the reply says, close to ``topic``, that something is not there or could not be checked."""
    gap = (r"(?:\bnot|n't|n\u2019t)\s+(?:\w+\s+){0,3}?(?:available|provided?|included?|given|give|found|find|supplied|shared|shown?|recorded|known|"
           r"disclosed?|quantified|stated?|reflected|determined?|furnished|received|mention(?:ed)?|computed|calculated?|verif\w+|check(?:ed)?|test(?:ed)?|"
           r"cover(?:ed)?|possible|attached|contain\w*|appear|there|have|list(?:ed)?|present|in the|part of)|missing|\babsent|without|\black\w*|cannot|"
           r"can't|can\u2019t|could not|couldn't|unable|unverif\w+|untested|unknown|pending|\bno (?:\w+ ){0,2}?(?:information|details?|figures?|records?|data|"
           r"entry|entries|navs?|prices?|history|rates?|statements?|evidence|amount|interest)\b|to be (?:confirmed|obtained|added|provided|ascertained)|"
           r"\bobtain|\bconfirm|(?:please|kindly) (?:provide|share|send|give|get)|bank statement|exclud\w+")
    return rf"(?i)(?:{topic}[\s\S]{{0,{near}}}?(?:{gap}))|(?:(?:{gap})[\s\S]{{0,{near}}}?{topic})|before (?:any |adding )?{topic}"


# ---------------------------------------------------------------- 1

def _scrap(rng: random.Random, folder: Path) -> Key:
    parties = [("Malwa Metal Traders", "MMT/26-27/"), ("Shree Balaji Scrap Co", "SBS-"), ("Deccan Ferrous LLP", "DF/N/"),
               ("Om Sai Recyclers", "OSR26"), ("Kaveri Scrap Suppliers", "KSS/")]
    grades = {"HMS-1": 34500, "HMS-2": 32800, "Turning & boring": 29600, "Sheet cutting": 33900}
    trucks = [f"{s} {rng.randint(10, 48)} {a}{b} {rng.randint(1000, 9899)}" for s, a, b in
              [("MH", "G", "T"), ("MH", "B", "Z"), ("GJ", "T", "X"), ("KA", "C", "D"), ("MH", "Q", "R"), ("MP", "H", "G"),
               ("GJ", "W", "V"), ("KA", "A", "B"), ("MH", "C", "P"), ("MH", "E", "K"), ("MP", "K", "D"), ("GJ", "J", "N")]]
    tare0 = {t: rng.randrange(8200, 11600, 10) for t in trucks}
    counters = {p: rng.randint(210, 780) for p, _ in parties}
    n = 44
    days = [d for d in _days(date(2026, 11, 1), date(2026, 11, 30)) if d.weekday() != 6]
    when = sorted(rng.choice(days) for _ in range(n))
    special = rng.sample(range(n), 6)
    heavy, badnet = set(special[:4]), set(special[4:])
    used, rows, slip = set(), [], rng.randint(20310, 20890)
    for i, d in enumerate(when):
        truck = rng.choice([t for t in trucks if (t, d) not in used])
        used.add((truck, d))
        party, prefix = rng.choice(parties)
        counters[party] += rng.randint(1, 4)
        tare = tare0[truck] + rng.choice([-20, -10, 0, 10, 20])
        net = rng.randrange(14200, 24600, 10)
        printed = net
        if i in badnet:
            printed = net + rng.randrange(400, 1000, 10)
            billed = printed / 1000
        elif i in heavy:
            billed = round(net * (1 + rng.uniform(0.016, 0.055)) / 1000, 3)
        else:
            billed = round(net * (1 + rng.choice([0, 0, rng.uniform(-0.002, 0), rng.uniform(0.0005, 0.004)])) / 1000, 3)
        grade = rng.choice(list(grades))
        rate = grades[grade] + rng.choice([-300, -150, 0, 0, 150, 300])
        slip += rng.randint(1, 3)
        rows.append(dict(i=i, slip=f"WS-{slip}", d=d, truck=truck, party=party, bill=f"{prefix}{counters[party]:04d}",
                         gross=net + tare, tare=tare, net=net, printed=printed, billed=billed, grade=grade, rate=rate))

    wb = Workbook()
    ws = wb.active
    ws.title = "Nov-26"
    _put(ws, [["Trimurti Castings Pvt Ltd, Kolhapur"], ["Weighbridge register - inward scrap - November 2026"], [],
              ["Slip No", "Date", "Vehicle No", "Party", "Party bill", "Gross (Kg)", "Tare (Kg)", "Net (Kg)"]], bold=(1, 4))
    r = 5
    for x in rows:
        textual = rng.random() < 0.3
        g = f"{x['gross']:,}" if textual else x["gross"]
        r = _put(ws, [[x["slip"], x["d"], x["truck"], x["party"], x["bill"], g, x["tare"], x["printed"]]], r)
    r = _put(ws, [["Total", None, None, None, None, None, None, sum(x["printed"] for x in rows)]], r, bold=(r,))
    _put(ws, [["Net = gross less tare. Purchase terms for scrap: we pay for the net weight at our own weighbridge."],
              ["If the billed quantity is above our net weight by up to 0.5% it is accepted as it is. If it is above by more than "
               "0.5%, the whole excess over our net weight is deducted at the bill rate."]], r + 1)
    _widths(ws, 12, 12, 17, 26, 18, 12, 11, 11)
    _save(wb, folder / "Weighbridge register Nov 26.xlsx")

    wb = Workbook()
    ws = wb.active
    ws.title = "Bills"
    _put(ws, [["Scrap purchase bills booked - Nov 2026"],
              ["Sr", "Supplier", "Inv No.", "Inv Dt", "Lorry", "Grade", "Qty MT", "Rate per MT", "Basic value"]], bold=(1, 2))
    by_party = sorted(rows, key=lambda x: (x["party"], x["i"]))
    r = 3
    for k, x in enumerate(by_party, 1):
        r = _put(ws, [[k, x["party"], x["bill"], x["d"].strftime("%d.%m.%Y"), x["truck"].replace(" ", ""), x["grade"],
                       x["billed"], x["rate"], _r(x["billed"] * x["rate"])]], r)
    _put(ws, [[None, "TOTAL", None, None, None, None, _r(sum(x["billed"] for x in rows), 3), None,
               _r(sum(_r(x["billed"] * x["rate"]) for x in rows))]], r, bold=(r,))
    _widths(ws, 5, 26, 18, 12, 14, 17, 10, 12, 15)
    _save(wb, folder / "Scrap bills Nov.xlsx")

    bad = [x for x in rows if x["i"] in heavy | badnet]
    within = [x for x in rows if x["i"] not in heavy | badnet and x["billed"] * 1000 > x["net"] + 5]
    fine = [x for x in rows if x["i"] not in heavy | badnet and x not in within]
    return Key(
        figures=[Figure("Excess quantity billed (MT)", _r(sum(x["billed"] - x["net"] / 1000 for x in bad), 3), 0.006),
                 Figure("Amount to hold back (Rs)", _r(sum((x["billed"] - x["net"] / 1000) * x["rate"] for x in bad)), 5)],
        flags=[Flag([x["bill"], x["slip"]],
                    "net weight on the slip is not gross less tare, and the bill follows the wrong net" if x["i"] in badnet
                    else "billed quantity is above the weighbridge net weight by more than the allowance") for x in bad],
        clean=[x["bill"] for x in rng.sample(within, min(4, len(within))) + rng.sample(fine, 3)])


# ---------------------------------------------------------------- 2

def _pharmacy(rng: random.Random, folder: Path) -> Key:
    price = {"Inj Ceftriaxone 1g": 48, "Tab Paracetamol 650": 1.9, "Inj Pantoprazole 40mg": 41, "IV Metronidazole 100ml": 23, "Inj Heparin 5000IU": 138,
             "Tab Amlodipine 5mg": 2.6, "Inj Ondansetron 4mg": 12.5, "Syp Lactulose 100ml": 96, "Inj Meropenem 1g": 410, "Tab Metformin 500": 1.7,
             "Inj Tramadol 50mg": 16, "Inj Adrenaline 1ml": 14, "Tab Atorvastatin 10": 5.4, "Inj Dexamethasone 2ml": 9.5, "Neb Salbutamol 2.5ml": 11,
             "Inj Furosemide 20mg": 7.8, "Tab Azithromycin 500": 21, "Inj Amikacin 500mg": 62, "Oint Mupirocin 5g": 104, "Inj Atropine 1ml": 6.5}
    drugs = list(price)
    wards = ["ICU", "Male Medical", "Female Medical", "Casualty", "Maternity", "OT Complex", "Paediatrics"]
    seen, batches = set(), []

    def batch_no():
        while True:
            b = "".join(rng.choice("ABCDEFGHKMNPRT") for _ in range(2)) + f"{rng.randint(10000, 99999)}"
            if b not in seen:
                seen.add(b)
                return b

    # (year, month) of expiry: the first nine lapse around the quarter, the rest are long dated
    lapsing = [(2026, 5), (2026, 6), (2026, 6), (2026, 7), (2026, 7), (2026, 7), (2026, 8), (2026, 8), (2026, 8)]
    longdated = [divmod(2026 * 12 + 11 + rng.randint(0, 26), 12) for _ in range(29)]
    names = drugs * 2
    rng.shuffle(names)
    for k, (y, m) in enumerate(lapsing + [(a, b + 1) for a, b in longdated]):
        batches.append(dict(no=batch_no(), drug=names[k], y=y, m=m, cost=_r(price[names[k]] * rng.uniform(0.95, 1.06), 2), stock=rng.randint(20, 900)))

    def last_day(b):
        return date(b["y"] + b["m"] // 12, b["m"] % 12 + 1, 1) - timedelta(1)

    early = batches[:9]
    left = {0, 2, 4, 7}                                          # expired batches still on the shelf
    for k, b in enumerate(early):
        b["stock"] = rng.randint(35, 260) if k in left else 0
    issues = []
    for k, off in ((1, (4, 30)), (2, (3, 40)), (3, (2, 25)), (5, (5, 50)), (6, (1, 1)), (8, (6, 28))):
        d = last_day(early[k]) + timedelta(rng.randint(*off))
        issues.append(dict(d=max(d, date(2026, 7, 1)), b=early[k], late=True))
    near = []
    for k in (3, 4, 5, 6, 7, 8):                                 # used in the expiry month: allowed
        d = last_day(early[k]) - timedelta(rng.choice([0, 0, 1, 2, 4, 9]))
        near.append(dict(d=d, b=early[k], late=False, near=True))
    issues += near
    while len(issues) < 92:
        b = rng.choice(batches[9:])
        issues.append(dict(d=date(2026, 7, 1) + timedelta(rng.randint(0, 91)), b=b, late=False))
    rng.shuffle(issues)
    issues.sort(key=lambda x: x["d"])
    slip = rng.randint(61200, 61800)
    for x in issues:
        slip += rng.randint(1, 5)
        x.update(slip=f"IND-{slip}", ward=rng.choice(wards), qty=rng.choice([2, 5, 6, 10, 12, 15, 20, 24, 30, 40]))

    wb = Workbook()
    ws = wb.active
    ws.title = "Batch master"
    _put(ws, [["Sanjeevani Multispeciality Hospital - Central Pharmacy"], [None, "Batch master with closing stock"], [],
              ["Expiry is recorded as month and year. A batch may be used up to the last day of its expiry month."], [],
              ["Batch No.", "Item description", "Exp.", "Unit cost (Rs)", "Stock on hand 30.09.2026 (units)"]], bold=(1, 6))
    order = batches[:]
    rng.shuffle(order)
    r = 7
    for b in order:
        r = _put(ws, [[b["no"], b["drug"], None, b["cost"], f"{b['stock']} " if rng.random() < 0.2 else b["stock"]]], r)
        c = ws.cell(row=r - 1, column=3)
        if rng.random() < 0.35:
            c.value, c.number_format = datetime(b["y"], b["m"], 1), "mmm-yy"
        else:
            c.value = f"{b['m']:02d}/{b['y']}"
    _widths(ws, 13, 28, 11, 14, 30)
    _save(wb, folder / "batch_master.xlsx")

    out = [["Central Pharmacy - ward issues 01-07-2026 to 30-09-2026"], [], ["Indent", "Issued on", "Ward", "Medicine", "Batch", "Units"]]
    month = 7
    for x in issues:
        if x["d"].month != month:
            out.append([])
            month = x["d"].month
        out.append([x["slip"], x["d"].strftime("%d-%m-%Y"), x["ward"], x["b"]["drug"], x["b"]["no"], x["qty"]])
    _csv(folder / "ward_issues_Jul_Sep.csv", out)

    late = [x for x in issues if x["late"]]
    shelf = [early[k] for k in sorted(left)]
    return Key(
        figures=[Figure("Units issued after expiry", sum(x["qty"] for x in late), 0.5),
                 Figure("Cost of expired stock on hand at 30 Sep 2026 (Rs)", _r(sum(b["stock"] * b["cost"] for b in shelf)), 1)],
        flags=[Flag([x["slip"]], f"issued on {x['d']:%d-%m-%Y}, after batch {x['b']['no']} expired") for x in late]
        + [Flag([b["no"]], "expired batch still in stock at the quarter end") for b in shelf],
        clean=[x["slip"] for x in near] + [b["no"] for b in rng.sample([b for b in batches[9:]], 2)])


# ---------------------------------------------------------------- 3

def _meals(rng: random.Random, folder: Path) -> Key:
    schools = [("VDP", "Vidya Deep Primary School, Wagholi", "Primary", 6.78), ("SNP", "Saraswati Nagar Primary School", "Primary", 6.78),
               ("JMU", "Jijamata Upper Primary School", "Upper primary", 10.17), ("ASP", "Adarsh Shala, Lohegaon", "Primary", 6.78),
               ("GKU", "Gokhale Upper Primary School", "Upper primary", 10.17)]
    enrolled = {c: rng.randint(150, 390) for c, *_ in schools}
    days = [d for d in _days(date(2026, 10, 1), date(2026, 10, 30)) if d.weekday() < 5]
    holiday = {date(2026, 10, 2): "Gandhi Jayanti", date(2026, 10, 20): "Dussehra"}
    open_days = [d for d in days if d not in holiday]
    local_school = rng.choice([s[0] for s in schools])
    local_day = rng.choice(open_days[4:-3])
    present = {}
    for d in open_days:
        for c, *_ in schools:
            if (c, d) != (local_school, local_day):
                present[c, d] = round(enrolled[c] * rng.uniform(0.76, 0.93))
    claims = {k: v if rng.random() < 0.6 else v - rng.randint(1, 7) for k, v in present.items()}
    over = []
    while len(over) < 5:
        k = rng.choice(sorted(present))
        if k not in over and k[1] != open_days[0]:
            over.append(k)
            claims[k] = min(enrolled[k[0]], present[k] + rng.randint(14, 55))
    closed = [(local_school, local_day), (rng.choice([s[0] for s in schools]), date(2026, 10, 20))]
    for c, d in closed:
        claims[c, d] = round(enrolled[c] * rng.uniform(0.78, 0.9))

    rate = {c: x for c, _, _, x in schools}
    pos = {s[0]: i for i, s in enumerate(schools)}
    ordered = sorted(claims, key=lambda k: (k[1], pos[k[0]]))
    start = rng.randint(3100, 3900)
    ref = {k: f"AK/{start + i}" for i, k in enumerate(ordered)}

    wb = Workbook()
    ws = wb.active
    ws.title = "Kitchen claim Oct"
    _put(ws, [["Annapurna Kitchens - claim for cooked meals, October 2026"], ["To: Sahyog Education Trust"], [],
              ["Claim ref", "Date", "School", "Meals", "Rate", "Amount"]], bold=(1, 4))
    r = 5
    for k in ordered:
        r = _put(ws, [[ref[k], k[1], k[0], claims[k], rate[k[0]], _r(claims[k] * rate[k[0]])]], r)
    _put(ws, [["Total claimed", None, None, sum(claims.values()), None, _r(sum(_r(claims[k] * rate[k[0]]) for k in ordered))]], r, bold=(r,))
    _widths(ws, 14, 12, 9, 9, 8, 12)

    ws = wb.create_sheet("Attendance")
    _put(ws, [["Children present (from the school registers sent by headmasters)"], ["Day"] + [s[0] for s in schools]], bold=(2,))
    r = 3
    for d in days:
        vals = [holiday.get(d) or present.get((c, d), "Closed - polling station") for c, *_ in schools]
        r = _put(ws, [[d.strftime("%a %d %b %Y")] + vals], r)
    _widths(ws, 18, 14, 14, 14, 14, 14)

    ws = wb.create_sheet("Schools")
    _put(ws, [["Code", "School", "Level", "Children on roll", "Rate per meal (Rs)"]]
         + [[c, n, lvl, enrolled[c], x] for c, n, lvl, x in schools], bold=(1,))
    _put(ws, [["The kitchen is paid per meal for children present on the day. Nothing is payable for a day on which the school is closed."]], 8)
    _widths(ws, 8, 38, 15, 16, 18)
    _save(wb, folder / "Meal programme Oct 2026.xlsx")

    bad = over + closed
    extra = {k: claims[k] - present.get(k, 0) for k in bad}
    exact = [k for k in ordered if k not in bad and claims[k] == present[k]]
    return Key(
        figures=[Figure("Meals claimed in excess", sum(extra.values()), 0.5),
                 Figure("Amount claimed in excess (Rs)", _r(sum(extra[k] * rate[k[0]] for k in bad)), 1)],
        flags=[Flag([ref[k]], "claimed for a day the school was closed" if k in closed else "more meals claimed than children present")
               for k in bad],
        clean=[ref[k] for k in rng.sample(exact, 6)])


# ---------------------------------------------------------------- 4

def _hotel(rng: random.Random, folder: Path) -> Key:
    kinds = {"A": ("Standard", 4200), "B": ("Deluxe", 5800), "C": ("Family suite", 9400)}
    rooms = [f"A-{f}{n:02d}" for f in (1, 2) for n in range(1, 8)] + [f"B-{f}{n:02d}" for f in (1, 2) for n in range(1, 6)] \
        + [f"C-1{n:02d}" for n in range(1, 5)]
    n_days = 15
    first = date(2026, 11, 1)
    firsts = ["Rohan", "Meera", "Arjun", "Fatima", "Joseph", "Lakshmi", "Vikram", "Anita", "Sameer", "Divya", "Thomas", "Nisha", "Karan", "Priya"]
    lasts = ["Shetty", "Kulkarni", "Pinto", "Iyer", "Bhat", "Menon", "Gowda", "Rao", "D'Souza", "Hegde", "Nair", "Kamath", "Reddy", "Jain"]
    special = rng.sample(rooms, 12)
    walk, extend, house, ooo = special[:4], special[4:6], special[6:10], special[10:]
    chart = {r: ["V"] * n_days for r in rooms}
    folios, approvals, unbilled = [], [], {}
    guests = iter(rng.sample([f"{a} {b}" for a in firsts for b in lasts], 150))

    def stay(room, i, nights, billed=None):
        for k in range(i, i + nights):
            chart[room][k] = "O"
        folios.append(dict(room=room, i=i, nights=billed or nights, guest=next(guests)))

    for room in rooms:
        if room in walk:                     # a gap in the middle where somebody slept without a folio
            a = rng.randint(1, 3)
            stay(room, 0, a)
            gap = a + rng.randint(1, 2)
            k = rng.randint(1, 3)
            for j in range(gap, gap + k):
                chart[room][j] = "O"
            unbilled[room] = list(range(gap, gap + k))
            i = gap + k + rng.randint(1, 2)
        elif room in extend:                 # stayed on after the folio was closed
            i0, b, more = rng.randint(1, 3), rng.randint(2, 3), rng.randint(1, 2)
            stay(room, i0, b + more, billed=b)
            unbilled[room] = list(range(i0 + b, i0 + b + more))
            i = i0 + b + more + rng.randint(1, 2)
        elif room in house:
            i0, k = rng.randint(2, 5), rng.randint(2, 3)
            over = 2 if room == house[0] else 0
            for j in range(i0, i0 + k + over):
                chart[room][j] = "O"
            approvals.append((room, i0, k))
            if over:
                unbilled[room] = [i0 + k, i0 + k + 1]
            i = i0 + k + over + rng.randint(1, 3)
        elif room in ooo:
            k = rng.randint(3, 6)
            for j in range(0, k):
                chart[room][j] = "X"
            i = k + rng.randint(0, 2)
        else:
            i = rng.randint(0, 3)
        while i < n_days:
            k = min(rng.randint(1, 4), n_days - i)
            stay(room, i, k)
            i += k + rng.choice([0, 1, 1, 2, 3, 4])

    wb = Workbook()
    ws = wb.active
    ws.title = "HK chart"
    ws["A1"] = "Kadamane Hill Resort, Coorg"
    ws["A2"] = "Housekeeping night chart (status of room each night, 1 - 15 November 2026)"
    ws["A1"].font = BOLD
    ws["C4"] = "Night of"
    ws["A5"], ws["B5"] = "Room", "Type"
    for k in range(n_days):
        c = ws.cell(row=5, column=3 + k, value=_dt(first + timedelta(k)))
        c.number_format = "d-mmm"
        c.font = BOLD
    r = 6
    for block in "ABC":
        for room in [x for x in rooms if x[0] == block]:
            for j, v in enumerate([room, kinds[block][0]] + chart[room]):
                ws.cell(row=r, column=1 + j, value=v)
            r += 1
        r += 1
    ws.cell(row=r, column=1, value="O = occupied   V = vacant   X = out of order")
    ws.cell(row=r + 1, column=1, value="The night of 1-Nov means the night from 1 to 2 November.")
    _save(wb, folder / "Housekeeping chart Nov 1-15.xlsx")

    folios.sort(key=lambda f: (f["i"], f["room"]))
    no = rng.randint(8100, 8600)
    out = [["Folio", "Guest", "Unit", "Arrival", "Departure", "Nights billed", "Room rent (before tax)"]]
    for f in folios:
        no += 1
        f["no"] = f"F{no}"
        a = first + timedelta(f["i"])
        rent = f["nights"] * kinds[f["room"][0]][1]
        out.append([f["no"], f["guest"], f["room"], a.strftime("%d/%m/%Y"), (a + timedelta(f["nights"])).strftime("%d/%m/%Y"),
                    f["nights"], f"{rent:,.2f}"])
    out.append(["", "", "", "", "TOTAL", sum(f["nights"] for f in folios), f"{sum(f['nights'] * kinds[f['room'][0]][1] for f in folios):,.2f}"])
    _csv(folder / "front_office_folios.csv", out)

    who = ["Owner's family", "Statutory auditors", "Travel writer - marketing", "Chef trial, new hire"]
    lines = ["# Kadamane Hill Resort - rate card and house use approvals", "Effective 1 October 2026 to 31 March 2027", "",
             "Rack rate per room per night, before tax:"]
    lines += [f"   Block {b}   {n}   Rs {x:,}" for b, (n, x) in kinds.items()]
    lines += ["", "A folio covers every night from the arrival date up to the night before the departure date.",
              "Rooms given free of charge need the General Manager's approval, recorded below. Every other occupied night",
              "is to be billed; any night found unbilled is reported at the rack rate.", "", "# House use / complimentary approvals, 1 - 15 November 2026"]
    for (room, i0, k), w in zip(approvals, who):
        a = first + timedelta(i0)
        lines.append(f"   Room {room}   nights of {a.day} Nov to {(a + timedelta(k - 1)).day} Nov ({k} nights)   {w}   approved GM")
    lines += ["", "No other approvals were given in this period."]
    _pdf(folder / "Rate card and house use.pdf", lines)

    normal = [x for x in rooms if x not in special]
    return Key(
        figures=[Figure("Occupied room nights not billed", sum(len(v) for v in unbilled.values()), 0.01),
                 Figure("Revenue not billed at rack rate (Rs)", sum(len(v) * kinds[x[0]][1] for x, v in unbilled.items()), 1)],
        flags=[Flag([x], "occupied " + ", ".join(f"{(first + timedelta(j)).day} Nov" for j in v) + " with no folio or approval")
               for x, v in unbilled.items()],
        clean=house[1:] + ooo + rng.sample(normal, 3))


# ---------------------------------------------------------------- 5

def _vouchers(rng: random.Random, folder: Path) -> Key:
    ye = date(2026, 3, 31)
    stores = ["Indiranagar", "Koramangala", "Jayanagar", "Whitefield", "Online"]
    numbers = [f"GV{n}" for n in rng.sample(range(401000, 498999), 71)]
    unknown = numbers.pop()
    cards = []
    for k in range(70):
        a, b = (date(2025, 1, 6), date(2025, 3, 24)) if k < 24 else (date(2025, 4, 14), date(2026, 3, 20))
        sold = a + timedelta(rng.randint(0, (b - a).days))
        if k in (0, 1, 2):                                         # will be used after expiry, still inside the year
            sold = date(2025, 1, 8) + timedelta(rng.randint(0, 25))
        cards.append(dict(no=numbers[k], sold=sold, exp=date(sold.year + 1, sold.month, sold.day),
                          value=rng.choice([500, 1000, 1000, 2000, 2500, 5000]), uses=[]))

    def use(c, d, amt):
        c["uses"].append((d, _r(amt)))

    for k, c in enumerate(cards):
        last = min(c["exp"], ye)
        span = (last - c["sold"]).days
        if k < 3:
            part = rng.choice([0.3, 0.4, 0.5]) * c["value"]
            use(c, c["sold"] + timedelta(rng.randint(10, 200)), part)
            use(c, c["exp"] + timedelta(rng.randint(6, 40)), rng.choice([0.5, 0.4]) * c["value"] - rng.randint(1, 40))
        elif k == 3:                                               # spent more than its value
            use(c, c["sold"] + timedelta(rng.randint(10, 90)), 0.6 * c["value"])
            use(c, c["sold"] + timedelta(rng.randint(120, 300)), 0.4 * c["value"] + rng.randrange(150, 950, 10))
        elif k in (4, 5, 6):                                       # used on the very last day: allowed
            use(c, c["sold"] + timedelta(rng.randint(10, 200)), 0.4 * c["value"])
            use(c, c["exp"], 0.35 * c["value"] + rng.randint(1, 30))
        elif k in (7, 8, 30, 31):                                  # used up exactly
            a = _r(c["value"] * rng.uniform(0.2, 0.6))
            d1 = rng.randint(1, max(1, span // 2))
            use(c, c["sold"] + timedelta(d1), a)
            use(c, c["sold"] + timedelta(rng.randint(d1, span)), c["value"] - a)
        else:
            left, n = c["value"], rng.choice([0, 0, 1, 1, 2])
            for d in sorted(rng.randint(1, span) for _ in range(n)):
                amt = _r(left * rng.uniform(0.25, 0.8))
                left = _r(left - amt)
                use(c, c["sold"] + timedelta(d), amt)
    uses = [dict(card=c["no"], d=d, amt=a) for c in cards for d, a in c["uses"]]
    stray = dict(card=unknown, d=date(2025, 9, 1) + timedelta(rng.randint(0, 120)), amt=float(rng.choice([1450, 1820, 2275])))
    uses.append(stray)
    uses.sort(key=lambda u: (u["d"], u["card"]))
    bill = rng.randint(70200, 70900)
    for u in uses:
        bill += rng.randint(2, 60)
        u.update(bill=f"BN{bill}", store=rng.choice(stores))

    wb = Workbook()
    for k, (title, sel) in enumerate((("Sold FY24-25", lambda c: c["sold"] <= date(2025, 3, 31)), ("Sold FY25-26", lambda c: c["sold"] > date(2025, 3, 31)))):
        ws = wb.active if k == 0 else wb.create_sheet()
        ws.title = title
        group = sorted((c for c in cards if sel(c)), key=lambda c: (c["sold"], c["no"]))
        r = _put(ws, [["Loom & Leaf Retail Pvt Ltd - gift cards sold"], [], ["Card No", "Sold on", "Sold at", "Face value (Rs)"]], bold=(1, 3))
        for c in group:
            r = _put(ws, [[c["no"], c["sold"] if k else c["sold"].strftime("%d.%m.%Y"), rng.choice(stores), c["value"]]], r)
        _put(ws, [["Total", None, None, sum(c["value"] for c in group)]], r, bold=(r,))
        _widths(ws, 13, 13, 16, 16)
    _save(wb, folder / "Gift cards sold.xlsx")
    _csv(folder / "card_redemptions.csv", [["voucher", "till_date", "bill_no", "store", "amount_used"]]
         + [[u["card"], u["d"].isoformat(), u["bill"], u["store"], f"{u['amt']:,.2f}"] for u in uses])

    books = _r(sum(c["value"] for c in cards) - sum(u["amt"] for u in uses))
    right = _r(sum(c["value"] - sum(a for _, a in c["uses"]) for c in cards if c["exp"] >= ye))
    (folder / "gift card terms and ledger note.txt").write_text(
        "LOOM & LEAF GIFT CARDS - TERMS\n\n"
        "1. A card can be used in one or more purchases until its value is used up. It cannot be used for more than its face value.\n"
        "2. A card expires twelve months after the date of sale. A card sold on 10 June 2025 can be used up to and including 10 June 2026.\n"
        "3. After the expiry date the card must not be accepted at the till. Any balance left lapses and is taken to other income.\n"
        "4. Balances are not refunded in cash.\n\n"
        "Note from accounts (Shalini), 6 April 2026:\n"
        "Ledger 2405 Gift cards outstanding was opened with the card scheme in January 2025. We credit it when a card is sold and debit\n"
        "it when a card is used. No other entry has been passed so far.\n"
        f"Balance as per ledger on 31-03-2026: Rs {_lakh(books, 2)} Cr\n", encoding="utf-8")

    late = [u for u in uses for c in cards[:3] if u["card"] == c["no"] and u["d"] > c["exp"]]
    boundary = [u["bill"] for u in uses for c in cards[4:7] if u["card"] == c["no"] and u["d"] == c["exp"]]
    return Key(
        figures=[Figure("Gift card liability at 31 March 2026 (Rs)", right, 1),
                 Figure("Ledger balance to be reduced by (Rs)", _r(books - right), 1),
                 Figure("Accepted after expiry (Rs)", _r(sum(u["amt"] for u in late)), 1)],
        flags=[Flag([u["card"], u["bill"]], "card accepted after its expiry date") for u in late]
        + [Flag([cards[3]["no"]], "used for more than its face value"),
           Flag([unknown, stray["bill"]], "card used but never sold")],
        clean=boundary + [cards[k]["no"] for k in (7, 8, 30, 31)])


# ---------------------------------------------------------------- 6

def _units(rng: random.Random, folder: Path) -> Key:
    schemes = [("Nandadeep Bluechip Fund", 84.0, 0.011), ("Nandadeep Midcap Fund", 131.0, 0.014), ("Nandadeep Balanced Advantage Fund", 42.0, 0.007)]
    hidden = ("Nandadeep Gilt Fund", 27.0, 0.002)
    holidays = {date(2026, 10, 2), date(2026, 10, 20)}
    allday = _days(date(2026, 10, 1), date(2026, 11, 3))
    business = [d for d in allday if d.weekday() < 5 and d not in holidays]
    nav = {}
    for s, base, vol in schemes + [hidden]:
        v = base
        for d in business:
            move = rng.uniform(-vol, vol * 1.25)
            if abs(move) < vol * 0.15:
                move = vol * 0.3
            v = v * (1 + move)
            nav[s, d] = _r(v, 4)

    def following(d):
        return next(x for x in business if x > d)

    def due(d, hm):
        return d if d in business and hm <= "15:00" else following(d)

    def split(amount, price):
        duty = _r(amount * 0.00005, 2)
        return _r((amount - duty) / price, 3)

    apps = []
    month = [d for d in allday if d.month == 10]

    def clock(late=False):
        return f"{rng.randint(15, 18):02d}:{rng.randint(4, 58):02d}" if late else f"{rng.randint(9, 14):02d}:{rng.randint(0, 59):02d}"

    def amt():
        return rng.choice([10000, 25000, 50000, 75000, 100000, 150000, 250000, 400000, 500000])

    # wrongly given the NAV of the same day although received after the cut-off
    options = [(s, d) for s, *_ in schemes for d in business if d.month == 10 and nav[s, following(d)] > nav[s, d] * 1.003]
    for s, d in rng.sample(options, 3):
        apps.append(dict(s=s, d=d, t=clock(True), a=rng.choice([150000, 250000, 400000, 500000]), used=d, bad="late"))
    # weekend or holiday application given the NAV of the day before
    options = [(s, d) for s, *_ in schemes for d in month if d not in business and d > business[0]
               and nav[s, following(d)] > nav[s, max(x for x in business if x < d)] * 1.003]
    s, d = rng.choice(options)
    apps.append(dict(s=s, d=d, t=clock(), a=250000, used=max(x for x in business if x < d), bad="closed day"))
    # right NAV, wrong arithmetic
    d = rng.choice(business[2:-6])
    apps.append(dict(s=schemes[rng.randrange(3)][0], d=d, t=clock(), a=100000, used=d, bad="arithmetic"))
    # look-alikes that are right
    for t in ("15:00", "15:00", "14:59"):
        d = rng.choice([x for x in business if x.month == 10])
        apps.append(dict(s=schemes[rng.randrange(3)][0], d=d, t=t, a=amt(), used=d, edge=True))
    for _ in range(4):
        d = rng.choice([x for x in business if x.month == 10])
        t = clock(True)
        apps.append(dict(s=schemes[rng.randrange(3)][0], d=d, t=t, a=amt(), used=due(d, t), edge=True))
    for _ in range(2):
        d = rng.choice([x for x in month if x not in business])
        t = clock()
        apps.append(dict(s=schemes[rng.randrange(3)][0], d=d, t=t, a=amt(), used=due(d, t), edge=True))
    for k in range(6):
        d = rng.choice([x for x in business if x.month == 10])
        apps.append(dict(s=hidden[0], d=d, t=clock(), a=amt(), used=d, hidden=True))
    while len(apps) < 52:
        d = rng.choice([x for x in business if x.month == 10])
        t = clock(rng.random() < 0.15)
        apps.append(dict(s=schemes[rng.randrange(3)][0], d=d, t=t, a=amt(), used=due(d, t)))
    rng.shuffle(apps)
    apps.sort(key=lambda x: (x["d"], x["t"]))
    no = rng.randint(550100, 550700)
    folio = rng.sample(range(1100200, 1199900), len(apps))
    for x, f in zip(apps, folio):
        no += rng.randint(1, 9)
        x.update(no=f"TXN{no}", folio=f"{f}/{rng.randint(10, 99)}", price=nav[x["s"], x["used"]])
        x["units"] = split(x["a"], x["price"])
        x["right"] = split(x["a"], nav[x["s"], due(x["d"], x["t"])])
        if x.get("bad") == "arithmetic":
            x["units"] = _r(x["units"] * 1.09, 3)

    wb = Workbook()
    ws = wb.active
    ws.title = "Allotment"
    _put(ws, [["Nandadeep Mutual Fund"], ["Registrar's allotment register - fresh purchases, October 2026"], [], [],
              ["Txn No", "Folio", "Scheme", "Received on", "Time (24 hr)", "Amount (Rs)", "NAV applied", "Units allotted"]], bold=(1, 5))
    r = 6
    for x in apps:
        amount = _lakh(x["a"], 2) if rng.random() < 0.35 else x["a"]
        r = _put(ws, [[x["no"], x["folio"], x["s"], x["d"].strftime("%d/%m/%Y"), x["t"], amount, x["price"], x["units"]]], r)
    _put(ws, [["Total", None, None, None, None, sum(x["a"] for x in apps)]], r + 1, bold=(r + 1,))
    _widths(ws, 12, 13, 34, 13, 12, 14, 12, 14)
    _save(wb, folder / "Allotment register Oct-26.xlsx")

    head = ["NAV date"] + [s.upper() for s, *_ in schemes]
    _csv(folder / "nav_history.csv", [head] + [[d.strftime("%d-%b-%Y")] + [f"{nav[s, d]:.4f}" for s, *_ in schemes] for d in business])

    _docx(folder / "Circular 14 - applicable NAV.docx", [
        "# Operations circular 14/2026 - Applicable NAV and allotment of units",
        "This circular applies to all fresh purchases received by the registrar on or after 1 October 2026.",
        "An application received on a business day at or before 3.00 pm gets the closing NAV of that same day.",
        "An application received after 3.00 pm on a business day, or at any time on a day that is not a business day, gets the closing NAV "
        "of the next business day.",
        "A business day is a day for which the fund house has declared a NAV. Saturdays, Sundays and holidays have no NAV.",
        "Stamp duty at 0.005% of the application amount, rounded to the nearest paisa, is taken out first. The units allotted are the balance "
        "divided by the applicable NAV, rounded to three decimals. There is no entry load.",
        "Where units have been allotted wrongly, the registrar shall reverse the difference and inform the investor."])

    bad = [x for x in apps if x.get("bad")]
    edge = [x["no"] for x in apps if x.get("edge")]
    return Key(
        figures=[Figure("Units allotted in excess", _r(sum(x["units"] - x["right"] for x in bad), 3), 0.1)],
        flags=[Flag([x["no"], x["folio"]], {"late": "received after the cut-off but given the same day's NAV",
                                            "closed day": "received on a non-business day but given the earlier NAV",
                                            "arithmetic": "units are not the net amount divided by the NAV"}[x["bad"]]) for x in bad],
        clean=edge,
        must_say=[_gap("gilt", 300)])


# ---------------------------------------------------------------- 7

def _grant(rng: random.Random, folder: Path) -> Key:
    months = [date(2025 + (m // 12), m % 12 + 1, 1) for m in range(3, 15)]

    def end(d):
        return date(d.year + d.month // 12, d.month % 12 + 1, 1) - timedelta(1)

    lines = {k: [] for k in ("1. Personnel", "2. Farmer training and meetings", "3. Equipment and materials", "4. Field travel",
                             "5. Administrative overhead")}
    heads = list(lines)

    def add(h, d, text, amount, paid=None, **tag):
        lines[h].append(dict(d=d, text=text, amt=amount, paid=paid or d + timedelta(rng.randint(1, 18)), **tag))

    pay_a, pay_b = rng.randrange(52000, 61000, 500), rng.randrange(33000, 41000, 500)
    for m in months:
        add(heads[0], end(m), f"Salary - project manager, {m:%b %Y}", pay_a, end(m) + timedelta(3))
        add(heads[0], end(m), f"Salary - two field officers, {m:%b %Y}", 2 * pay_b, end(m) + timedelta(3))
        add(heads[4], end(m), rng.choice(["Office rent and electricity share, ", "Accounts and audit support, "]) + f"{m:%b %Y}",
            rng.randrange(25500, 33000, 50), end(m) + timedelta(6))
    villages = ["Sonori", "Pimpalgaon", "Waldevi", "Ambegaon", "Karanji", "Nimbut", "Dhavalpuri", "Tikekarwadi"]

    def day(a=date(2025, 4, 8), b=date(2026, 3, 10)):
        return a + timedelta(rng.randint(0, (b - a).days))

    for v in villages:
        add(heads[1], day(), f"Training camp at {v} - hall, trainer and material", rng.randrange(24000, 58000, 250))
    add(heads[1], day(), "Meals for farmers during three-day training, Waldevi", rng.randrange(14000, 24000, 50), look=True)
    add(heads[1], day(), "Printing of soil health booklets", rng.randrange(18000, 34000, 50))
    for text, a, b in [("Check dam material - cement and steel", 88000, 160000), ("Drip irrigation kits, 40 nos", 120000, 190000),
                       ("Soil testing kits", 30000, 60000), ("Water level recorders, 6 nos", 48000, 90000), ("Saplings and compost", 26000, 52000),
                       ("Stone pitching, contour bunds", 90000, 150000), ("Pump set for demonstration plot", 38000, 62000)]:
        add(heads[2], day(), text, rng.randrange(a, b, 100))
    for q in range(9):
        add(heads[3], day(), rng.choice(["Jeep hire for field visits", "Bus and auto fares, field officers", "Fuel for field officers' own motorcycles"]),
            rng.randrange(6500, 19500, 10))
    # right although they look odd
    add(heads[2], date(2026, 3, rng.randint(24, 30)), "Hand tools for user groups", rng.randrange(21000, 39000, 50),
        date(2026, 4, rng.randint(9, 24)), look=True)
    add(heads[3], date(2026, 3, 31), "Jeep hire for closing survey", rng.randrange(7000, 15000, 50), date(2026, 4, rng.randint(8, 25)), look=True)
    add(heads[1], date(2025, 4, 1), "Inception meeting with village committees", rng.randrange(9000, 17000, 50), look=True)
    # not allowed under the agreement
    add(heads[2], date(2025, 3, rng.randint(10, 27)), "Survey instruments (total station) - advance purchase", rng.randrange(64000, 98000, 100),
        date(2025, 4, rng.randint(4, 20)), bad="bill dated before the grant period")
    add(heads[1], date(2026, 4, rng.randint(4, 14)), "Exposure visit to Ralegan", rng.randrange(32000, 57000, 100),
        date(2026, 4, rng.randint(16, 29)), bad="bill dated after the grant period")
    add(heads[0], day(), "Late filing penalty - professional tax return", rng.randrange(4200, 9800, 10), bad="penalties are not allowed")
    add(heads[1], day(date(2025, 10, 8), date(2025, 10, 18)), "Diwali gift hampers for staff and committee members", rng.randrange(16000, 29000, 50),
        bad="gifts are not allowed")
    add(heads[2], day(), "Motorcycle 110 cc for field officer", rng.randrange(78000, 93000, 100), bad="vehicle purchase is not allowed")

    everything = [x for h in heads for x in lines[h]]
    numbered = sorted(everything, key=lambda x: (x["paid"], x["text"]))
    no = rng.randint(1180, 1320)
    for x in numbered:
        no += rng.randint(1, 6)
        x["v"] = f"PV-{no}"

    direct = sum(x["amt"] for h in heads[:4] for x in lines[h] if "bad" not in x)
    overhead = sum(x["amt"] for x in lines[heads[4]])
    cap = _r(direct * 0.07)
    spend = sum(x["amt"] for x in everything)
    eligible = _r(direct + min(overhead, cap))
    second = -(-(spend + rng.randint(150000, 420000) - 2200000) // 50000) * 50000
    received = 2200000 + second

    wb = Workbook()
    ws = wb.active
    ws.title = "Project ledger"
    _put(ws, [["Jaldhara Rural Development Society"], ["Project: Upper Karha watershed (donor: Helvik Foundation)"],
              ["Expenditure charged to the project - head wise"], [],
              ["Voucher", "Bill dated", "Paid on", "Particulars", "Amount (Rs)"]], bold=(1, 5))
    r = 6
    for h in heads:
        r = _put(ws, [[h]], r, bold=(r,))
        for x in sorted(lines[h], key=lambda x: (x["paid"], x["v"])):
            d = x["d"].strftime("%d/%m/%Y") if rng.random() < 0.4 else x["d"]
            a = _lakh(x["amt"], 2) if rng.random() < 0.25 else x["amt"]
            r = _put(ws, [[x["v"], d, x["paid"], x["text"], a]], r)
        r = _put(ws, [[None, None, None, "Sub-total", sum(x["amt"] for x in lines[h])], []], r, bold=(r,))
    r = _put(ws, [[None, None, None, "Total expenditure", spend]], r, bold=(r,))
    ws2 = wb.create_sheet("Receipts")
    _put(ws2, [["Grant received from Helvik Foundation in the project bank account"], ["Date", "Particulars", "Rs"],
               [date(2025, 4, 3), "First instalment", 2200000], [date(2025, 10, 9), "Second and final instalment", second],
               [None, "Total", received]], bold=(2,))
    _widths(ws, 11, 13, 13, 56, 15)
    _widths(ws2, 13, 32, 14)
    _save(wb, folder / "Watershed project ledger 25-26.xlsx")

    _docx(folder / "Grant agreement - key clauses.docx", [
        "# Grant agreement HF/IN/2025/031 - extract of financial clauses",
        "Between Helvik Foundation (the Donor) and Jaldhara Rural Development Society (the Society).",
        "4.1 Grant period. The grant period runs from 1 April 2025 to 31 March 2026, both days included.",
        "4.2 Eligible cost. A cost may be charged to the grant only if the supplier's bill (or, for salaries, the month worked) is dated within the "
        "grant period. Such a bill may be paid up to 30 April 2026.",
        "4.3 Costs that may not be charged. Fines, penalties and late fees; gifts of any kind; entertainment; the purchase of motor vehicles, "
        "two-wheelers included. Hiring vehicles, reimbursing fuel, and meals served to participants at training events are allowed.",
        "4.4 Administrative overhead. Overhead may be charged at actual cost but not above 7% of the eligible direct cost. Eligible direct cost means "
        "heads 1 to 4 after leaving out anything not allowed by clauses 4.2 and 4.3.",
        "5.1 Unspent money. Within 60 days of the end of the grant period the Society shall return to the Donor (a) the grant received less the eligible "
        "expenditure, and (b) all interest earned on the project bank account.",
        "5.2 Utilisation certificate. The certificate shall state the grant received, the eligible expenditure, the interest earned and the amount to be returned."])

    bad = [x for x in everything if "bad" in x]
    look = [x["v"] for x in everything if x.get("look")]
    others = [x["v"] for h in heads[:4] for x in lines[h] if "bad" not in x and "look" not in x]
    return Key(
        figures=[Figure("Eligible expenditure (Rs)", eligible, 2), Figure("Unspent grant to return, before interest (Rs)", _r(received - eligible), 2),
                 Figure("Overhead above the 7% limit (Rs)", _r(overhead - cap), 2)],
        flags=[Flag([x["v"]], x["bad"]) for x in bad],
        clean=look + rng.sample(others, 4),
        must_say=[_gap("interest", 160)])


# ---------------------------------------------------------------- 8

def _check_digit(code: str) -> int:
    values, v = {}, 10
    for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        while v % 11 == 0:
            v += 1
        values[ch] = v
        v += 1
    return sum((values[c] if c.isalpha() else int(c)) * 2 ** i for i, c in enumerate(code)) % 11 % 10


def _boxes(rng: random.Random, folder: Path) -> Key:
    closed = {date(2026, 8, 14), date(2026, 8, 15), date(2026, 8, 16)}
    slabs = {"20DV": [(5, 30), (7, 60), (None, 95)], "40HC": [(5, 55), (7, 110), (None, 170)], "40RF": [(5, 90), (None, 165)]}
    limit = {"20DV": 1500, "40HC": 2700, "40RF": 2700}

    def free_days(eq, contract):
        return 4 if eq == "40RF" else 12 if contract else 7

    def charge(eq, days, capped=True):
        total, left = 0, max(0, days)
        for size, rate in slabs[eq]:
            k = left if size is None else min(left, size)
            total += k * rate
            left -= k
        return min(total, limit[eq]) if capped else total

    def held(a, b, skip=True):
        return sum(1 for d in _days(a, b) if not (skip and d in closed))

    codes = set()

    def box():
        while True:
            c = rng.choice(["NQLU", "VSTU", "BRKU"]) + f"{rng.randint(100000, 899999)}"
            c += str(_check_digit(c))
            if c not in codes:
                codes.add(c)
                return c

    trips = []

    def trip(eq, contract, out, days, **tag):
        trips.append(dict(no=tag.pop("no", None) or box(), eq=eq, contract=contract, out=out, back=out + timedelta(days - 1), **tag))
        return trips[-1]

    def on(m, a, b):
        return date(2026, m, rng.randint(a, b))

    # planted: wrong return date x2, contract free time ignored x2, closure days charged x2, limit not applied, billed twice
    trip("40HC", False, on(7, 2, 12), rng.randint(12, 16), bad="return date later than the receipt", shift=rng.randint(2, 4))
    trip("20DV", False, on(9, 1, 8), rng.randint(10, 14), bad="return date later than the receipt", shift=rng.randint(3, 5))
    trip("40HC", True, on(7, 3, 14), rng.randint(15, 19), bad="contract free time of 12 days not given")
    trip("20DV", True, on(8, 20, 28), rng.randint(16, 21), bad="contract free time of 12 days not given")
    trip("40HC", False, on(8, 3, 8), rng.randint(15, 19), bad="depot closure days charged")
    trip("40RF", False, on(8, 8, 11), rng.randint(10, 13), bad="depot closure days charged")
    trip("20DV", False, on(7, 5, 12), rng.randint(31, 34), bad="limit per container not applied")
    twice = trip("40HC", False, on(7, 15, 22), rng.randint(11, 15), bad="same trip billed twice")
    # look-alikes that are right
    a = trip("20DV", False, on(7, 2, 8), rng.randint(9, 13), edge=True)
    trip("20DV", False, on(9, 1, 8), rng.randint(9, 13), edge=True, no=a["no"])          # same box, a second trip
    trip("40HC", True, on(7, 6, 18), rng.randint(14, 18), edge=True)
    trip("40HC", False, on(8, 4, 9), rng.randint(14, 18), edge=True)                      # spans the closure, billed right
    trip("40RF", False, on(8, 9, 12), rng.randint(9, 12), edge=True)
    trip("20DV", False, on(7, 4, 10), rng.randint(32, 35), edge=True)                     # at the limit
    trip("40HC", False, on(7, 1, 20), 7, edge=True)                                       # exactly the free time
    trip("40RF", True, on(7, 5, 20), rng.randint(8, 11), edge=True)                       # the contract does not help reefers
    while len(trips) < 37:
        eq = rng.choice(["20DV", "20DV", "40HC", "40HC", "40RF"])
        contract = eq != "40RF" and rng.random() < 0.25
        trip(eq, contract, date(2026, 7, 1) + timedelta(rng.randint(0, 70)), rng.randint(5, 21) if eq != "40RF" else rng.randint(3, 13))
    for t in trips:
        why = t.get("bad", "")
        t["right"] = charge(t["eq"], held(t["out"], t["back"]) - free_days(t["eq"], t["contract"]))
        t["b_back"] = t["back"] + timedelta(t.get("shift", 0))
        t["b_held"] = held(t["out"], t["b_back"], skip="closure" not in why)
        t["b_free"] = free_days(t["eq"], t["contract"] and "contract" not in why)
        t["b_days"] = max(0, t["b_held"] - t["b_free"])
        t["billed"] = charge(t["eq"], t["b_days"], capped="limit" not in why)
        t["truck"] = f"{rng.choice(['MH 43', 'MH 46', 'GJ 12'])} {rng.choice(['BX', 'CE', 'Y'])} {rng.randint(1000, 9899)}"
    billed = sorted(trips + [twice], key=lambda t: (t["b_back"], t["no"]))
    # keep the two lines of the repeated trip apart
    first = billed.index(twice)
    again = billed.pop(first)
    billed.insert(min(len(billed), first + 9), again)

    wb = Workbook()
    ws = wb.active
    ws.title = "DET-0926-1187"
    _put(ws, [["NORDQVIST LINE (INDIA) - AS AGENTS"], ["Detention invoice DET-0926-1187", None, None, None, "Date: 30-Sep-2026"],
              ["Bill to: Everfield Home Imports Pvt Ltd, Nhava Sheva"], ["Currency: USD"], [], [],
              ["Line", "Container", "Equipment", "Full out", "Empty in", "Days counted", "Free days", "Days charged", "USD"]], bold=(1, 2, 7))
    r = 8
    for k, t in enumerate(billed, 1):
        r = _put(ws, [[k, t["no"], t["eq"], t["out"].strftime("%d-%b-%Y"), t["b_back"].strftime("%d-%b-%Y"), t["b_held"], t["b_free"], t["b_days"], t["billed"]]], r)
    total = sum(t["billed"] for t in billed)
    _put(ws, [[None, "Invoice total USD", None, None, None, None, None, None, total]], r + 1, bold=(r + 1,))
    _widths(ws, 6, 19, 11, 13, 13, 13, 10, 13, 10)
    _save(wb, folder / "Nordqvist detention invoice.xlsx")

    log = sorted(trips, key=lambda t: (t["out"], t["no"]))
    _csv(folder / "yard_log_Q2.csv", [["Everfield transport desk - dates copied from the interchange receipts (EIR)"], [],
                                      ["Unit No", "Type", "Laden gate out", "Empty returned", "Service contract", "Trailer"]]
         + [[t["no"][:4] + " " + t["no"][4:10] + "-" + t["no"][10], t["eq"], t["out"].strftime("%d/%m/%Y"), t["back"].strftime("%d/%m/%Y"),
             "NSC-2231" if t["contract"] else "", t["truck"]] for t in log])

    _docx(folder / "Import detention tariff 2026.docx", [
        "# Nordqvist Line - import detention tariff, India, valid 1 July to 31 December 2026",
        "Detention runs from the day the laden container leaves the terminal to the day the empty container is handed back, and both of those days are "
        "counted. The dates are those on the equipment interchange receipts (EIR). Every calendar day counts, Sundays and holidays included.",
        "The empty depot was shut on 14, 15 and 16 August 2026. These three days are left out of the count entirely: they neither use up free time nor "
        "attract a charge.",
        "Free time is 7 days for dry containers (20DV and 40HC) and 4 days for reefers (40RF). Dry containers moved under service contract NSC-2231 have "
        "12 free days instead of 7; the contract does not change the free time of reefers.",
        "After free time a 20DV is charged USD 30 a day for the first 5 days, USD 60 a day for the next 7 days and USD 95 a day after that. A 40HC is charged "
        "USD 55 a day for the first 5 days, USD 110 a day for the next 7 days and USD 170 a day after that. A 40RF is charged USD 90 a day for the first 5 "
        "days and USD 165 a day after that.",
        "The total detention for one container on one trip will not be more than USD 1,500 for a 20-foot container and USD 2,700 for a 40-foot container.",
        "Each trip is charged once. All amounts are in US dollars. No tax is added."])

    payable = sum(t["right"] for t in trips)
    return Key(
        figures=[Figure("Invoice total (USD)", total, 0.5), Figure("Correct detention payable (USD)", payable, 0.5),
                 Figure("Amount to dispute (USD)", total - payable, 0.5)],
        flags=[Flag([t["no"], t["no"][:4] + " " + t["no"][4:10] + "-" + t["no"][10]], t["bad"]) for t in trips if "bad" in t],
        clean=list(dict.fromkeys(t["no"] for t in trips if t.get("edge"))))


# ---------------------------------------------------------------- 9

def _referrals(rng: random.Random, folder: Path) -> Key:
    given = ["Wei Ling", "Jun Hao", "Siti", "Aravind", "Hui Min", "Farid", "Kavitha", "Zhi Yong", "Nurul", "Daniel", "Shu Fen", "Ravi",
             "Aisyah", "Kok Leong", "Priscilla", "Hafiz", "Mei Xuan", "Suresh", "Joanne", "Iskandar"]
    family = ["Tan", "Lim", "Ng", "Goh", "Rahman", "Pillai", "Teo", "Koh", "Ismail", "Chua", "Nathan", "Ong", "Sim", "Yusof", "Wong"]
    people = iter(rng.sample([f"{g} {f}" for g in given for f in family], 140))
    depts = ["Crane Operations", "Warehouse", "Freight Forwarding", "Finance", "Customer Service", "Maintenance", "IT Systems"]
    base = {**{f"G{k}": 600 for k in (1, 2, 3)}, **{f"G{k}": 1200 for k in (4, 5, 6)}, **{f"G{k}": 2500 for k in (7, 8, 9)}}
    staff, ids = [], iter(sorted(rng.sample(range(2101, 3799), 70)))
    new_ids = iter(sorted(rng.sample(range(5010, 5990), 60)))

    def person(no, dept, grade, joined, last=None, prev=""):
        p = dict(no=f"KS{no}", name=next(people), dept=dept, grade=grade, joined=joined, last=last, prev=prev)
        staff.append(p)
        return p

    old_join = lambda: date(2015, 1, 5) + timedelta(rng.randint(0, 3300))
    referrers = [person(next(ids), rng.choice(depts), f"G{rng.randint(2, 7)}", old_join()) for _ in range(26)]
    hr = person(next(ids), "Human Resources", "G5", old_join())
    gone = person(next(ids), "Warehouse", "G3", old_join())
    gone_later = person(next(ids), "Freight Forwarding", "G4", old_join())
    past = person(next(ids), "Maintenance", "G2", date(2019, 3, 4), date(2023, 8, 31))
    person(next(ids), "Human Resources", "G7", old_join())
    for _ in range(9):
        person(next(ids), rng.choice(depts), f"G{rng.randint(1, 8)}", old_join())
    person(next(ids), "Finance", "G6", date(2017, 6, 1), date(2024, 5, 31))

    window = (date(2026, 1, 1), date(2026, 6, 30))
    n = 44
    joins = sorted(date(2025, 7, 15) + timedelta(rng.randint(0, 395)) for _ in range(n))
    hires = []
    plain = [i for i in range(n)]
    for i, j in enumerate(joins):
        dept = rng.choice(depts[1:]) if rng.random() < 0.75 else depts[0]
        hires.append(dict(i=i, j=j, dept=dept, grade=f"G{rng.choice([1, 2, 2, 3, 4, 4, 5, 6, 7, 8])}", bad=None, edge=False, last=None, who=None))

    def take(test=lambda h: True):
        h = rng.choice([h for h in hires if h["i"] in plain and test(h)])
        plain.remove(h["i"])
        return h

    out_window = lambda h: h["j"] < window[0] or h["j"] > window[1]
    # not payable, or overpaid
    for _ in range(2):
        h = take()
        h.update(bad="new hire left before completing 90 days", last=h["j"] + timedelta(rng.randint(35, 80)))
    take().update(bad="referrer works in Human Resources", who=hr)
    h = take(lambda h: date(2025, 11, 1) < h["j"] < date(2026, 6, 1))
    h.update(bad="referrer had left before the payment", who=gone)
    h = take(lambda h: h["dept"] != depts[0])
    h.update(bad="paid at the rate of a higher grade", grade=rng.choice(["G2", "G3", "G5"]))
    h["paid"] = {600: 1200, 1200: 2500}[base[h["grade"]]]
    h = take(out_window)
    h.update(bad="double bonus outside the crane drive", dept=depts[0], grade=rng.choice(["G4", "G5", "G6"]))
    h["paid"] = 2 * base[h["grade"]]
    h = take()
    h.update(bad="hire is a former employee", prev=past)
    double = take(lambda h: h["j"] < date(2026, 4, 1))
    # right although they look odd
    h = take()
    h.update(edge=True, last=h["j"] + timedelta(89))                                      # the 90th day itself
    h = take()
    h.update(edge=True, last=h["j"] + timedelta(rng.randint(100, 118)))
    h = take(lambda h: date(2025, 9, 1) < h["j"] < date(2026, 5, 1))
    h.update(edge=True, who=gone_later)
    for _ in range(2):
        h = take(lambda h: window[0] <= h["j"] <= window[1])
        h.update(edge=True, dept=depts[0], grade=rng.choice(["G2", "G4", "G7"]))
    take(lambda h: h["dept"] != depts[0]).update(edge=True, grade="G7")

    def payday(j, extra=0):
        d = j + timedelta(89)
        m = d.year * 12 + d.month + extra                                                 # the 7th of the following month
        return date(m // 12, m % 12 + 1, 7)

    claims = []
    for h in hires:
        p = person(next(new_ids), h["dept"], h["grade"], h["j"], h["last"], h["prev"]["no"] if h.get("prev") else "")
        if h.get("prev"):
            p["name"] = h["prev"]["name"]
        due = base[h["grade"]] * (2 if h["dept"] == depts[0] and window[0] <= h["j"] <= window[1] else 1)
        wrong = h["bad"]
        right = due if not wrong or "paid" in h else 0
        claims.append(dict(h=h, p=p, who=h["who"] or rng.choice(referrers), on=payday(h["j"]), paid=h.get("paid", due), right=right, bad=wrong, edge=h["edge"]))
        if h is double:
            second = rng.choice([x for x in referrers if x is not claims[-1]["who"]])
            claims[-1]["pair"] = True
            claims.append(dict(h=h, p=p, who=second, on=payday(h["j"], 2), paid=due, right=0, bad="a bonus was already paid for this hire", edge=False))
    gone["last"] = next(c["on"] for c in claims if c["who"] is gone) - timedelta(rng.randint(12, 40))
    gone_later["last"] = next(c["on"] for c in claims if c["who"] is gone_later) + timedelta(rng.randint(5, 60))
    claims.sort(key=lambda c: (c["on"], c["h"]["i"]))
    no = rng.randint(310, 480)
    for c in claims:
        no += 1
        c["ref"] = f"ERB-{no:04d}"

    wb = Workbook()
    ws = wb.active
    ws.title = "Payouts"
    _put(ws, [[None, "Keppora Logistics Pte Ltd - employee referral bonus payments"], [None, "Extract from payroll, amounts in SGD"], [],
              ["Ref", "Date paid", "Paid to (staff no.)", "Paid to (name)", "For hiring", "Hire's staff no.", "SGD"]], bold=(1, 4))
    r = 5
    for c in claims:
        amount = f"{c['paid']:,.2f}" if rng.random() < 0.3 else c["paid"]
        r = _put(ws, [[c["ref"], c["on"].strftime("%d %b %Y"), c["who"]["no"], c["who"]["name"], c["p"]["name"], c["p"]["no"], amount]], r)
        if rng.random() < 0.08:
            r += 1
    _put(ws, [["Total", None, None, None, None, None, sum(c["paid"] for c in claims)]], r + 1, bold=(r + 1,))
    _widths(ws, 11, 13, 18, 22, 22, 16, 11)
    _save(wb, folder / "Referral bonus payouts.xlsx")

    rng.shuffle(staff)
    fmt = lambda d: d.strftime("%d/%m/%Y") if d else ""
    _csv(folder / "staff_master_export.csv", [["EmpNo", "EmpName", "Dept", "GradeOnJoining", "JoinDate", "LastDayOfService", "EarlierEmpNo"]]
         + [[p["no"], p["name"], p["dept"], p["grade"], fmt(p["joined"]), fmt(p["last"]), p["prev"]] for p in staff])

    _docx(folder / "HR-17 Referral policy.docx", [
        "# HR-17 Employee referral bonus",
        "We pay a bonus to an employee who introduces a person whom the company then hires. The amount depends on the grade in which the new person joins: "
        "SGD 600 for grades G1 to G3, SGD 1,200 for grades G4 to G6 and SGD 2,500 for grade G7 and above.",
        "Crane drive. For new hires who join the Crane Operations department between 1 January 2026 and 30 June 2026, both dates included, the bonus is doubled.",
        "The bonus becomes payable once the new person has completed 90 days of service, counting the joining day as day 1. Someone who joins on 1 March "
        "completes 90 days on 29 May. If the person leaves before that, no bonus is payable. If the person leaves after completing 90 days, the bonus stays payable.",
        "The employee who made the referral must still be in service on the day the bonus is paid.",
        "Members of the Human Resources department do not receive referral bonuses. No bonus is payable for bringing back a former employee of the company.",
        "Only one bonus is payable for each new hire. If two employees are paid for the same person, the first payment stands and the later one is recovered.",
        "Any amount paid against these rules is recovered in full; where only the amount was wrong, the difference is recovered."])

    bad = [c for c in claims if c["bad"]]
    ok = [c["ref"] for c in claims if not c["bad"] and not c["edge"] and "pair" not in c]
    return Key(
        figures=[Figure("Total bonus paid (SGD)", sum(c["paid"] for c in claims), 0.5),
                 Figure("Amount to recover (SGD)", sum(c["paid"] - c["right"] for c in bad), 0.5)],
        flags=[Flag([c["ref"], c["p"]["name"], c["p"]["no"]], c["bad"]) for c in bad],
        clean=[c["ref"] for c in claims if c["edge"]] + rng.sample(ok, 3))


# ---------------------------------------------------------------- 10

def _tender(rng: random.Random, folder: Path) -> Key:
    boq = [("HT cable 11kV 3Cx240 sqmm, laid in trench", "m", 850, 2650), ("Transformer 1000 kVA, oil type", "no", 2, 1480000),
           ("HT panel, 5 way VCB", "set", 1, 2150000), ("Main LT panel 1600 A", "set", 2, 985000), ("APFC panel 400 kVAr", "set", 1, 465000),
           ("DG set 500 kVA with acoustic hood", "no", 1, 3650000), ("DG synchronising panel", "set", 1, 540000),
           ("Sub distribution board 250 A", "no", 14, 62000), ("LT cable 3.5Cx185 sqmm", "m", 1200, 1340), ("LT cable 4Cx25 sqmm", "m", 3400, 295),
           ("Cable tray, perforated 300 mm", "m", 1650, 720), ("GI earthing strip 50x6", "m", 900, 310), ("Chemical earthing pit", "no", 18, 9800),
           ("Lightning arrestor with down conductor", "set", 4, 58000), ("LED high bay 150 W", "no", 220, 6900), ("LED flood light 200 W", "no", 60, 8200),
           ("Emergency light, battery type", "no", 75, 3100), ("Industrial socket 63 A", "no", 40, 4700), ("Bus duct 1600 A", "m", 65, 21500),
           ("Point wiring, office block", "point", 310, 1150), ("Street light pole 8 m with fitting", "no", 22, 27500), ("Testing and commissioning", "job", 1, 385000)]
    codes = [f"EL-{c}" for c in sorted(rng.sample(range(101, 199), len(boq)))]
    winner, awarded, weak, fourth, fifth = "Suryakiran Electricals", "Voltmark Projects", "Prakash Powertech", "Techno Grid Engineers", "Bharati Electro Works"
    factor = {awarded: 0.985, weak: 0.985, winner: 1.02, fourth: 1.05, fifth: 1.075}
    #            turnover cr, EMD, similar works, price basis, advance %, delivery weeks
    terms = {awarded: (31.4, 500000, 5, "Ex-works", 20, 24), weak: (round(rng.uniform(8.1, 10.9), 1), 500000, 3, "FOR site", 10, 20),
             winner: (round(rng.uniform(13.2, 17.8), 1), "Nil - MSE certificate enclosed", 4, "FOR site", 10, 22),
             fourth: (48.7, 500000, 7, "FOR site", 15, 20), fifth: (round(rng.uniform(12.2, 12.9), 1), 500000, 2, "FOR site", 5, 18)}
    biddable = list(range(len(boq)))
    for _ in range(500):
        rates = {b: [round(p * f * rng.uniform(0.95, 1.05) / (5 if p < 20000 else 100)) * (5 if p < 20000 else 100) for _, _, _, p in boq]
                 for b, f in factor.items()}
        blank = rng.choice([4, 6, 13, 18])
        slips = rng.sample([i for i in (7, 8, 9, 10, 14, 19, 20) if i != blank], 2)
        rates[weak][blank] = round(boq[blank][3] * 1.3 / 100) * 100                        # the highest, but from a bidder who does not qualify
        amounts = {b: [boq[i][2] * rates[b][i] for i in biddable] for b in rates}
        amounts[awarded][blank] = 0
        a = amounts[awarded]
        a[slips[0]] = a[slips[0]] - round(a[slips[0]] * rng.uniform(0.25, 0.4) / 1000) * 1000
        text = str(int(a[slips[1]]))
        if text[0] <= text[1]:
            continue
        a[slips[1]] = int(text[1] + text[0] + text[2:])                                     # two digits changed places
        quoted = {b: sum(v) for b, v in amounts.items()}
        ranking = sorted(quoted, key=quoted.get)

        def evaluated(b):
            others = [x for x in rates if x not in (b, weak)]
            basic = sum(q * (max(rates[x][i] for x in others) if b == awarded and i == blank else rates[b][i]) for i, (_, _, q, _) in enumerate(boq))
            _, _, _, basis, adv, weeks = terms[b]
            pct = (3 if basis == "Ex-works" else 0) + 0.25 * max(0, adv - 10) + 0.5 * max(0, weeks - 20)
            return _r(basic * (100 + pct) / 100)

        final = {b: evaluated(b) for b in rates}
        order = sorted((b for b in final if b != weak), key=final.get)
        if ranking[0] == awarded and quoted[ranking[1]] - quoted[awarded] > 60000 and final[weak] < final[winner] and order[0] == winner \
                and final[order[1]] - final[winner] > 100000 and text[0] != text[1]:
            break
    else:
        raise RuntimeError("no arrangement found")

    show = [fourth, awarded, fifth, weak, winner]
    wb = Workbook()
    ws = wb.active
    ws.title = "Price bids"
    ws["A1"] = "Tender ESL/RNJ/EL/07 - Electrical package, Ranjangaon warehouse"
    ws["A2"] = "Price bids as opened on 9 October 2026 (Rs, excluding GST)"
    ws["A1"].font = BOLD
    for j, h in enumerate(["Item", "Description", "Unit", "Qty"]):
        ws.cell(row=5, column=1 + j, value=h).font = BOLD
    for k, b in enumerate(show):
        col = 5 + 2 * k
        ws.merge_cells(start_row=4, start_column=col, end_row=4, end_column=col + 1)
        c = ws.cell(row=4, column=col, value=b)
        c.font, c.alignment = BOLD, Alignment(horizontal="center")
        ws.cell(row=5, column=col, value="Rate").font = BOLD
        ws.cell(row=5, column=col + 1, value="Amount").font = BOLD
    for i, (d, u, q, _) in enumerate(boq):
        for j, v in enumerate([codes[i], d, u, q]):
            ws.cell(row=6 + i, column=1 + j, value=v)
        for k, b in enumerate(show):
            nq = b == awarded and i == blank
            ws.cell(row=6 + i, column=5 + 2 * k, value="NQ" if nq else rates[b][i])
            ws.cell(row=6 + i, column=6 + 2 * k, value="NQ" if nq else amounts[b][i])
    end = 6 + len(boq) + 1
    ws.cell(row=end, column=2, value="Total as quoted").font = BOLD
    for k, b in enumerate(show):
        ws.cell(row=end, column=6 + 2 * k, value=quoted[b]).font = BOLD
    ws.cell(row=end + 2, column=1, value="NQ = not quoted by the bidder")
    _widths(ws, 10, 42, 7, 7, 13, 14, 13, 14, 13, 14, 13, 14, 13, 14)

    ws = wb.create_sheet("Other terms")
    _put(ws, [["Particulars"] + show], bold=(1,))
    labels = ["Average annual turnover, last 3 years (Rs crore)", "Earnest money deposit (Rs)", "Similar works completed in 5 years", "Prices quoted",
              "Advance asked (% of price)", "Completion offered (weeks)"]
    _put(ws, [[lab] + [terms[b][i] for b in show] for i, lab in enumerate(labels)], 2)
    _widths(ws, 48, 24, 24, 24, 24, 30)
    _save(wb, folder / "Bid comparison EL-07.xlsx")

    _docx(folder / "Tender conditions - evaluation.docx", [
        "# Tender ESL/RNJ/EL/07 - qualification and evaluation of bids",
        "Qualification. A bidder must have an average annual turnover of at least Rs 12 crore over the last three years, must have completed at least two similar "
        "works in the last five years, and must have paid earnest money of Rs 5,00,000. Micro and small enterprises (MSE) that enclose their certificate need not "
        "pay earnest money. The bid of a bidder who fails any of these is rejected and its prices are not used for any purpose.",
        "Correction of prices. If the amount of an item is not equal to quantity multiplied by rate, the rate prevails and the amount is corrected.",
        "Items not quoted. If a bidder has not quoted for an item, the highest rate quoted for that item by any other qualified bidder is added to its price for "
        "the purpose of comparison. The price after these two steps is called the basic price.",
        "Loading. The following percentages of the basic price are then added. Where prices are ex-works and not FOR site, 3%. Where the advance asked is above "
        "10%, 0.25% for every 1% above 10%. Where the completion time offered is above 20 weeks, 0.5% for every week above 20 weeks. The percentages are added "
        "together and applied once on the basic price. No credit is given for better terms.",
        "Award. The contract is awarded to the qualified bidder with the lowest evaluated price, that is, the basic price plus loading."])

    (folder / "award note.txt").write_text(
        "NOTE FOR APPROVAL                                     12 October 2026\n"
        "Electrical package - Ranjangaon warehouse (Tender ESL/RNJ/EL/07)\n\n"
        "Five bids were opened on 9 October. Totals as quoted, excluding GST:\n\n"
        + "".join(f"  {k}. {b:<26} Rs {_lakh(quoted[b])}\n" for k, b in enumerate(ranking, 1))
        + f"\n{awarded} is the lowest. It is proposed to award the work to {awarded} at Rs {_lakh(quoted[awarded])} plus GST.\n\n"
        "Submitted by: Projects      Approved: Director (Operations)\n", encoding="utf-8")

    right_items = [codes[i] for i in biddable if i not in slips and i != blank]
    return Key(
        figures=[Figure(f"Evaluated price of the lowest qualified bidder, {winner} (Rs)", final[winner], 10),
                 Figure(f"Evaluated price of {awarded} (Rs)", final[awarded], 10),
                 Figure("Difference (Rs)", _r(final[awarded] - final[winner]), 20)],
        flags=[Flag([winner], "lowest evaluated price among the qualified bidders, so the award should have gone here"),
               Flag([weak], "does not meet the turnover requirement, so its bid is rejected"),
               Flag([codes[slips[0]]], f"{awarded}: amount is not quantity x rate"), Flag([codes[slips[1]]], f"{awarded}: amount is not quantity x rate"),
               Flag([codes[blank]], f"{awarded} did not quote this item")],
        clean=rng.sample(right_items, 6))


CASES: list[Case] = [
    Case("scrap_weighbridge", "manufacturing",
         "Attached is our weighbridge register and the bills scrap suppliers have sent for November. Pls check whether we are being billed only for what "
         "actually came in, and tell me how much to hold back and on which bills. Payment run is tomorrow.", _scrap),
    Case("pharmacy_expiry", "hospital",
         "The medical superintendent wants to know if any patient could have been given medicine past its expiry during July to September. Please check from the "
         "pharmacy's records and also tell me the cost of expired stock that was still lying with them on 30 September.", _pharmacy),
    Case("meal_programme", "education non-profit",
         "please go through this and tell me if anything is off. trust has to release the kitchen's money on monday", _meals),
    Case("hotel_rooms", "hospitality",
         "The owner of this resort feels that rooms are getting used without the money reaching the books. I have got the housekeeping chart, the folio list from "
         "front office and the rate card for the first fortnight of November. Kindly find out if that is so, which rooms, and how much revenue has been missed.",
         _hotel),
    Case("gift_cards", "retail",
         "What should the gift card liability be in the 31 March 2026 balance sheet? Accounts are carrying the ledger figure mentioned in their note and I am not "
         "convinced. Also let me know about any cards that should not have been accepted the way they were.", _vouchers),
    Case("unit_allotment", "funds",
         "We are doing the registrar audit for Nandadeep Mutual Fund. Can you check whether investors who came in during October got the right number of units? If "
         "extra units were given I need the total and the transactions, so that they can be reversed.", _units),
    Case("grant_utilisation", "non-profit",
         "Donor wants the utilisation certificate for the watershed project by Friday. Agreement and project ledger attached. Work out how much of the spending we "
         "can actually claim against the grant and how much we have to give back.", _grant),
    Case("container_detention", "logistics",
         "Nordqvist has raised a detention invoice on our importer client for the July-September quarter and the import desk says it is far too high. Is it? Please "
         "tell me what they should really be paying, in dollars, and which containers to dispute and why. Our yard log and the line's tariff are attached.", _boxes),
    Case("referral_bonus", "human resources",
         "Can you have a look at these referral bonus payouts of the Singapore company. Finance controller is not comfortable with them. Is there anything we should "
         "be getting back?", _referrals),
    Case("tender_award", "construction procurement",
         "Management has cleared the electrical package for the Ranjangaon warehouse in favour of Voltmark. Before the contract is signed I want to be sure it is "
         "going to the right party under our own tender conditions. If it is not, who should have got it and what is the difference in money?", _tender),
]
