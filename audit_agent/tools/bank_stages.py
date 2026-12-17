"""Additional bank-versus-books matching stages, taken from the BOTS "Bank book reco" engine (reduced, conservative form).

They run only on the lines the existing engine (``analyzer.multi_pass_reconcile``) left unmatched, so nothing the engine
already matched changes. Each stage claims lines for itself (a line is claimed once), proves its group by exact addition,
refuses a tie, and marks the result as needing review: an exact total shows that the lines add up, not that each line belongs
to the entry. Where the BOTS engine has a stage with the same purpose, the rule below follows its comments; the differences
are listed in ``DIFFERENCES`` and in GENESISAI_REPORT.md.

Stages (in order): cheque number and amount; amounts written in the book narration; one bank line made of several book
entries (windows 0, 2, 7 days; 21 and 45 days only where the party agrees); one book entry paid in several bank lines;
deposit batches (consecutive receipts adding up to one unitemised bank credit). After them, lines still open are described
(bank charge or tax, interest or TDS, outstanding or in transit at the period end) and a reconciliation proof is built.
"""

from __future__ import annotations

import re
import time
from functools import lru_cache
from collections import Counter, defaultdict
from datetime import date
from typing import Any

DEFAULTS = {"bulk_min": 500.0, "combo_cap": 18, "combo_members": 7, "component_span_days": 2, "part_window_days": 7, "part_cap": 20,
            "part_members": 6, "party_window_days": 21, "outer_window_days": 45, "deposit_min": 10000.0, "deposit_back_days": 20,
            "deposit_forward_days": 3, "clear_window_days": 10, "cheque_window_days": 90, "max_free_lines": 4000, "time_budget_seconds": 25.0}

DIFFERENCES = [
    "The BOTS engine runs these stages inside one pass order together with its one-to-one tiers; here they run only on what the GenesisAI engine left open.",
    "Vendor and customer code patterns, the vendor master and own-account-number checks are not used (GenesisAI books carry no such codes in a fixed place).",
    "Not ported: fee-with-tax rounds, consecutive-serial batch runs, swap repair, rounding to whole rupees, one-digit-corrected narration notes, day-group proof by party, fixed-deposit parts, reversal pairing across both sides.",
]

GENERIC = set("""MS M S PVT PRIVATE LTD LIMITED THE AND OF UNIT A K BRANCH CLOSE TR EXP MEDICAL MEDICALS MEDICO MEDICOS PHARMA PHARMACY PHARMACEUTICALS
PHARMACEUTICAL GENERAL STORES STORE AGENCIES AGENCY DISTRIBUTORS DISTRIBUTOR ENTERPRISES ENTERPRISE TRADERS TRADING HOSPITAL HEALTH CARE HEALTHCARE LIFE
SCIENCES SCIENCE LABORATORIES DR SRI SHRI SREE SHREE CO COMPANY MBBS CLINIC DRUGS DRUG HOUSE CENTRE CENTER WHOLESALE RETAIL SOLUTIONS INDIA LLP PROP OPD IPD PB
ROAD EXTN EXT BANK COOP CORP NEFT RTGS IMPS CHQ DEP CMS INF INFT SELF FOR CHEMIST CHEMISTS CASH DEPOSIT PAYMENT RECEIPT TRANSFER""".split())
BANK_WORDS = set("""MICR CTS CLG INWARD OUTWARD POS SETTLEMENT RETURN RETURNED PAID UPI ACH ECS DISBURSEMENT DISTRIBUTOR MAIN ACCOUNT TOTAL TRANSFER NACH INB MOB
BATCH TRF FROM TOWARDS BILL BILLS SALARY ONLINE MOBILE NETBANKING TRANSACTION CHEQUE CHARGES CHGS INCL REVERSAL REF REFNO""".split())
CHARGE_WORDS = re.compile(r"CGST|SGST|IGST|\bGST\b|CHARGE|CHRG|\bCHG\b|\bFEES?\b|COMMISSION|\bMDR\b|RECOVERY|RCVRY|PENAL|\bNWD\b|SMS |ANNUAL|AMC\b", re.I)
INTEREST_WORDS = re.compile(r"\bINT\b|INTEREST|\bTDS\b|CBDT", re.I)
UNITEMISED_WORDS = set("CLEARING CLEAR CREDIT CREDITED DEBIT INWARD COLLECTION COLLECTIONS CONS CONSOLIDATED CASH CHEQUE CHEQUES DEPOSIT DEPOSITS LOCAL OUTSTATION BATCH DATED".split())
CHEQUE_BATCH = re.compile(r"^\s*Cons\.?\s*Chq\.?\s*Dep\b", re.I)  # a consolidated cheque-deposit credit: agreed by total only, never by a subset-sum search
RETURN_WORDS = re.compile(r"\b(?:reject(?:ed|ion)?|revers(?:al|ed)?|return(?:ed)?|refund(?:ed)?|bounce[d]?|unpaid)\b", re.I)


