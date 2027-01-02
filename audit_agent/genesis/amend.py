"""A workbook that was made from a plan, changed after the user has looked at it.

What the workbook was made of (the plan, the program of every table, the figures the user corrected) is kept with the conversation.
A correction changes that, never the finished figures alone: a figure that is copied from one cell of the client's file is put right
in the program's copy of that cell and every table is worked out again; another column, condition or order is a change of the plan;
a figure the user gives for a sum of many entries stands where it was put, and the reply says that the file adds up to something
else. The same checks as for a new workbook run on the result, and every figure that came out differently goes on the revision log.
"""

from __future__ import annotations

import copy
import re
import shutil
import tempfile
from datetime import date
from pathlib import Path
from typing import Any, Callable, Sequence

import pandas as pd
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from audit_agent.genesis import blanks, checker, intent, paper, planner, removal, rules, runner, tracing, when, wording
from audit_agent.genesis.evidence import Evidence, Frame, idkey
from audit_agent.genesis.gateway import Gateway, GatewayError
from audit_agent.genesis.planner import Ask, Plan
from audit_agent.genesis.xlformula import Evaluator
from audit_agent.workpapers import corrections, pack, revision
from audit_agent.workpapers.corrections import Change, Check, Figure, Look, Setting, Unclear, shown

ENGINE = "plan"
_BY_HAND = re.compile(r"\b(?:confirm\w*|remarks?|comments?|notes?|ref\w*|sign\w*|initials?|status|checked|prepared|reviewed|vouch\w*|tick\w*|response|reply|explanation|reason)\b", re.I)


def remembered(plan: Plan, made: Sequence[runner.Made], book: paper.Paper, *, request: str, evidence: Sequence[str], ends: Any, client: str, period: str) -> dict[str, Any]:
    """Everything a later correction needs, as plain data."""
    from dataclasses import asdict
    state = revision.fresh(ENGINE, request, evidence)
    state["looks"] = [{"type": "look", **asdict(look)} for look in plan.looks]
    return {**state, **_made_of(plan, made, book), "set": [], "ends": f"{ends:%Y-%m-%d}" if ends else "", "client": client, "period": period}


def _made_of(plan: Plan, made: Sequence[runner.Made], book: paper.Paper) -> dict[str, Any]:
    return {"plan": planner.to_data(plan),
            "made": {m.sheet.name: {"code": m.code, "decided": m.decided, "plain": m.plain, "answered": m.answered, "written": m.written, "doubts": [f for f in m.faults if "second reading" in f]} for m in made if m.table is not None and m.code},
            "placed": {m.sheet.name: {"sheet": p.sheet, "header": p.header, "first": p.first, "last": p.last, "total": p.total, "columns": p.columns} for m, p in book.placed}}


class Amended(revision.Revision):
    """One message of corrections on a workbook made from a plan. ``folder`` holds the client's files."""

    def __init__(self, path: Path, state: dict[str, Any], folder: Path, *, gateway: Gateway | None = None, engagement_id: str = "", stopped: Callable[[], bool] = lambda: False, **more: Any) -> None:
        super().__init__(path, state, lambda *_: None, lambda _: [], **more)
        self.gateway, self.engagement_id, self.stopped = gateway or Gateway(), engagement_id, stopped
        self.remade = False                              # whether the tables were made and checked anew
        self.asked_now = ""                              # the message whose change of the tables is being carried out
        self.evidence = Evidence(folder, quick=True)
        self.plan = planner.from_data(self.state["plan"])
        blanks.dashes(list(self.evidence.frames.values()), self.plan.request)
        self.reply = ""
        self._made: list[runner.Made] | None = None

    # ------------------------------------------------------------------------------------ the tables behind the workbook
    @property
    def ends(self) -> Any:
        return date.fromisoformat(self.state["ends"]) if self.state["ends"] else None

    def _corrected(self) -> list[Frame]:
        """The tables of the client's files with the figures the user corrected."""
        for c in self.state["corrected"]:
            for f in self.evidence.frames.values():
                column = next((k for k, letter in f.letters.items() if letter == get_column_letter(c["col"])), None)
                if column and f.source == f"{c['file']} › {c['sheet']}":
                    f.df.loc[f.df["_row"] == c["row"], column] = c["new"]
        return [*self.evidence.frames.values(), *planner.shared(self.evidence.frames).values()]

    def _tables(self, plan: Plan, anew: Sequence[str] = ()) -> list[runner.Made]:
        """Every table of the plan: worked out again by the program it was made with, or made ``anew``."""
        shown_, out = self._corrected(), []
        for sheet in plan.sheets:
            if self.stopped():
                raise runner.Stopped
            held = self.state["made"].get(sheet.name)
            made = runner.again(plan, sheet, held, shown_, self.evidence.files, self.ends) if held and sheet.name not in anew else None
            if made is None:
                self.log(f"Working out “{sheet.name}”…")
                made = runner.make_sheet(plan, sheet, shown_, self.evidence.files, self.ends, gateway=self.gateway, engagement_id=self.engagement_id, log=self.log, stopped=self.stopped,
                                         answered={k: v for h in self.state["made"].values() for k, v in h["answered"].items()})
            out.append(made)
        return out

    @property
    def tables(self) -> list[runner.Made]:
        """The tables as they stand in the workbook."""
        if self._made is None:
            self.log("Reading the workbook and the files behind it…")
            self._made = self._tables(self.plan)
            self._put(self._made)
        return self._made

    def _put(self, made: Sequence[runner.Made]) -> list[str]:
        """The figures the user gave for places of the tables, put there; what no longer has a place is returned."""
        lost = []
        for one in self.state["set"]:
            table = next((m for m in made if m.sheet.name == one["sheet"] and m.table is not None and one["column"] in m.table), None)
            rows = [n for n in range(len(table.table)) if all(_text(table.table[c].iloc[n]) == v for c, v in one["key"].items() if c in table.table)] if table is not None and table.table is not None else []
            if table is None or len(rows) != 1 or table.table is None:
                lost.append(f"your figure {shown(one['new'])} for “{one['column']}” of {_named(one)}: that row is no longer in the table")
                continue
            before = table.table.copy()
            table.table.at[rows[0], one["column"]] = one["new"]
            table.typed[(one["column"], rows[0])] = one["new"]
            lost += self._follow(table, before, one["column"], rows[0])
        return lost

    @staticmethod
    def _follow(made: runner.Made, before: pd.DataFrame, column: str, n: int) -> list[str]:
        """Columns that rest on a figure the user gave: worked out again where the rule is plain arithmetic, else named."""
        table, open_ = made.table, []
        assert table is not None
        kinds = {c.name: "number" for c in made.sheet.columns if tracing.is_figure(list(before[c.name])) or c.name == column}
        own = made.traces.get(column)
        for c in made.sheet.columns:
            got = made.traces.get(c.name)
            if c.name == column or got is None or got.kind in ("blank", "text") or got.template and f"{{{column}}}" in got.template:
                continue                                 # a live formula follows by itself
            if column in c.rule and (code := rules.expression(c.rule, {k: v for k, v in kinds.items() if k != c.name})):
                old, new = (pd.Series(eval(code, {"__builtins__": {}}, {"df": t.apply(pd.to_numeric, errors="coerce")})) for t in (before, table))   # noqa: S307 - arithmetic on columns, written by rules.py
                if (old - pd.to_numeric(before[c.name], errors="coerce")).abs().max() <= 0.01:
                    table[c.name] = [float(v) if v == v else None for v in new]
                    continue
            if column in c.rule or own is not None and own.source and own.source in (got.source, *re.findall(r"[^+*/()<>=]+", c.rule)) or own is not None and own.source and own.source in c.rule:
                if table[c.name].iloc[n] not in (None, 0) and got.kind != "copy":
                    open_.append(c.name)
        return [f"{', '.join(f'“{c}”' for c in open_[:6])} beside it still follow{'s' if len(open_) == 1 else ''} the entries of your file"] if open_ else []

    # ------------------------------------------------------------------------------------ finding a figure
    def _place(self, name: str) -> tuple[Any, dict[str, Any]] | None:
        held = self.state["placed"].get(name)
        title = self._now_called(held["sheet"]) if held else ""
        return (self.book[title], held) if held and title in self.book.sheetnames else None

    def _spots(self) -> list[revision.Spot]:
        if self._all is None:
            sums, out = Evaluator(self.book), []
            for name in self.state["placed"]:
                found = self._place(name)
                if found is None:
                    continue
                ws, at = found
                for r in [*range(at["first"], at["last"] + 1), *([at["total"]] if at["total"] else [])]:
                    label = " ".join(str(v) for c in at["columns"].values() if isinstance(v := ws.cell(r, c).value, str) and not v.startswith("="))
                    for c in at["columns"].values():
                        value = sums.safe(ws.title, f"{get_column_letter(c)}{r}")
                        empty = value in (None, "") and r != at["total"]
                        if empty or isinstance(value, (int, float)) and not isinstance(value, bool):
                            out.append(revision.Spot(ws.title, r, c, str(ws.cell(at["header"], c).value), label, 0.0 if empty else float(value), empty=empty))   # type: ignore[arg-type]
            self._all = out
        return self._all

    def _client_spots(self, file: str = "") -> list[revision.Spot]:
        out = []
        for f in self.evidence.frames.values():
            source, _, sheet = f.source.partition(" › ")
            if file and source != file:
                continue
            for c, kind in f.kinds.items():
                if kind == "number" and c in f.letters:
                    col = revision.column_index_from_string(f.letters[c])
                    out += [revision.Spot("", int(r["_row"]), col, c, " ".join(str(r[k]) for k, x in f.kinds.items() if x != "number" and r[k] == r[k] and r[k] is not None), float(r[c]), f.source,
                                          homes=[{"kind": "cell", "file": source, "sheet": sheet, "row": int(r["_row"]), "col": col}]) for _, r in f.df.iterrows() if isinstance(r[c], (int, float)) and r[c] == r[c]]
        return out

    def _homes(self, spot: revision.Spot) -> list[dict[str, Any]]:
        """The one cell of the client's file behind a figure, or the place itself for an empty cell and for a sum of many entries."""
        if spot.homes is None:
            spot.homes = self._home_of(spot)
        return spot.homes

    def _home_of(self, spot: revision.Spot) -> list[dict[str, Any]]:
        name = next(n for n in self.state["placed"] if self._now_called(self.state["placed"][n]["sheet"]) == spot.sheet)
        at = self.state["placed"][name]
        if spot.row == at["total"]:
            return []
        column, n = next(k for k, c in at["columns"].items() if c == spot.column), spot.row - at["first"]
        own = [{"kind": "own", "sheet": spot.sheet, "row": spot.row, "col": spot.column, "of": name, "column": column, "n": n}]
        if spot.empty:
            return own
        made = next(m for m in self.tables if m.sheet.name == name)
        got, f = made.traces.get(column), made.main
        rows = made.rows.of[n] if n < len(made.rows.of) else []
        if got is None or f is None or got.kind not in ("copy", "sum") or got.source not in f.letters or len(rows) != 1 or (column, n) in made.typed:
            return own
        source = str(f.df["_source"].iloc[rows[0]]) if "_source" in f.df else f.source
        file, _, sheet = source.partition(" › ")
        return [{"kind": "cell", "file": file, "sheet": sheet, "row": int(f.df["_row"].iloc[rows[0]]), "col": revision.column_index_from_string(f.letters[got.source])}]

    def _narrowed(self, f: Figure, pool: list[revision.Spot]) -> tuple[list[revision.Spot], str, bool]:
        """Empty cells are meant only when the message names their column ("the confirmation of SBI is 12,50,000")."""
        if not f.heading:
            clues = {c.rstrip("s") for c in f.clues}
            pool = [s for s in pool if not s.empty or clues & {w.rstrip("s") for w in wording.split(s.heading)}]
            heads = {s.heading: {w.rstrip("s") for w in wording.split(s.heading)} for s in pool}
            told = {h: sum(1 for c in clues & words if sum(c in w for w in heads.values()) == 1) for h, words in heads.items()}
            named = [h for h, n in told.items() if n]
            if len(named) == 1:                          # a word that stands in one heading only names that column
                pool = [s for s in pool if s.heading == named[0]]
        return super()._narrowed(f, pool)

    def _unit(self, home: dict[str, Any]) -> float:
        return 1.0

    def _raw(self, home: dict[str, Any], spot: revision.Spot) -> Any:
        return spot.value

    def _beside(self, home: dict[str, Any]) -> str:
        return ""

    def _worked_out(self, f: Figure, pool: list[revision.Spot]) -> Unclear:
        """A total follows the rows above it: which of them is wrong?"""
        spot = pool[0]
        rows = [s for s in self._spots() if (s.sheet, s.column) == (spot.sheet, spot.column) and self._homes(s)]
        text = f"{self._say(spot)} is the total of the rows above it. Which row is wrong, and what should it be?"
        few = rows if len(rows) <= 8 else []
        return Unclear(f.words, text, [f"{s.label[:40]} {shown(s.value)}" for s in few], "target", Figure(f.words, sheets=[spot.sheet], heading=spot.heading), [{"row": s.row} for s in few])

    # ------------------------------------------------------------------------------------ carrying the wishes out
    def _figures(self, wishes: list[Figure]) -> None:
        fixes: list[revision.Fix] = []
        for wish in wishes:
            found = self._resolve(wish)
            if isinstance(found, Unclear):
                self._wonder(found)
            elif not found.spot.empty and revision._same(found.old, found.new) and (found.old < 0) == (found.new < 0):
                self.result.said.append(f"{self._say(found.spot)}: it already shows that figure, so nothing was changed.")
            else:
                fixes.append(found)
        fixes = self._borne_out(fixes)
        ground = self.ground
        try:
            self._put_in(fixes)
        finally:
            self.ground = ground

    def _users_own(self, fix: revision.Fix) -> bool:
        home = fix.home
        return fix.spot.empty or home["kind"] == "own" and any(m.sheet.name == home.get("of") and (home.get("column"), home.get("n")) in m.typed for m in self.tables) \
            and any(s["sheet"] == home["of"] and s["column"] == home["column"] and s["was"] is None and _same_or_shown(s["new"], fix.old) for s in self.state["set"])

    def _put_in(self, fixes: list[revision.Fix]) -> None:
        if not fixes:
            return
        state, now = copy.deepcopy(self.state), self.tables
        for fix in fixes:
            home = {k: v for k, v in fix.home.items() if k not in ("kind", "old")}
            if fix.home["kind"] == "cell":
                earlier = next((c for c in state["corrected"] if all(c.get(k) == v for k, v in home.items())), None)
                if earlier:
                    earlier["new"] = fix.new
                else:
                    state["corrected"].append({**home, "new": fix.new, "was": fix.old})
                continue
            made = next(m for m in now if m.sheet.name == home["of"])
            assert made.table is not None
            key = {c.name: _text(made.table[c.name].iloc[home["n"]]) for c in made.sheet.columns if c.how != "leave blank" and c.name != home["column"] and not tracing.is_figure(list(made.table[c.name]))}
            state["set"] = [s for s in state["set"] if (s["sheet"], s["column"], s["key"]) != (home["of"], home["column"], key)]
            state["set"].append({"sheet": home["of"], "column": home["column"], "key": key, "new": fix.new, "was": None if self._users_own(fix) else fix.old, "words": fix.words})
        before = self._shown_now()
        self.state = state
        told = {(f.spot.sheet, f.spot.row, f.spot.column) for f in fixes}
        done = self._again(self.plan, [])
        for fix in fixes:
            spot = fix.spot
            name = ", ".join(x for x in (spot.label[:60], spot.heading) if x) or f"{get_column_letter(spot.column)}{spot.row}"
            cell = fix.home["kind"] == "cell"
            self._because(fix.wish)
            self._line(fix.words, f"Figure {'filled in' if spot.empty else 'corrected'}: {name}", (f"{self._where(spot)} (from {self._origin(fix.home)})" if spot.sheet else self._origin(fix.home)) if cell else self._where(spot), None if spot.empty else fix.old, fix.new)
            self.result.said.append(f"**{'Filled in' if spot.empty else 'Corrected'}:** {name}, {self._where(spot)}: {'' if spot.empty else shown(fix.old) + ' → '}**{shown(fix.new)}**."
                                    + (f" The client's file {fix.home['file']} is unchanged and still shows {self._client_says(fix)} ({self._origin(fix.home)})." if cell else ""))
        self._effects_of(before, fixes[0].words, told, [f for f in fixes if f.spot.sheet])
        self._totals(done)

    def _changes(self, wishes: list[Change]) -> None:
        """Another column, condition, order, sheet or chart: a change of the plan."""
        words = wishes[0].words
        told = wishes[0].asked.get("year_end")           # the answer to our own question: the balance sheet date and nothing else
        if (message := words if told else self._understood(wishes)) is None:
            return
        self.asked_now = "" if told else message
        ends = date.fromisoformat(told) if told else self._period_in(words)
        plan, left = self.plan, list(wishes)
        changed: list[tuple[str, str, Any, Any]] = []
        if ends is not None and (ends != self.ends or plan.assumed_end):
            changed.append(("Period counted to", "All sheets", f"{self.ends:%d-%m-%Y}" + (", taken by the program" if plan.assumed_end else "") if self.ends else "not named", f"{ends:%d-%m-%Y}"))
            plan = copy.deepcopy(plan)
            plan.assumed_end = False
            self.state["ends"], self.state["period"] = f"{ends:%Y-%m-%d}", f"Period ended {ends:%d-%m-%Y}"
            left = [w for w in left if not re.search(r"\bperiod|\byear.?end|\bup ?to\b|\btill\b|\bas (?:on|at)\b|\bcounted\b|\bend date", w.means, re.I)] if len(left) > 1 else []
        rest = []
        for wish in left:                                # a column nobody but the user can fill needs no model
            name = _by_hand(wish)
            there = next((c.name for s in plan.sheets for c in s.columns if name and {*idkey_words(name)} <= {*idkey_words(c.name)}), "")
            if there:
                self.result.said.append(f"The column “{there}” is already in the workbook. It is empty because your files do not hold it: tell me the figures or texts, and I put them in.")
            elif name:
                plan = copy.deepcopy(plan)
                sheet = next((s for s in plan.sheets if s.name in corrections.sheets_named(wish.words, [x.name for x in plan.sheets])), plan.sheets[0])
                sheet.columns.append(planner.Column(name, "leave blank"))
                changed.append((f"Column added: {name}", sheet.name, None, "left blank, to be filled in"))
            else:
                rest.append(wish)
        uncovered: list[str] = []
        if rest:
            try:
                new, _, other = planner.revise(plan, message, [Ask(w.part or w.words, w.means) for w in rest], self.evidence, gateway=self.gateway, engagement_id=self.engagement_id, ends=self.ends, log=self.log)
                plan, changed, uncovered = new, changed + other, new.uncovered
                self.result.said += [f"{line}, so nothing was changed there." for line in new.already]
            except GatewayError as problem:
                self.result.open.append(f"“{words}”: the local model could not be asked ({problem})")
        days = plan.days if told else when.follow(plan.days, words, self.ends)
        if days != plan.days and not rest:               # "only till 31 December": the day of the paper, and the entries up to it
            plan = copy.deepcopy(plan)
            plan.days, frames = days, self._corrected()
            for sheet in plan.sheets:
                when.into(sheet, plan, frames, self.ends)
            changed += [c for c in planner.differences(self.plan, plan) if c not in changed]
        self.result.open += [f"“{w}”: I could not carry this out in the workbook" for w in uncovered]
        if not changed:
            return
        before = self._shown_now()
        anew = [s.name for s in plan.sheets if not any(x == s or _same_program(x, s) for x in self.plan.sheets)]
        done = self._again(plan, anew)
        for what, where, was, now in changed:
            title = self.state["placed"].get(where, {}).get("sheet", where)
            self._line(words, what, self._now_called(title), was, now)
        self.result.said.append("**Changed:**\n" + "\n".join(f"- {what}" + (f" (“{where}”)" if len(plan.sheets) > 1 and where in {s.name for s in plan.sheets} and where not in what else "") + (f": {was} → {now}" if was and now else f": {now}" if now else "") for what, where, was, now in changed))
        self._effects_of(before, words, set(), [], quiet=True)
        self.reply = paper.reply(done)

    def _understood(self, wishes: list[Change]) -> str | None:
        """The message as it is to be carried out; None when the user has to be asked first whether rows are to go or to stay, or which ones."""
        asked = wishes[0].asked
        message = str(asked.get("message") or wishes[0].words)
        if asked and not asked["options"]:                 # "remove them": "the cash ones"
            message = message.replace(asked["words"], asked["answer"].rstrip(" ."), 1)
            for wish in wishes:
                wish.means, wish.part = message, ""
        text = when.plain(message)
        intent.hear(text, self.gateway, self.engagement_id, later=True)
        if asked and asked["options"]:
            removal.answer(text, asked["words"], asked["answer"], self.gateway, self.engagement_id, later=True)
            return message
        used = {t for s in self.plan.sheets for t in s.tables}
        open_ = removal.question(text, [f for f in self._corrected() if f.name in used], self.ends, later=True)
        if open_ is None:
            return message
        self._wonder(Unclear(wishes[0].words, open_.text, list(open_.options), "rows", Change(wishes[0].words, wishes[0].means, asked={"message": message, "words": open_.words, "options": bool(open_.options)})))
        self.result.rest += wishes[1:]
        return None

    def _period_in(self, words: str) -> Any:
        from audit_agent.workpapers.readers import period_end_in
        return period_end_in([words]) if re.search(r"\bperiod\b|\byear\b|\bas (?:on|at)\b|\bup ?to\b|\btill\b|\btak\b|\bFY\b|तक|अवधि|वर्ष", words, re.I) else None

    def _again(self, plan: Plan, anew: Sequence[str]) -> paper.Paper:
        """The workbook written again from the plan, with every change of the look and every line of the log it had."""
        made = self._tables(plan, anew)
        self.remade = True
        if self.asked_now:
            self.result.open += removal.not_shown(made, self.asked_now, self._corrected(), self.ends, later=True)
        lost = self._put(made)
        folder = Path(tempfile.mkdtemp(prefix="again-"))
        try:
            done = paper.write(folder / "again.xlsx", plan, made, client=self.state["client"], period=self.state["period"])
            if not done.placed:
                raise revision.NotPossible("; ".join(line for m in made for line in paper.open_points(m)) or "no table could be made")
            self.result.open += [*paper.verify(done), *(line for m in made for line in paper.open_points(m)), *(line for m in made for line in checker.refused(m, plan, self.ends, self._corrected(), done.ties)), *lost]
            book = load_workbook(done.path)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        lines = pack.read_log(self.book, self._now_called(pack.LOG))
        self.state |= _made_of(plan, made, done)
        self.state["renamed"] = {a: b for a, b in self.state["renamed"].items() if a in book.sheetnames or a == pack.LOG}
        if lines:
            pack.write_log(book, lines)
        for old, new in self.state["renamed"].items():
            if old in book.sheetnames:
                book[old].title = new
        self.book, self.plan, self._made, self._all = book, plan, made, None
        self.painted, self.expected = {}, []
        self._replay([ws.title for ws in book if ws.title != self._now_called(pack.LOG)])
        self._replay_rows(plan)
        return done

    def _replay_rows(self, plan: Plan) -> None:
        from audit_agent.workpapers import looks
        for one in self.state["looks"]:
            if one["type"] == "look" and one["part"] in ("row", "cell") and one["at"]:
                for name in one["sheets"] or [ws.title for ws in self.book if ws.title in self.state["placed"]]:
                    if name in self.book.sheetnames:
                        looks.apply(self.book[name], Look(**{k: v for k, v in one.items() if k != "type"}), looks.roles(self.book[name]))

    # ------------------------------------------------------------------------------------ what came out differently
    def _shown_now(self) -> dict[str, list[dict[str, Any]]]:
        """Every table as the reader sees it: for each row its texts and figures under their headings."""
        sums, out = Evaluator(self.book), {}
        for name in self.state["placed"]:
            found = self._place(name)
            if found:
                ws, at = found
                out[name] = [{"": r, **{k: sums.safe(ws.title, f"{get_column_letter(c)}{r}") for k, c in at["columns"].items()}} for r in [*range(at["first"], at["last"] + 1), *([at["total"]] if at["total"] else [])]]
        return out

    def _effects_of(self, before: dict[str, list[dict[str, Any]]], words: str, told: set[tuple[str, int, int]], fixes: Sequence[revision.Fix], quiet: bool = False) -> None:
        """Log every figure that came out differently."""
        after, count, said = self._shown_now(), 0, []
        for name, rows in after.items():
            old = {k: r for r in before.get(name, []) for k in [_row_key(r)]}
            found = self._place(name)
            assert found is not None
            ws, at = found
            for r in rows:
                was = old.get(_row_key(r))
                if was is None:
                    continue
                for k, value in r.items():
                    if not k or k not in was or (ws.title, was[""], at["columns"][k]) in told or not isinstance(value, (int, float)) and not isinstance(was[k], (int, float)) or value == was[k] \
                            or isinstance(value, (int, float)) and isinstance(was[k], (int, float)) and revision._same(float(value), float(was[k])):
                        continue
                    count += 1
                    if count <= revision._MOST:
                        label = _row_key(r)[0][:60]
                        self._line(words, f"Worked out again: {label}, {k}", f"{ws.title}, row {r['']}", was[k] if was[k] != "" else None, value if value != "" else None)
                        said.append(f"{label}, {k}: {_plain(was[k])} → {_plain(value)}")
        if count > revision._MOST:
            self._line(words, f"More figures were worked out again than the {revision._MOST} listed here", "All sheets")
        if count and not quiet:
            self.result.said.append("**Worked out again with it:**\n" + "\n".join(f"- {line}" for line in said[:6]) + (f"\n- and {count - 6} more, listed on the sheet “{pack.LOG}”" if count > 6 else ""))
        self.result.again += [n for n in after if count]
        for fix in fixes:                                # the cell itself, read back from the finished workbook
            spot = next((s for s in self._spots() if s.sheet == fix.spot.sheet and s.column == fix.spot.column and s.label == fix.spot.label and revision._same(s.value, fix.new)), None)
            if spot is None:
                self.result.open.append(f"{fix.spot.label} {fix.spot.heading}: the workbook does not show {shown(fix.new)}")
                continue
            self._expect(f"{fix.spot.label} {fix.spot.heading}", spot.sheet, spot.row, spot.column, fix.new)
            source = f" The client's file shows {self._client_says(fix)} ({self._origin(fix.home)})." if fix.home["kind"] == "cell" else "" if fix.spot.empty else f" The rows of the file give {shown(fix.old)}."
            self._comment(self.book[spot.sheet].cell(spot.row, spot.column), f"{'Given by you' if fix.spot.empty else 'Corrected'} on {self.now:%d/%m/%Y}.{source}")

    def _totals(self, done: paper.Paper) -> None:
        held = [t for t in done.ties if t["ties"]]
        changed = {(f.source, name) for c in self.state["corrected"] for f in self.evidence.frames.values() if f.source == f"{c['file']} › {c['sheet']}" for name, letter in f.letters.items() if letter == get_column_letter(c["col"])}
        lines = [f"- {t['column']}: {tracing.money(t['paper'])} agrees with " + (f"“{t['of']}” " if t["of"] else "the number of rows ") + f"in {t['where']} (rows {t['rows']})" + (", with your correction" if (t["where"], t["of"]) in changed else "") for t in held[:4]]
        if lines:
            self.result.said.append("**Held against your file again:**\n" + "\n".join(lines))

    # ------------------------------------------------------------------------------------ kinds of wishes other workbooks have
    def _checks(self, wishes: list[Check]) -> None:
        return None                                      # turned into changes of the plan before they come here

    def _settings(self, wishes: list[Setting]) -> None:
        return None