@lru_cache(maxsize=300000)
def _toks(text: str) -> tuple[str, ...]:
    return tuple(re.sub(r"[^A-Z0-9 ]", " ", text.upper().replace("&", " AND ")).split())


def toks(text: Any) -> tuple[str, ...]:
    return _toks(str(text or ""))


@lru_cache(maxsize=300000)
def _sig(text: str) -> tuple[str, ...]:
    words = _toks(text)
    named = tuple(w for w in words if w not in GENERIC and len(w) >= 3)
    return named or tuple(w for w in words if len(w) >= 2)


def sig(text: Any) -> tuple[str, ...]:
    return _sig(str(text or ""))


@lru_cache(maxsize=300000)
def _ptoks(text: str) -> tuple[str, ...]:
    return tuple(w for w in _toks(text) if len(w) > 3 and w not in GENERIC)


def ptoks(text: Any) -> tuple[str, ...]:
    return _ptoks(str(text or ""))


@lru_cache(maxsize=300000)
def _letters(text: str) -> str:
    return re.sub(r"[^A-Z]", "", text.upper())


def letters(text: Any) -> str:
    return _letters(str(text or ""))


def party_agrees(narration: str, party: str) -> bool:
    """The party's name (after the stop words) meets the narration; the BOTS ``partyAgree``."""
    party_words = ptoks(party)
    if not party_words:
        return False
    narration_words, narration_letters = set(ptoks(narration)), letters(narration)
    return any(w in narration_words for w in party_words) or any(len(w) >= 5 and w in narration_letters for w in party_words)


def stray_name(narration: str, party: str, common: set[str]) -> bool:
    """A name-like word in the narration that the party does not have (the BOTS ``strayName``)."""
    party_words = toks(party)
    for w in sig(narration):
        if len(w) < 4 or not w.isalpha() or w in BANK_WORDS or w in common:
            continue
        if not any(p == w or p.startswith(w) for p in party_words):
            return True
    return False


def name_held(narration: str, party: str, common: set[str]) -> bool:
    """Where a name joins lines whose amounts do not agree one to one: two of the party's own words, or its only word (the BOTS ``nameHeld``)."""
    words = sig(party)
    if not words:
        return False
    narration_words, narration_letters = set(toks(narration)), letters(narration)
    held = sum(1 for w in words if w in narration_words or (len(w) >= 5 and w in narration_letters))
    if len(words) > 1:
        return held >= 2
    return held == 1 and len(words[0]) >= 5 and not stray_name(narration, party, common)


def ref_tokens(view: dict[str, Any]) -> set[str]:
    """Identifier-like tokens from the reference cell and the narration (same shape the engine's first pass uses)."""
    found: set[str] = set()
    for token in re.findall(r"(?i)\b[a-z0-9][a-z0-9/-]{6,}\b", str(view.get("narration") or "")):
        compact = re.sub(r"[^a-z0-9]", "", token.lower())
        if len(compact) >= 8 and any(c.isalpha() for c in compact) and any(c.isdigit() for c in compact):
            found.add(compact)
        elif len(compact) >= 10 and compact.isdigit():
            found.add(compact)
    explicit = re.sub(r"[^a-z0-9]", "", str(view.get("ref") or "").lower())
    if len(explicit) >= 3:
        found.add(explicit)
    return found


def cheque_keys(view: dict[str, Any], side: str) -> set[str]:
    """Cheque numbers: ``CLG/<name>/<no>/..`` deposits and ``REJECT:<no>:..`` returns on the bank side, the cheque field on the book side."""
    keys: set[str] = set()
    if side == "left":
        digits = str(view.get("cheque") or "").lstrip("0")
        if 3 <= len(digits) <= 8:
            keys.add(digits)
        return keys
    narration = str(view.get("narration") or "").strip()
    parts = narration.split("/")
    if len(parts) > 2 and parts[0].strip().upper() == "CLG" and re.fullmatch(r"\d{3,8}", parts[2].strip()):
        keys.add(parts[2].strip().lstrip("0"))
    found = re.match(r"(?i)REJECT:(\d{3,8}):", narration)
    if found:
        keys.add(found.group(1).lstrip("0"))
    ref = str(view.get("ref") or "").strip()
    if ref.isdigit() and 0 < len(ref.lstrip("0")) < 5:
        keys.add(ref.lstrip("0"))
    return keys


class Line:
    """One open line, with cents, a day number and a claimed flag."""

    __slots__ = ("view", "side", "cents", "day", "order", "claimed", "tokens", "party", "narration", "chq")

    def __init__(self, view: dict[str, Any], side: str, order: int):
        self.view, self.side, self.order, self.claimed = view, side, order, False
        self.cents = int(round((view.get("amount") or 0) * 100))
        try:
            self.day = date.fromisoformat(view["date"]).toordinal()
        except (TypeError, ValueError, KeyError):
            self.day = None
        self.tokens = ref_tokens(view)
        self.party = str(view.get("party") or "")
        self.narration = str(view.get("narration") or "")
        self.chq = cheque_keys(view, side)

    @property
    def sign(self) -> int:
        return (self.cents > 0) - (self.cents < 0)

    def gap(self, other: "Line") -> int:
        return abs(self.day - other.day)


def combo_search(candidates: list[Line], target: int, cap: int, max_members: int, cost) -> tuple[list[Line] | None, bool, float]:
    """The whole group total is tested first, then combinations of the nearest ``cap`` candidates; the cheapest wins and a tie is refused."""
    if len(candidates) >= 2 and sum(c.cents for c in candidates) == target:
        return list(candidates), False, sum(cost(c) for c in candidates)
    search = candidates[:cap]
    rest = [0] * (len(search) + 1)
    for i in range(len(search) - 1, -1, -1):
        rest[i] = rest[i + 1] + abs(search[i].cents)
    state = {"best": None, "cost": float("inf"), "tie": False, "nodes": 0}
    current: list[Line] = []

    def walk(i: int, total: int, spent: float) -> None:
        state["nodes"] += 1
        if state["nodes"] > 300000:
            return
        if total == target and len(current) >= 2:
            if spent < state["cost"]:
                state.update(best=list(current), cost=spent, tie=False)
            elif spent == state["cost"]:
                state["tie"] = True
            return
        if i >= len(search) or len(current) >= max_members or abs(target - total) > rest[i]:
            return
        if abs(total + search[i].cents) <= abs(target):
            current.append(search[i])
            walk(i + 1, total + search[i].cents, spent + cost(search[i]))
            current.pop()
        walk(i + 1, total, spent)
    walk(0, 0, 0)
    return state["best"], state["tie"], state["cost"]


def _money(cents: int) -> str:
    return f"{abs(cents) / 100:,.2f}"