def _same_or_shown(given: Any, held: float) -> bool:
    return isinstance(given, (int, float)) and revision._same(float(given), held)


def _same_program(old: planner.Sheet, new: planner.Sheet) -> bool:
    """Whether the program of a table still fits: columns were only taken out, put in another place or left blank, or the order changed."""
    mine = {c.name: c for c in old.columns}
    return idkey(old.name) == idkey(new.name) and (old.tables, old.each_row, old.only) == (new.tables, new.each_row, new.only) and not (old.first and old.first != new.first and not new.first) \
        and all(c.how == "leave blank" or mine.get(c.name) == c for c in new.columns)


def idkey_words(name: str) -> list[str]:
    return [w for w in wording.split(name) if w not in ("the", "a", "an", "of", "for", "column", "per", "as")]


def _by_hand(wish: Change) -> str:
    """The name of a column that only the user can fill ("add a column for the confirmation"), else empty."""
    m = re.match(r"(?:please\s+)?(?:also\s+)?(?:add|include|insert|put|missed|need|give|show|keep)\b.*?\bcolumns?\b\s*(?:for|with|of|called|named|showing|containing)?\s*(?:the\s+|a\s+|an\s+)?(.*)$|"
                 r"(?:please\s+)?(?:add|include|insert|put|missed|need)\s+(?:the\s+|a\s+|an\s+)?(?:missed\s+|missing\s+)?(.+?)\s+columns?$", wish.means.strip(" ."), re.I)
    name = " ".join((m.group(1) or m.group(2) or "").split()) if m else ""
    return name[:1].upper() + name[1:] if name and len(name.split()) <= 5 and _BY_HAND.search(name) and not re.search(r"\d|\b(?:and|if|whether|between|minus|less|percent\w*|date)\b", name, re.I) else ""


def _text(value: Any) -> str:
    if value is None or value != value:
        return ""
    return f"{value:%Y-%m-%d}" if isinstance(value, (pd.Timestamp, date)) else str(value)


def _named(one: dict[str, Any]) -> str:
    return next((v for v in one["key"].values() if v), "a row")


def _row_key(row: dict[str, Any]) -> tuple[str, ...]:
    return tuple(_text(v) for k, v in row.items() if k and not isinstance(v, (int, float)) and v not in (None, "")) or (f"row {row['']}",)


def _plain(value: Any) -> str:
    return "empty" if value in (None, "") else shown(float(value)) if isinstance(value, (int, float)) else str(value)