def apply(result: dict[str, Any], settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run the stages on ``result`` (which must carry ``engine_views``); edit it in place and return it."""
    views = result.pop("engine_views", None)
    if not views:
        return result
    cfg = {**DEFAULTS, **(settings or {})}
    deadline = time.monotonic() + float(cfg["time_budget_seconds"])
    over_budget = lambda: time.monotonic() > deadline  # noqa: E731
    books = [Line(v, "left", i) for i, v in enumerate(views["left"]) if v.get("amount") is not None]
    banks = [Line(v, "right", i) for i, v in enumerate(views["right"]) if v.get("amount") is not None]
    notes: list[str] = []
    # An exact-total group of many lines (more than ``combo_members`` on a side, or several lines on both sides) shows that a set of open lines balances, not that the lines belong
    # together: any day's open lines balance once all their true partners are in. Its lines are offered to the stages first; whatever no stage
    # proves in a smaller group goes back into the group, which still balances because every group the stages take balances on its own.
    released: list[tuple[int, dict[str, Any], list[Line], list[Line]]] = []
    kept_groups: list[dict[str, Any]] = []
    grouped_views = views.get("grouped") or {}
    for position, group in enumerate(result.get("grouped_matches", [])):
        method = str(group.get("method") or "").lower()
        big = (max(group.get("left_count", 0), group.get("right_count", 0)) > cfg["combo_members"]
               or (group.get("left_count", 0) >= 2 and group.get("right_count", 0) >= 2))  # a many-to-many total is a day's balance, not a payment
        if not big and group.get("left_count", 0) + group.get("right_count", 0) >= 3 and all(id(r) in grouped_views for r in group.get("left_records", []) + group.get("right_records", [])):
            # one line against several: kept only when the party (or a reference) ties them together
            lone, many, lone_is_bank = ((group["right_records"][0], group["left_records"], True) if group.get("right_count") == 1 and group.get("left_count", 0) >= 2
                                        else (group["left_records"][0], group["right_records"], False) if group.get("left_count") == 1 and group.get("right_count", 0) >= 2 else (None, [], False))
            if lone is not None:
                lone_line = Line(grouped_views[id(lone)], "right" if lone_is_bank else "left", 0)
                others = [Line(grouped_views[id(r)], "left" if lone_is_bank else "right", 0) for r in many]
                tied = (all(party_agrees(lone_line.narration, o.party) for o in others) if lone_is_bank
                        else all(party_agrees(o.narration, lone_line.party) for o in others)) or all(lone_line.tokens & o.tokens for o in others)
                big = not tied
        if big and not any(w in method for w in ("cheque", "revers", "return", "cancel")) and all(id(r) in grouped_views for r in group.get("left_records", []) + group.get("right_records", [])):
            left_lines = [Line(grouped_views[id(r)], "left", 10**6 + position * 1000 + i) for i, r in enumerate(group["left_records"])]
            right_lines = [Line(grouped_views[id(r)], "right", 10**6 + position * 1000 + i) for i, r in enumerate(group["right_records"])]
            released.append((position, group, left_lines, right_lines))
        else:
            kept_groups.append(group)
    books_released = [x for _, _, ls, _ in released for x in ls]
    banks_released = [x for _, _, _, rs in released for x in rs]
    books = books + books_released
    banks = banks + banks_released
    by_day: dict[str, dict[int, list[Line]]] = {"left": defaultdict(list), "right": defaultdict(list)}
    by_token: dict[str, dict[str, list[Line]]] = {"left": defaultdict(list), "right": defaultdict(list)}
    for line in books + banks:
        if line.day is not None:
            by_day[line.side][line.day].append(line)
        for token in line.tokens:
            by_token[line.side][token].append(line)

    def span(side: str, low: int, high: int) -> list[Line]:
        return [x for d in range(low, high + 1) for x in by_day[side].get(d, ()) if not x.claimed]
    skipped_large = len(books) > cfg["max_free_lines"] or len(banks) > cfg["max_free_lines"]
    if skipped_large:
        notes.append(f"The grouping stages were skipped: {len(books)} book and {len(banks)} bank lines were still open, above the {cfg['max_free_lines']} limit.")
    groups: list[dict[str, Any]] = []
    pairs: list[dict[str, Any]] = []
    stage_log: Counter = Counter()

    def free(lines: list[Line]) -> list[Line]:
        return [x for x in lines if not x.claimed and x.day is not None]

    common_words: set[str] = set()
    df: Counter = Counter()
    for b in banks:
        for w in set(sig(b.narration)):
            df[w] += 1
    limit = max(40, round(len(banks) * 0.15))
    common_words = {w for w, n in df.items() if n >= limit}

    def strangers(bank_side: list[Line], book_side: list[Line]) -> bool:
        if max(len(bank_side), len(book_side)) > 3:
            return False
        for b in bank_side:
            for k in book_side:
                if party_agrees(b.narration, k.party) or name_held(b.narration, k.party, common_words):
                    return False
        return any(sig(k.party) for k in book_side) and any(all(stray_name(b.narration, k.party, common_words) for k in book_side) for b in bank_side)

    def points_elsewhere(line: Line, others: list[Line] | None, keep: list[Line]) -> bool:
        """The line carries a reference that another open line on the other side also carries: it has a partner of its own."""
        if not line.tokens:
            return False
        other_side = "right" if line.side == "left" else "left"
        return any(o not in keep and not o.claimed for token in line.tokens for o in by_token[other_side].get(token, ()))

    def claim(stage: str, label: str, reason: str, books_in: list[Line], banks_in: list[Line], evidence: list[str]) -> None:
        for x in books_in + banks_in:
            x.claimed = True
        left_total = round(sum(x.cents for x in books_in) / 100, 2)
        right_total = round(sum(x.cents for x in banks_in) / 100, 2)
        days = sorted(x.view["date"] for x in books_in + banks_in)
        groups.append({"date": (banks_in or books_in)[0].view["date"], "category": "Grouped exact total — transaction allocation review", "method": label,
                       "left_count": len(books_in), "right_count": len(banks_in), "left_total": left_total, "right_total": right_total,
                       "variance": round(left_total - right_total, 2), "left_records": [x.view["row"] for x in books_in],
                       "right_records": [x.view["row"] for x in banks_in], "stage": stage, "stage_label": label,
                       "review_status": "REVIEW_REQUIRED", "confirmation_required": True, "review_reason": reason,
                       "evidence": evidence, "date_span": [days[0], days[-1]]})
        stage_log[stage] += 1

    # Stage: cheque number and amount (a cheque number is a reference of its own).
    book_by_chq: dict[str, list[Line]] = defaultdict(list)
    bank_by_chq: dict[str, list[Line]] = defaultdict(list)
    for k in free(books):
        for key in k.chq:
            book_by_chq[key].append(k)
    for b in free(banks):
        for key in b.chq:
            bank_by_chq[key].append(b)
    for key in sorted(set(book_by_chq) & set(bank_by_chq)):
        ks = [k for k in book_by_chq[key] if not k.claimed]
        bs = [b for b in bank_by_chq[key] if not b.claimed and not RETURN_WORDS.search(b.narration)]
        same = [(k, b) for k in ks for b in bs if k.cents == b.cents and k.gap(b) <= cfg["cheque_window_days"]]
        if len(same) != 1 or len(ks) != 1 or len(bs) != 1:
            continue
        k, b = same[0]
        k.claimed = b.claimed = True
        exact = k.view["date"] == b.view["date"]
        pairs.append({"match_type": "cheque_number_and_amount", "category": "Reference Matched" if exact else "Date Mismatch", "reference": f"CHQ {key}",
                      "left_amount": k.cents / 100, "right_amount": b.cents / 100, "variance": 0.0, "left": k.view["row"], "right": b.view["row"],
                      "left_date": k.view["date"], "right_date": b.view["date"], "stage": "cheque_number", "stage_label": "Cheque number and amount",
                      "confirmation_required": not exact, "review_status": "CONFIRMED" if exact else "REVIEW_REQUIRED",
                      "review_reason": "" if exact else f"Cheque number and amount agree; the dates are {k.gap(b)} day(s) apart (presentation time)."})
        stage_log["cheque_number"] += 1

    if not skipped_large:
        # Stage: amounts written into a book narration "(236100+14966+3000)" or "236*4=944".
        for k in sorted(free(books), key=lambda x: (-abs(x.cents), x.order)):
            if over_budget():
                break
            if k.claimed:
                continue
            for expression in re.findall(r"\(([^()]*\d[^()]*)\)|(\d[\d,.]*(?:\s*[+*]\s*\d[\d,.]*)+)", k.narration):
                text = expression[0] or expression[1]
                parts: list[int] | None = None
                multiplied = re.fullmatch(r"\s*([\d,]+(?:\.\d+)?)\s*\*\s*(\d+)\s*(?:=\s*[\d,.]+)?\s*", text)
                if multiplied:
                    unit = int(round(float(multiplied.group(1).replace(",", "")) * 100))
                    parts = [unit] * int(multiplied.group(2))
                elif "+" in text:
                    try:
                        parts = [int(round(float(p.replace(",", "")) * 100)) for p in re.split(r"\s*\+\s*", text.strip())]
                    except ValueError:
                        parts = None
                if not parts or len(parts) < 2 or len(parts) > 12 or any(p < 10000 for p in parts):
                    continue
                if sum(parts) != abs(k.cents):
                    continue
                chosen: list[Line] = []
                ok = True
                for amount in parts:
                    pool = [b for b in span("right", k.day - 31, k.day + 31) if b not in chosen and b.sign == k.sign and abs(b.cents) == amount]
                    if not pool:
                        ok = False
                        break
                    pool.sort(key=lambda b: (abs(b.day - k.day), b.order))
                    chosen.append(pool[0])
                if ok and not any(points_elsewhere(b, None, [k]) for b in chosen):
                    claim("narration_components", "Amounts written in the book narration (several bank lines, one entry)",
                          "Every amount written in the book narration was found as its own bank line and they add up to the entry, but the clerk's note was not checked against documents.",
                          [k], chosen, [f"Book narration: {k.narration[:160]}", f"Components: {', '.join(_money(p) for p in parts)}"])
                    break

        # Stage: one bank line, several book entries (BOTS pass 11).
        for window, need_party in ((0, False), (2, False), (7, False), (cfg["party_window_days"], True), (cfg["outer_window_days"], True)):
            if over_budget():
                break
            open_banks = sorted([b for b in free(banks) if abs(b.cents) >= cfg["bulk_min"] * 100], key=lambda x: (-abs(x.cents), x.order))
            for b in open_banks:
                if over_budget():
                    break
                if b.claimed or RETURN_WORDS.search(b.narration):
                    continue
                near = [k for k in span("left", b.day - window, b.day + window) if k.sign == b.sign and abs(k.cents) < abs(b.cents)
                        and not points_elsewhere(k, None, [b])]
                if len(near) < 2:
                    continue
                agreeing = [k for k in near if party_agrees(b.narration, k.party)]
                use = agreeing if need_party else (agreeing if len(agreeing) >= 2 else near)
                if len(use) < 2:
                    continue
                use = sorted(use, key=lambda k: (b.gap(k), k.order))
                best, tie, _ = combo_search(use, b.cents, int(cfg["combo_cap"]), int(cfg["combo_members"]), lambda k: b.gap(k))
                if best and not tie and not (use is not agreeing and strangers([b], best)):
                    by_party = use is agreeing
                    claim("bank_line_many_books", "One bank line, several book entries" + (" (same party)" if by_party else " (nearby dates)"),
                          "The book entries add up to the bank line exactly" + (" and the party name agrees." if by_party else " within a few days, with no party name to confirm it.")
                          + " The group total does not show which entry belongs to which payment.",
                          best, [b], [f"Window: {window} day(s)", "Party agrees on the narration" if by_party else "Party not confirmed"])

        # Stage: one book entry, several bank lines (BOTS pass 12 and part payments).
        for k in sorted([x for x in free(books) if abs(x.cents) >= 10000], key=lambda x: (-abs(x.cents), x.order)):
            if over_budget():
                break
            if k.claimed:
                continue
            mine = list({id(b): b for t in k.tokens for b in by_token["right"].get(t, ()) if not b.claimed}.values())
            pool = [b for b in span("right", k.day - int(cfg["part_window_days"]), k.day + int(cfg["part_window_days"])) if b.sign == k.sign and abs(b.cents) < abs(k.cents)
                    and not points_elsewhere(b, None, [k]) and not RETURN_WORDS.search(b.narration)]
            if len(pool) < 2 or len(pool) > 400:
                continue
            agreeing = [b for b in pool if party_agrees(b.narration, k.party)]
            if len(agreeing) >= 2:
                sets = [agreeing]
            else:
                families: dict[str, list[Line]] = defaultdict(list)
                for b in pool:
                    family = re.sub(r"[^A-Z]", "", (b.narration.split() or [""])[0].upper())[:6]
                    if len(family) >= 3:
                        families[family].append(b)
                sets = [f for f in families.values() if len(f) >= 2]
            best_set, best_cost, tie, best_signature = None, float("inf"), False, None
            for use in sets:
                for start in sorted({b.day for b in use}, key=lambda d: abs(d - k.day)):
                    window = sorted([b for b in use if start <= b.day <= start + cfg["component_span_days"]], key=lambda b: (b.gap(k), b.order))
                    if len(window) < 2:
                        continue
                    found, found_tie, cost = combo_search(window, k.cents, int(cfg["part_cap"]), int(cfg["part_members"]), lambda b: b.gap(k))
                    if not found or found_tie:
                        continue
                    signature = tuple(sorted(b.order for b in found))
                    if cost < best_cost:
                        best_set, best_cost, tie, best_signature = found, cost, False, signature
                    elif cost == best_cost and signature != best_signature:
                        tie = True
            if not best_set or tie:
                continue
            if mine and not any(b in mine for b in best_set):
                continue
            if not mine and strangers(best_set, [k]):
                continue
            by_party = sets and sets[0] is agreeing
            claim("book_entry_many_bank_lines", "One book entry, several bank lines" + (" (same party)" if by_party else " (same kind of payment)"),
                  "The bank lines, within two days of each other, add up to the book entry exactly" + (" and the party name agrees." if by_party else "; no party name confirms it.")
                  + " Check that they are parts of the same payment.",
                  [k], best_set, ["Party agrees on the narration" if by_party else "Same first word of the narration", f"Lines within {cfg['component_span_days']} days of each other"])

        # Stage: part payments (BOTS "Finding part payments"): one book entry of Rs 1,000 or more paid in exactly two bank lines of the same kind.
        for k in sorted([x for x in free(books) if abs(x.cents) >= 100000], key=lambda x: (-abs(x.cents), x.order)):
            if over_budget():
                break
            if k.claimed:
                continue
            kind = lambda b: re.sub(r"[^A-Z]", "", (b.narration.split() or [""])[0].upper())[:4]  # noqa: E731
            mine = list({id(b): b for t in k.tokens for b in by_token["right"].get(t, ()) if not b.claimed}.values())
            pool = [b for b in span("right", k.day - 1, k.day + 5) if b.sign == k.sign and abs(b.cents) < abs(k.cents)
                    and not points_elsewhere(b, None, [k]) and not RETURN_WORDS.search(b.narration) and (not mine or b in mine)]
            if len(pool) < 2 or len(pool) > 80:
                continue
            hits = []
            for i in range(len(pool)):
                for j in range(i + 1, len(pool)):
                    gap = pool[i].cents + pool[j].cents - k.cents
                    if abs(gap) < 100 and kind(pool[i]) == kind(pool[j]) and (mine or not strangers([pool[i], pool[j]], [k])) \
                            and (gap == 0 or mine or (name_held(pool[i].narration, k.party, common_words) and name_held(pool[j].narration, k.party, common_words))):
                        hits.append((pool[i], pool[j]))
            if len(hits) != 1:
                continue
            claim("part_payments", "Part payments: one book entry paid in two bank lines",
                  "Two bank lines of the same kind, within a few days of the entry, add up to it" + (" exactly." if hits[0][0].cents + hits[0][1].cents == k.cents else " to within one rupee.")
                  + " Check that they are parts of one payment.", [k], list(hits[0]), ["Same first word of the narration", "Only one such pair exists"])

        # Stage: deposit batches (BOTS "Finding deposit batches"): consecutive receipts adding up to one unitemised bank credit.
        def serial(k: Line) -> int:
            found = re.search(r"(\d+)(?!.*\d)", str(k.view.get("voucher") or ""))
            return int(found.group(1)) if found else 0
        for b in sorted([x for x in free(banks) if x.cents >= cfg["deposit_min"] * 100], key=lambda x: (-x.cents, x.order)):
            if over_budget():
                break
            if b.claimed or RETURN_WORDS.search(b.narration) or CHEQUE_BATCH.search(b.narration):
                continue
            if [w for w in ptoks(b.narration) if w not in BANK_WORDS and w not in UNITEMISED_WORDS]:
                continue  # the narration names somebody: that belongs to the party stages, not to a blind search
            window = sorted([k for k in span("left", b.day - int(cfg["deposit_back_days"]), b.day + int(cfg["deposit_forward_days"])) if k.sign == b.sign
                             and not points_elsewhere(k, None, [b])], key=lambda k: (k.day, serial(k), k.order))
            if len(window) < 3:
                continue
            target = b.cents
            solutions: list[tuple[int, int, int, list[int]]] = []
            for a in range(len(window)):
                running = 0
                for z in range(a, min(len(window), a + 80)):
                    running += window[z].cents
                    count = z - a + 1
                    excess = running - target
                    if count >= 3 and excess == 0:
                        solutions.append((a, z, 0, []))
                    elif count >= 3 and 0 < excess <= target * 0.4:
                        for q in range(a, z + 1):
                            if window[q].cents == excess:
                                solutions.append((a, z, 1, [q]))
                    if excess > target * 0.4:
                        break
            if not solutions:
                for a in range(len(window)):
                    running = 0
                    for z in range(a, min(len(window), a + 80)):
                        running += window[z].cents
                        excess = running - target
                        if excess <= 0 or z - a + 1 < 4:
                            continue
                        if excess > target * 0.3:
                            break
                        seen: dict[int, int] = {}
                        for q in range(a, z + 1):
                            if (excess - window[q].cents) in seen and seen[excess - window[q].cents] != q:
                                solutions.append((a, z, 2, [seen[excess - window[q].cents], q]))
                            seen[window[q].cents] = q
            if not solutions:
                continue
            score = lambda s: (len(s[3]), abs(b.day - window[s[1]].day), s[0])  # noqa: E731
            solutions.sort(key=score)
            top = [s for s in solutions if score(s) == score(solutions[0])]
            if len(top) > 1:
                continue
            a, z, _, left_out = top[0]
            members = [window[i] for i in range(a, z + 1) if i not in left_out]
            if len(members) < 3:
                continue
            claim("deposit_batch", "Cheque deposit batch: consecutive receipts added up to one bank credit",
                  "Receipts booked in order add up to this credit exactly" + (f" once {len(left_out)} receipt(s) are left out (not yet cleared or returned)." if left_out else ".")
                  + " Obtain the deposit slip; the total does not show which cheques were in the deposit.",
                  members, [b], [f"Receipts dated {members[0].view['date']} to {members[-1].view['date']}", f"{len(left_out)} receipt(s) left out" if left_out else "Nothing left out"])

    # Put what the stages did not take back into the groups it was released from.
    rebuilt: dict[int, dict[str, Any]] = {}
    for position, group, left_lines, right_lines in released:
        left_rest = [x for x in left_lines if not x.claimed]
        right_rest = [x for x in right_lines if not x.claimed]
        taken = len(left_lines) + len(right_lines) - len(left_rest) - len(right_rest)
        if not taken:
            rebuilt[position] = group
        elif left_rest and right_rest:
            left_total = round(sum(x.cents for x in left_rest) / 100, 2)
            right_total = round(sum(x.cents for x in right_rest) / 100, 2)
            rebuilt[position] = {**group, "left_records": [x.view["row"] for x in left_rest], "right_records": [x.view["row"] for x in right_rest],
                                 "left_count": len(left_rest), "right_count": len(right_rest), "left_total": left_total, "right_total": right_total,
                                 "variance": round(left_total - right_total, 2), "reduced_by_stages": taken}
        else:
            for x in left_rest:
                result.setdefault("unmatched_left", []).append(x.view["row"])
            for x in right_rest:
                result.setdefault("unmatched_right", []).append(x.view["row"])
    if released:
        final_groups = []
        kept = iter(kept_groups)
        released_positions = {position for position, *_ in released}
        for position in range(len(kept_groups) + len(released)):
            if position in released_positions:
                if position in rebuilt:
                    final_groups.append(rebuilt[position])
            else:
                final_groups.append(next(kept))
        result["grouped_matches"] = final_groups
        stage_log["oversized_groups_reduced"] = sum(1 for p, g in rebuilt.items() if g.get("reduced_by_stages"))
    # Apply to the result.
    claimed_left = {id(x.view["row"]) for x in books if x.claimed}
    claimed_right = {id(x.view["row"]) for x in banks if x.claimed}
    result["unmatched_left"] = [r for r in result.get("unmatched_left", []) if id(r) not in claimed_left]
    result["unmatched_right"] = [r for r in result.get("unmatched_right", []) if id(r) not in claimed_right]
    result["verification_candidates"] = [q for q in result.get("verification_candidates", [])
                                         if id(q.get("left")) not in claimed_left and id(q.get("right")) not in claimed_right]
    if pairs:
        result.setdefault("pass1_reference_matches", []).extend(pairs)
        dated = [m for m in pairs if m["category"] == "Date Mismatch"]
        result.setdefault("date_mismatches", []).extend(dated)
        for m in dated:
            result["verification_candidates"].append({
                "left_row_number": m["left"].get("source_row", m["left"].get("__source_row__")), "right_row_number": m["right"].get("source_row", m["right"].get("__source_row__")),
                "status": "REVIEW_REQUIRED", "confidence": 0.95, "criteria": ["cheque number", "amount"], "matching_combinations": ["cheque number + amount, dates differ"],
                "left_date": m["left_date"], "right_date": m["right_date"], "left_amount": m["left_amount"], "right_amount": m["right_amount"], "amount_variance": 0.0,
                "narration_similarity": None, "left_narration": str(next((v["narration"] for v in views["left"] if v["row"] is m["left"]), "")),
                "right_narration": str(next((v["narration"] for v in views["right"] if v["row"] is m["right"]), "")), "left": m["left"], "right": m["right"]})
    result.setdefault("grouped_matches", []).extend(groups)
    summary = result.setdefault("summary", {})
    if groups or pairs:
        summary["unmatched_left"] = len(result["unmatched_left"])
        summary["unmatched_right"] = len(result["unmatched_right"])
        summary["grouped_date_total_matches"] = len(result["grouped_matches"])
        summary["grouped_left_rows"] = sum(g.get("left_count", 0) for g in result["grouped_matches"])
        summary["grouped_right_rows"] = sum(g.get("right_count", 0) for g in result["grouped_matches"])
        summary["matched_by_reference"] = len(result.get("pass1_reference_matches", []))
        summary["reference_exact_matches"] = sum(m["category"] == "Reference Matched" for m in result.get("pass1_reference_matches", []))
        summary["date_mismatches"] = len(result.get("date_mismatches", []))
        summary["review_candidate_pairs"] = len(result["verification_candidates"])

    result["additional_stages"] = {
        "settings": {k: cfg[k] for k in DEFAULTS},
        "matches": sum(stage_log.values()), "by_stage": dict(stage_log), "notes": notes, "differences_from_reference": DIFFERENCES,
        "reconciling_items": _reconciling_items(result, views, cfg),
    }
    return result


def _reconciling_items(result: dict[str, Any], views: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """Describe the lines still open and prove the difference between the two totals is the sum of its parts."""
    open_left = {id(r) for r in result.get("unmatched_left", [])}
    open_right = {id(r) for r in result.get("unmatched_right", [])}
    known = {id(v["row"]): v for v in list(views["left"]) + list(views["right"])}
    known.update(views.get("grouped") or {})
    views = {**views, "left": [known[id(r)] for r in result.get("unmatched_left", []) if id(r) in known],
             "right": [known[id(r)] for r in result.get("unmatched_right", []) if id(r) in known]}
    period = views.get("period", {}).get("right") or ["", ""]
    start, end = period
    bank_only, books_only = [], []
    for v in views["right"]:
        if id(v["row"]) not in open_right or v.get("amount") is None:
            continue
        text = v.get("narration") or ""
        kind = ("Bank charge or tax" if CHARGE_WORDS.search(text) else "Interest, TDS or similar" if INTEREST_WORDS.search(text)
                else "Returned or reversed item" if RETURN_WORDS.search(text) else "No book entry found")
        explain = {"Bank charge or tax": "The bank debited a charge or tax the books do not show; post it or confirm it is booked elsewhere.",
                   "Interest, TDS or similar": "Interest or tax deducted by the bank with no book entry; confirm and post it.",
                   "Returned or reversed item": "A return or reversal on the statement with no book entry; check whether the books still carry the original.",
                   "No book entry found": "Not recorded in the books, or recorded under another amount or date; investigate."}[kind]
        bank_only.append({"source_row": v["source_row"], "date": v["date"], "amount": v["amount"], "narration": text, "class": kind, "explanation": explain})
    for v in views["left"]:
        if id(v["row"]) not in open_left or v.get("amount") is None:
            continue
        day = v.get("date") or ""
        if start and end and day:
            if day < start or day > end:
                kind, explain = "Outside the statement period", "Dated before or after the statement; it cannot clear in this statement."
            else:
                try:
                    near_end = (date.fromisoformat(end) - date.fromisoformat(day)).days <= cfg["clear_window_days"]
                except ValueError:
                    near_end = False
                if near_end and v["amount"] < 0:
                    kind, explain = "Outstanding at the period end", "A payment booked in the last days of the period that the bank has not yet paid (for example an unpresented cheque)."
                elif near_end:
                    kind, explain = "In transit at the period end", "A receipt booked in the last days of the period that the bank has not yet credited."
                else:
                    kind, explain = "Booked, not on the statement", "Booked well before the period end with no bank line; investigate (missing, wrong amount or date, or cancelled)."
        else:
            kind, explain = "Booked, not on the statement", "No bank line found; investigate."
        books_only.append({"source_row": v["source_row"], "date": day, "amount": v["amount"], "narration": v.get("party") or v.get("narration") or "", "class": kind, "explanation": explain})
    summary = result.get("summary", {})
    matched_difference = 0.0
    for key in ("pass1_reference_matches", "pass2_date_amount_matches", "pass3_amount_only_matches"):
        matched_difference += sum(float(m.get("variance") or 0) for m in result.get(key, []))
    matched_difference += sum(float(g.get("variance") or 0) for g in result.get("grouped_matches", []))
    books_open = round(sum(i["amount"] for i in books_only), 2)
    bank_open = round(sum(i["amount"] for i in bank_only), 2)
    total_difference = float(summary.get("signed_total_variance") or 0.0)
    return {"bank_only": bank_only, "books_only": books_only,
            "proof": {"books_total": summary.get("left_signed_total"), "bank_total": summary.get("right_signed_total"), "total_difference": total_difference,
                      "books_open_total": books_open, "bank_open_total": bank_open, "matched_differences": round(matched_difference, 2),
                      "unexplained": round(total_difference - (books_open - bank_open + matched_difference), 2)}}
