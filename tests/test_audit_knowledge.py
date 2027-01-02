"""What the library knows about auditing, how it finds it, and that an answer without a file cites it or says that nothing was found."""

import datetime as dt
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent)]
import test_phase_a as base  # noqa: E402
from test_one_brain_path import Paths  # noqa: E402
from test_planner import PAGE  # noqa: E402

from audit_agent.agent.knowledge import KnowledgeStore  # noqa: E402
from audit_agent.agent.rag import LocalAuditRAG, bm25  # noqa: E402
from audit_agent.genesis import agents, gateway, knowledge  # noqa: E402
from audit_agent.genesis.contracts import AgentResult, Finding, Status, TaskContract  # noqa: E402


def titles(question, **more):
    return [n.title for n in knowledge.passages(question, **more)]


class Catalogue(unittest.TestCase):
    def test_it_holds_what_was_asked_for(self):
        entries = knowledge.CATALOGUE["audit"]["entries"]
        have = {e["called"] for e in entries}
        want = {f"sa {n}" for n in (200, 210, 230, 240, 250, 300, 315, 320, 330, 450, 500, 505, 520, 530, 540, 550, 560, 570, 580, 600, 610, 620, 700, 701, 705, 706, 710, 720)}
        want |= {f"caro {n}" for n in range(1, 22)} | {f"division {n}" for n in (1, 2, 3)} | {f"section {n}" for n in (128, 129, 134, 139, 143, 147, 177, 186, 188)}
        self.assertEqual(want - have, set())
        self.assertEqual(len(have), len(entries))

    def test_it_holds_titles_and_no_text_of_a_standard(self):
        for e in knowledge.CATALOGUE["audit"]["entries"]:
            self.assertLessEqual(set(e), {"reference", "title", "words", "body", "called", "areas"})
            self.assertLess(len(e["title"].split()), 26, e["reference"])
            self.assertIn(e["body"], knowledge.CATALOGUE["audit"]["issuers"])


    def test_every_clause_of_caro_has_its_content_and_its_source(self):
        clauses = {n.called[0]: n for n in knowledge._audit() if n.called[0].startswith("caro ")}
        self.assertEqual({c for c, note in clauses.items() if note.text}, {f"caro {n}" for n in range(1, 22)})
        for n in range(1, 22):
            note = clauses[f"caro {n}"]
            self.assertEqual(note.authority, "method", n)
            self.assertRegex(note.source, r"^clause \([ivx]+\) of CARO 2020, MCA notification S\.O\. 849\(E\), 25 Feb 2020$", n)
            self.assertTrue(20 < len(note.text.split()) and len(note.text) <= 900, n)          # the model is shown 900 letters of a note
        for n, letters in {1: "abcde", 2: "ab", 3: "abcdef", 7: "ab", 9: "abcdef", 10: "ab", 11: "abc", 12: "abc", 14: "ab", 16: "abcd", 20: "ab"}.items():
            self.assertEqual("".join(x for x in "abcdefg" if f"({x})" in clauses[f"caro {n}"].text), letters, n)
        for n, facts in {1: ("10%", "registered valuer", "1988"), 2: ("10%", "five crore", "quarterly"), 3: ("ninety days", "2(76)"), 4: ("185", "186"), 5: ("73 to 76",), 6: ("148(1)",), 7: ("six months", "forum"), 8: ("1961",),
                         10: ("42", "62"), 11: ("143(12)", "ADT-4"), 12: ("1:20", "ten per cent"), 13: ("177", "188"), 15: ("192",), 16: ("45-IA",), 19: ("one year",), 20: ("six months", "135(5)", "135(6)")}.items():
            for fact in facts:
                self.assertIn(fact, clauses[f"caro {n}"].text, n)


class Search(unittest.TestCase):
    def test_a_subject_finds_its_standard(self):
        for question, want in (("going concern", "SA 570"), ("What is going concern?", "SA 570"), ("going concern kya hota hai", "SA 570"), ("materiality kaise nikalte hain", "SA 320"),
                               ("When should I send balance confirmation letters to debtors?", "SA 505"), ("sample size kaise decide kare", "SA 530"),
                               ("difference between qualified and adverse opinion", "SA 705"), ("who appoints the first auditor?", "section 139"),
                               ("What if the client refuses to sign the representation letter?", "SA 580"), ("Can I rely on the valuation done by the client's valuer?", "SA 620"),
                               ("how many years can an audit firm audit the same company", "section 139"), ("CSR ka unspent paisa report karna padta hai kya", "clause (xx)"),
                               ("My client is a private company with turnover of 40 crore and they have not deposited PF for 8 months, what should I report?", "clause (vii)"),
                               ("PF not deposited for 8 months", "clause (vii)"), ("how do I account for a lease", "Ind AS 116")):
            self.assertIn(want, (titles(question) or ["nothing"])[0], question)

    def test_a_clause_is_found_however_it_is_written(self):
        for question in ("CARO clause vii", "clause (vii) of CARO", "caro 3(vii)", "CARO 2020 para 3 clause (vii)(a)", "CARO 2020, paragraph 3, clause 7", "caro cl. vii me kya aata hai"):
            self.assertIn("Statutory dues", (titles(question) or ["nothing"])[0], question)

    def test_a_number_finds_its_standard(self):
        for question, want in (("What is SA 570?", ["sa 570"]), ("sa-505 and 530", ["sa 505", "sa 530"]), ("SA 700, 705 & 706", ["sa 700", "sa 705", "sa 706"]), ("Ind AS 116 vs IFRS 16", ["ind as 116", "ifrs 16"]),
                               ("AS 2 stock", ["as 2"]), ("sections 186 and 188", ["section 186", "section 188"]), ("Division II of Schedule III", ["division 2"]), ("clause (xxi) of CARO", ["caro 21"])):
            self.assertEqual(knowledge.named(question), want, question)

    def test_what_is_no_reference_is_not_taken_for_one(self):
        for text in ("as 5 of them left", "section 143 of the income tax act", "section 194C TDS", "clause 7 of the agreement", "can I use CARO here", "invoice 570"):
            self.assertEqual(knowledge.named(text), [], text)

    def test_what_the_library_does_not_hold_finds_nothing(self):
        for question in ("What is the capital of France?", "what is the population of India", "how do I open a bank account", "how do I share a file with my team", "cricket score", "hello", "write a polite email to the client asking for bank statements", "section 143 of the income tax act"):
            self.assertEqual(titles(question), [], question)


class Ranking(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.store = KnowledgeStore(self.home / "k.sqlite3")

    def add(self, title, content, **more):
        return self.store.create(title=title, content=content, status="APPROVED", **more)

    def test_a_record_that_shares_one_common_word_comes_after_a_playbook_that_shares_three(self):
        self.add("Audit tea fund", "The audit team keeps a tea fund.")
        (self.home / "kb").mkdir()
        (self.home / "kb" / "goods.md").write_text("Match each purchase invoice with its goods receipt.", encoding="utf-8")
        hits = LocalAuditRAG(self.home / "kb", self.home / "k.sqlite3").retrieve("How to audit a purchase invoice against the goods receipt?", top_k=8)
        order = [h["source"] for h in hits]
        self.assertLess(order.index("goods.md"), next(i for i, s in enumerate(order) if s.startswith("knowledge:")), order)
        self.assertEqual([h["score"] for h in hits], sorted((h["score"] for h in hits), reverse=True))
        self.assertTrue(all(0 < h["score"] < 1 for h in hits))

    def test_a_record_that_answers_the_question_comes_before_the_playbooks(self):
        good = self.add("Purchase invoice without goods receipt", "Ask the store for the goods receipt note of the purchase invoice.")
        hits = LocalAuditRAG(self.home / "kb", self.home / "k.sqlite3").retrieve("purchase invoice without goods receipt")
        self.assertEqual(hits[0].get("record_id"), good["id"])

    def test_the_best_record_comes_first_not_the_newest(self):
        best = self.add("Goods receipt", "A goods receipt is matched with the purchase invoice.")
        for n in range(6):
            self.add(f"Note {n}", f"Invoice filing, folder {n}.")
        self.assertEqual(self.store.list(query="what is the purchase invoice goods receipt")[0]["id"], best["id"])

    def test_small_words_find_nothing(self):
        self.add("Tea", "What is the tea for? It is for you.")
        self.assertEqual(self.store.list(query="what is it for"), [])
        self.assertEqual(self.store.list(query="yeh kya hai"), [])
        self.assertEqual(len(self.store.list(query="what is the tea?")), 1)

    def test_the_score_has_one_scale(self):
        few, many = bm25("purchase invoice receipt", ["invoice", "purchase invoice receipt"])
        self.assertTrue(0 < few < many < 1)
        self.assertEqual(bm25("what is the", ["what is the"]), [0.0])


class ForAnAudit(unittest.TestCase):
    def run_agent(self, framework):
        context = {"results": {"a": AgentResult("a", "financial_statements", Status.COMPLETED, "", {"framework": {"framework": framework}}),
                               "b": AgentResult("b", "variance", Status.COMPLETED, "", {}, [Finding("t", "x", area=a) for a in ("Inventories", "Borrowings", "Other expenses")])}}
        names = {agents.FinancialStatementAgent.name: "a", agents.VarianceAgent.name: "b"}
        for name, task in names.items():
            context["results"][task].agent = name
        return agents.StandardsAgent().run(TaskContract("c", agents.StandardsAgent.name, "standards", depends_on=["a", "b"]), context).output

    def test_the_standards_agent_looks_in_both_sections(self):
        got = self.run_agent("Ind AS")
        self.assertIn(("Inventories", "Ind AS 2"), [(s["area"], s["standard"]) for s in got["standards"]])
        self.assertEqual([(a["area"], a["reference"]) for a in got["audit"]], [("Borrowings", "CARO 2020, paragraph 3, clause (ix)"), ("Inventories", "CARO 2020, paragraph 3, clause (ii)")])

    def test_indian_law_is_not_named_for_another_country(self):
        self.assertEqual(self.run_agent("NFRS")["audit"], [])


class UnderTheAnswer(unittest.TestCase):
    found = knowledge.passages("going concern")

    dues = knowledge.passages("What must be reported under CARO 3(vii)?")
    refusal = "**Cited but not supported**"

    def test_a_cited_source_is_written_out(self):
        for answer in ("The auditor looks twelve months ahead [1].", "SA 570 deals with it.", "It is so [Source 1]."):
            text, cited, backed = knowledge.sourced(answer, self.found)
            self.assertEqual((cited, backed), (True, False), answer)       # of a standard the library has only the title
            self.assertIn("[1] SA 570 (Revised): Going Concern", text)
            self.assertNotIn(knowledge.NO_SOURCE, text)

    def test_an_answer_without_one_says_so(self):
        for answer in ("Paris.", "Paris [1]."):
            text, cited, backed = knowledge.sourced(answer, [])
            self.assertEqual((cited, backed, "[1]" in text), (False, False, False))
            self.assertIn(knowledge.NO_SOURCE, text)
        self.assertEqual(knowledge.sourced("No source was found. It is Paris.", [])[0].count(knowledge.NO_SOURCE), 1)

    def test_a_source_the_model_passed_over_is_named_by_the_program(self):
        for answer in ("It is about the future.", "It is so [7]."):
            text, cited, _ = knowledge.sourced(answer, self.found)
            self.assertFalse(cited, answer)
            self.assertIn("the answer itself cites none of them", text)
            self.assertIn("SA 570 (Revised): Going Concern", text)
            self.assertNotIn("[7]", text)

    def test_a_standard_named_from_memory_is_shown_with_its_real_title(self):
        text, cited, _ = knowledge.sourced("Fraud is dealt with in SA 230 and SA 299.", [])
        self.assertFalse(cited)
        self.assertIn("SA 230: Audit Documentation", text)
        self.assertRegex(text, r"Not in the program's list.*SA 299")

    def test_the_content_of_a_note_backs_an_answer_and_a_title_does_not(self):
        for answer, want in (("Undisputed statutory dues must be deposited regularly [1].", (True, True)), ("Arrears of undisputed dues are reported. [1] It is a duty.", (True, True)),
                             ("Clause (vii) of CARO asks whether statutory dues were deposited.", (True, False)), ("See clause (vii) of CARO.", (True, False)),          # named, but no statement carries its number
                             ("The auditor reports [1]:\n\n- arrears of statutory dues\n- the forum of a dispute", (True, True)), ("It names, acc. to cl. (b), the dues in dispute and the forum [1].", (True, True)),
                             ("Ask the client.\n\nSources:\n[1] CARO 2020, paragraph 3, clause (vii): Statutory dues", (True, False)),          # the model's own list says nothing
                             ("Ask the client.\n\n1. [1] CARO 2020, paragraph 3, clause (vii): Statutory dues", (True, False))):
            text, *flags = knowledge.sourced(answer, self.dues)
            self.assertEqual(tuple(flags), want, answer)
            self.assertNotIn(self.refusal, text)
            self.assertIn("**Sources**\n- [1] CARO 2020, paragraph 3, clause (vii)", text)

    def test_an_item_of_one_word_is_read_with_the_line_above_its_list(self):
        text, _, backed = knowledge.sourced("The statutory dues are:\n- GST [1]\n- PF [1]\n- Penguins [1]\n\nGST [1].", self.dues)
        self.assertTrue(backed)
        self.assertTrue(text.startswith("The statutory dues are:\n- GST [1]\n- PF [1]\n- Penguins\n\nGST.\n"), text[:90])

    def test_a_statement_the_note_says_nothing_about_loses_its_number(self):
        text, cited, backed = knowledge.sourced("The capital of France is Paris [1].", self.dues)
        self.assertEqual((cited, backed), (False, False))
        self.assertTrue(text.startswith("The capital of France is Paris.\n"), text)
        self.assertIn("- CARO 2020, paragraph 3, clause (vii)", text.split(self.refusal)[1])
        self.assertNotIn("clause (vii)", text.split(self.refusal)[0])
        text, cited, backed = knowledge.sourced("Arrears of undisputed dues are reported [1]. The capital of France is Paris [1, 2].", self.dues)     # only there, and only that one
        self.assertEqual((cited, backed), (True, True))
        self.assertTrue(text.startswith("Arrears of undisputed dues are reported [1]. The capital of France is Paris [2].\n"), text)
        self.assertIn("- [1] CARO 2020, paragraph 3, clause (vii)", text.split(self.refusal)[0])
        self.assertIn("clause (vii)", text.split(self.refusal)[1])

    def test_one_word_in_common_or_small_words_are_not_enough(self):
        for answer in ("The dues of the club are nice [1].", "It is what they have to do and which was there [1].", "Clause (vii) of CARO is about penguins [1]."):
            text, cited, backed = knowledge.sourced(answer, self.dues)
            self.assertEqual((cited, backed, self.refusal in text), (False, False, True), answer)

    def test_the_number_of_a_clause_and_its_subject_are_what_the_note_is_called(self):
        """"Clause (xi) asks about fraud" is all that "which clause asks about fraud?" wants to know."""
        fraud = knowledge.passages("clause (xi) of CARO")
        for answer, want in (("Clause (xi) asks about fraud [1].", True), ("The clause of CARO that asks about fraud is clause (xi) [1].", True), ("Fraud ke baare me clause (xi) hai [1].", True),
                             ("Clause 11 of CARO 2020 deals with whistle-blowers [1].", True), ("Clause (ii) asks about fraud [1].", False), ("Clause (xi) asks about penguins [1].", False),
                             ("Clause (xi) covers fraud in gold trading [1].", False), ("This asks about fraud [1].", False), ("See clause (xi) of CARO [1].", False)):
            self.assertEqual(knowledge.sourced(answer, fraud)[2], want, answer)

    def test_a_number_that_stands_for_no_source_goes_however_it_is_written(self):
        for written, want in (("[1, 7]", "[1]"), ("[7, 1]", "[1]"), ("[1; 7]", "[1]"), ("[1 and 7]", "[1]"), ("[1-3]", "[1]"), ("[1][7]", "[1]"), ("[1], [7]", "[1]"), ("[source 1]", "[1]"), ("[Sources: 1, 7]", "[1]"), ("(source 1)", "[1]"),
                              ("[ 1 ]", "[1]"), ("[1, 1]", "[1]"), ("[sources 9]", ""), ("[7]", ""), ("[0]", ""), ("[7, 8]", ""), ("[7][8]", ""), ("(sources 7 and 8)", ""), ("[source]", ""), ("[]", "")):
            text, cited, _ = knowledge.sourced(f"It is so {written}. Read on.", self.found)
            self.assertTrue(text.startswith(f"It is so {want}. Read on.\n" if want else "It is so. Read on.\n"), (written, text[:60]))
            self.assertEqual(cited, bool(want), written)
        self.assertEqual(len(self.found), 1)
        self.assertTrue(knowledge.sourced("It is so [1, 7, 2].", [*self.found, *self.found])[0].startswith("It is so [1, 2]."))

    def test_a_section_the_note_itself_speaks_of_is_not_doubted(self):
        text = knowledge.sourced("The amount unspent under section 135 goes to the special account [1].", knowledge.passages("clause (xx) of CARO"))[0]
        self.assertNotIn("Not in the program's list", text)
        self.assertIn("SECTION 999", knowledge.sourced("The amount unspent under section 999 goes to the special account [1].", knowledge.passages("clause (xx) of CARO"))[0])

    def test_every_figure_of_a_cited_statement_is_in_its_note(self):
        dues, csr, stock = self.dues[0], knowledge.passages("clause (xx) of CARO")[0], knowledge.passages("clause (ii) of CARO")[0]
        for note, good, wrong in (
                (dues, "six months|6 months|a 6-month period|half a year|six (6) months|6 mahine", "one year|a year|12 months|six years|60 months|ek saal|a financial year|7 months"),
                (stock, "10% or more|ten per cent or more|10 percent or more", "5% or more|ten or more|one per cent or more"),):
            for words, want in [*((w, True) for w in good.split("|")), *((w, False) for w in wrong.split("|"))]:
                said = f"Undisputed statutory dues in arrears for more than {words} are reported [1]." if note is dues else f"Discrepancies of {words} for a class of inventory are looked at [1]."
                text, _, backed = knowledge.sourced(said, [note])
                self.assertEqual((backed, self.refusal in text), (want, not want), said)
        for said, want in (("Working capital limits above Rs. 5,00,00,000 from banks [1].", True), ("Working capital limits above 5 crore from banks [1].", True), ("Working capital limits above Rs 50 crore from banks [1].", False)):
            self.assertEqual(knowledge.sourced(said, [stock])[2], want, said)
        for named in ("CARO 2020, paragraph 3, clause (xx)", "para 3 (xx) of CARO 2020", "paragraph 3(xx) of CARO", "clause 20 of CARO 2020", "MCA notification S.O. 849(E), 25 Feb 2020", "CARO, clause 3(xx)(a)", "the Companies (Auditor's Report) Order, 2020, clause (xx)"):
            self.assertEqual(knowledge.refused(f"According to {named}, the unspent amount goes to a fund within six months [1].", [csr]), [], named)      # what the note is called is no claim
            self.assertEqual(knowledge.refused(f"According to {named}, the unspent amount goes to a fund within 3 months [1].", [csr]), [csr], named)
        for named in ("CARO 2020, paragraph 4, clause (xx)", "clause (xxi) of CARO 2020", "MCA notification S.O. 850(E), 25 Feb 2020"):
            self.assertEqual(knowledge.refused(f"According to {named}, the unspent amount goes to a fund within six months [1].", [csr]), [csr], named)
        for said, want in (("The unspent amount goes to the special account, section 135(6) of the Companies Act, 2013 [1].", True), ("The unspent amount goes to a fund of Schedule VII [1].", True), ("Clause (xx) of CARO 2020 asks about the unspent amount and the fund [1].", True),
                           ("The unspent amount goes to the special account, section 136 [1].", False), ("The unspent amount goes to the special account, section 135(7) [1].", False), ("The unspent amount goes to a fund of Schedule III [1].", False),
                           ("Clause (xix) of CARO 2020 asks about the unspent amount and the fund [1].", False), ("The unspent amount of 7 projects goes to the special account [1].", False), ("The unspent amount goes to a fund under the Companies Act, 1956 [1].", False)):
            self.assertEqual(knowledge.sourced(said, [csr])[2], want, said)

    def test_a_figure_on_the_other_side_is_another_statement(self):
        """"Less than six months" is not what a note says that speaks of "more than six months", though both have the six months."""
        ask = "Arrears of undisputed statutory dues outstanding {} are reported [1]."
        for said, want in (("for less than six months", False), ("for more than six months", True), ("for over 6 months", True), ("for at least six months", True), ("beyond half a year", True),
                           ("exceeding six months", True), ("for not less than six months", True), ("for six months or more", True), ("for six months", True), ("below six months", False),
                           ("not exceeding six months", False), ("within six months", False), ("for up to 6 months", False), ("for not more than six months", False), ("for six months or less", False),
                           ("6 mahine se zyada", True), ("6 mahine se kam", False), ("6 महीने से अधिक", True), ("6 mahine ke andar", False)):
            text, _, backed = knowledge.sourced(ask.format(said), self.dues)
            self.assertEqual(backed, want, said)
            if not want:
                self.assertIn("Not in the note: “", text, said)
        self.assertTrue(knowledge.sourced("Undisputed statutory dues not deposited within six months of the date they became payable are reported [1].", self.dues)[2])
        csr, stock = knowledge.passages("clause (xx) of CARO"), knowledge.passages("clause (ii) of CARO")
        for said, notes, want in (("The unspent amount goes to a fund within six months of the year end [1].", csr, True), ("The unspent amount goes to a fund more than six months after the year end [1].", csr, False),
                                  ("Inventory discrepancies of 10% or more in aggregate are reported [1].", stock, True), ("Inventory discrepancies below 10% in aggregate are reported [1].", stock, False),
                                  ("Working capital limits above five crore rupees need quarterly returns [1].", stock, True), ("Working capital limits under Rs 5 crore need quarterly returns [1].", stock, False)):
            self.assertEqual(knowledge.sourced(said, notes)[2], want, said)
        for says in ("a report under section 143(12)", "over the last three years", "loans under 186", "up to 31 March 2026"):          # no side of a figure
            self.assertEqual({side for _, side, _ in knowledge._sides(says)}, {""}, says)

    def test_the_figure_that_is_not_in_the_note_is_named(self):
        text, *_ = knowledge.sourced("Undisputed statutory dues in arrears for more than one year are reported [1].", self.dues)
        self.assertIn("Not in the note: “one year”", text.split(self.refusal)[1])
        self.assertIn("more than one year are reported.", text)                          # the statement stays, without its number

    def test_a_list_and_two_sources_in_one_sentence(self):
        csr = knowledge.passages("clause (xx) of CARO")[0]
        for said, refused in (("The Order asks for [1]:\n1. undisputed statutory dues over six months\n2. disputed dues and the forum", []), ("The Order asks for [1]:\n1. undisputed statutory dues over one year\n2. disputed dues and the forum", ["clause (vii)"]),
                              ("In arrears for more than one year:\n- undisputed statutory dues [1]", ["clause (vii)"]), ("There are 2 points:\n- undisputed statutory dues [1]", []),
                              ("Undisputed statutory dues over six months are reported [1] and the unspent amount goes to a fund under section 135(5) [2].", []),
                              ("Undisputed statutory dues over six months are reported [1] and the unspent amount goes to a fund under section 145(5) [2].", ["clause (xx)"]),
                              ("Undisputed statutory dues are reported [1] when older than one year.", ["clause (vii)"])):
            self.assertEqual([n.title.rpartition(", ")[2].partition(":")[0] for n in knowledge.refused(said, [self.dues[0], csr])], refused, said)

    def test_what_is_no_source_number_stays(self):
        for answer in ("Write `rows[0]` for the first.", "```\nprint(rows[7])\n```", "The limit is [2,500] rupees.", "- [ ] ask the bank", "It is due in (7) days."):
            self.assertTrue(knowledge.sourced(answer, self.found)[0].startswith(answer), answer)


class ForTheEngagement(unittest.TestCase):
    """Only what applies to an engagement answers it: its country, its framework and its period end."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = KnowledgeStore(Path(tmp.name) / "k.sqlite3")

    def note(self, title, content="Lorry gate passes are numbered and counted each week.", **tied):
        self.store.create(title=title, content=content, status="APPROVED", provenance=tied)

    def found(self, question="How are lorry gate passes counted?", **more):
        got, searched = ({n.title for n in find(question, store=self.store, limit=20, **more) if "gate pass" in n.title.casefold()} for find in (knowledge.passages, knowledge.search))
        self.assertEqual(got, searched)
        return got

    def test_the_firms_notes(self):
        end = dt.date(2026, 3, 31)
        self.note("Old gate pass rule", effective_to="2025-12-31")
        self.note("Gate pass rule as typed by hand", effective_to="31 December 2025")
        self.note("Later gate pass rule", effective_from="1 April 2026")
        self.note("Nepal gate pass rule", jurisdiction="Nepal")
        self.note("IFRS gate pass rule", framework="IFRS")
        self.note("Gate pass rule for both", jurisdiction="India, Nepal", framework="Ind AS")
        self.note("Gate pass rule in force", jurisdiction="India", effective_from="2025-04-01", effective_to="FY 2025-26")
        self.note("Plain gate pass rule")
        general = {"Plain gate pass rule"}
        self.assertEqual(self.found(on=end), general | {"Gate pass rule for both", "Gate pass rule in force"})
        self.assertEqual(self.found(on=dt.date(2025, 6, 30)), general | {"Gate pass rule for both", "Gate pass rule in force", "Old gate pass rule", "Gate pass rule as typed by hand"})
        self.assertEqual(self.found(jurisdiction="Nepal", on=end), general | {"Nepal gate pass rule"})          # its framework is NFRS then
        self.assertEqual(self.found(framework="NFRS", on=end), general | {"Nepal gate pass rule"})
        self.assertEqual(self.found(jurisdiction="Kenya", framework="IFRS", on=end), general | {"IFRS gate pass rule"})

    def test_without_a_date_it_is_today(self):
        for title, days in (("Gate pass rule until yesterday", -1), ("Gate pass rule until tomorrow", 1)):
            self.note(title, effective_to=(dt.date.today() + dt.timedelta(days)).isoformat())
        self.assertEqual(self.found(), {"Gate pass rule until tomorrow"})

    def test_the_law_of_india_answers_no_engagement_elsewhere(self):
        for question in ("What must be reported under CARO 3(vii)?", "going concern", "Which clause of CARO asks about fraud?"):
            self.assertTrue(titles(question), question)
            self.assertFalse([t for t in titles(question, jurisdiction="Nepal") if t.startswith(("SA ", "CARO", "Companies Act", "Schedule"))], question)

    def test_names_are_compared_whole(self):
        for one, other, want in (("AS", "Ind AS", False), ("AS", "Indian GAAP (AS)", True), ("IndAS", "Ind AS", True), ("IFRS", "NFRS", False), ("india", "India", True), ("Indonesia", "India", False)):
            self.assertEqual(knowledge.applies(knowledge.Note("x", "y", framework=one), framework=other), want, (one, other))
            self.assertEqual(knowledge.applies(knowledge.Note("x", "y", jurisdiction=one), jurisdiction=other), want, (one, other))


class ALongNote(unittest.TestCase):
    def line(self, subject, n):
        return " ".join(f"{subject} {word} is kept in the office file and looked at once by the senior." for word in "one two three four five six seven eight nine ten".split()[:n])

    def test_what_stands_late_in_it_is_found_and_cited_by_its_heading(self):
        late = "Fuel bills are compared with the log books every 45 days."
        for name, text in {"marked": f"## Petty cash\n{self.line('Voucher', 10)}\n\n## Strong room\n{self.line('Key', 9)}\n\n## Vehicle log books\n{late}\n",
                           "numbered": f"1. Petty cash\n{self.line('Voucher', 10)}\n\n2. Strong room\n{self.line('Key', 9)}\n\n3. Vehicle log books\n{late}",
                           "capitals": f"PETTY CASH\n{self.line('Voucher', 10)}\nSTRONG ROOM\n{self.line('Key', 9)}\nVEHICLE LOG BOOKS\n{late}",
                           "ruled": f"Petty cash\n-----\n{self.line('Voucher', 10)}\n\nStrong room\n-----\n{self.line('Key', 9)}\n\nVehicle log books\n-----\n{late}"}.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                self.assertGreater(text.index(late), 1200)
                store = KnowledgeStore(Path(tmp) / "k.sqlite3")
                store.create(title="Branch manual", content=text, status="APPROVED")
                notes = knowledge.passages("How often are fuel bills compared with the vehicle log books?", store=store)
                self.assertRegex(notes[0].title, r"(?i)^Branch manual: (?:3\. )?vehicle log books$")
                self.assertEqual(notes[0].text, late)
                answer, _, backed = knowledge.sourced("Fuel bills are compared with the log books every 45 days [1].", notes)
                self.assertTrue(backed)
                self.assertRegex(answer, r"(?i)- \[1\] Branch manual: (?:3\. )?vehicle log books")
                self.assertRegex(knowledge.search("fuel bills and vehicle log books", store=store)[0].title, r"(?i)vehicle log books$")

    def test_nothing_of_it_is_lost_and_each_part_can_be_shown(self):
        for text in (self.line("Voucher", 10) + " " + self.line("Key", 10), "x" * 2000, "Petty cash\n" + "\n".join(f"{n}. Voucher {n} is looked at by the senior and kept in the file" for n in range(1, 30)),
                     f"Petty cash:\n{self.line('Voucher', 10)}\n\nKeys:\n\n- {self.line('Key', 10)}\n- {self.line('Lock', 8)}"):
            parts = knowledge._parts(text)
            self.assertEqual(len({heading for heading, _ in parts}), len(parts))
            self.assertLessEqual(max(len(part) for _, part in parts), knowledge.SHOWN)
            self.assertEqual("".join("".join(part.split()) for _, part in parts).replace(" ", ""), "".join(line.strip().replace(" ", "") for line in text.splitlines() if line.strip(" :") not in {h.split(" (")[0] for h, _ in parts}))
        self.assertEqual(knowledge._parts("## Petty cash\nA short note stays whole."), [("", "## Petty cash\nA short note stays whole.")])


class APrimarySource(unittest.TestCase):
    """A note that names no Act, standard, rule or notification is somebody's word, and no proof of what the law says."""

    def test_what_names_the_law_is_primary_and_what_does_not_is_not(self):
        for source, text, authority, primary in (
                ("Ind AS 37; AS 29 under Indian GAAP", "x", "method", True), ("SA 230", "x", "approved", True), ("Companies Act, 2013, section 188", "x", "approved", True), ("clause (vii) of CARO 2020", "x", "method", True),
                # what is neither in the catalogue nor on the site of a lawmaker is not proven by its name
                ("Income-tax Act 1961, section 194A(3)", "x", "approved", False), ("CBDT notification No. 61/2019", "x", "approved", False), ("SA 999", "x", "approved", False), ("section 188 of our manual", "x", "approved", False),
                ("MCA notification S.O. 849(E), 25 Feb 2020", "x", "method", False), ("https://www.cbic.gov.in/, Notification No. 13/2017", "x", "approved", True), ("https://www.cbic.gov.in/", "x", "approved", False),
                # the text of a note says nothing about where it comes from
                ("", "SA 230", "approved", False), ("approved by the user", "SA 230 asks for it, see https://www.mca.gov.in section 143.", "approved", False),
                ("", "Under section 40A(3) of the Income-tax Act a cash payment above the limit is disallowed.", "approved", False),
                ("https://www.incometaxindia.gov.in/w/section-194a (section 194A)", "x", "approved", True), ("", "Our firm asks about petty cash balances above five thousand.", "approved", False),
                ("", "Rule 3 of our manual: ask twice.", "approved", False), ("", "Orders above 50,000 need two signatures.", "approved", False), ("https://taxblog.example.com/section-194a-rates-2025", "x", "approved", False),
                ("https://incometaxindia.gov.in.example.com/section-194A", "x", "approved", False), ("Rate chart of a colleague", "x", "approved", False), ("", "Rates by slab, section 194A for example", "method", False)):
            self.assertEqual(knowledge.Note("T", text, authority=authority, source=source).primary, primary, (source, text))

    def test_every_clause_of_caro_is(self):
        notes = [n for n in knowledge._audit() if n.text]
        self.assertGreaterEqual(len(notes), 21)
        self.assertEqual([n.title for n in notes if not n.primary], [])

    def test_the_notes_behind_an_answer_are_the_ones_whose_content_says_it(self):
        found = [knowledge.Note("Petty cash", "The firm asks about petty cash balances above five thousand.", authority="approved"),
                 knowledge.Note("Dues", "Arrears of undisputed statutory dues outstanding for more than six months are reported.", source="CARO 2020, clause (vii)")]
        self.assertEqual([n.title for n in knowledge.behind("Petty cash balances above five thousand are asked about [1]. The capital of France is Paris [2].", found)], ["Petty cash"])
        said, supported, backed = knowledge.sourced("Petty cash balances above five thousand are asked about [1].", found)
        self.assertEqual((supported, backed), (True, True))
        self.assertIn("No primary source (an Act, a standard, a rule or a notification) is named for “Petty cash”", said)
        said, *_ = knowledge.sourced("Arrears of undisputed statutory dues for more than six months are reported [2].", found)
        self.assertNotIn("No primary source", said)


class InTheChat(Paths, base.PhaseAServer):
    allowed = False

    @classmethod
    def setUpClass(cls):
        base.PhaseAServer.setUpClass.__func__(cls)

    says = "The auditor looks at least twelve months ahead [1]."

    def ollama(self, url, body=None, headers=None, timeout=5):
        answer = json.loads(super().ollama(url, body, headers, timeout))
        return json.dumps({**answer, "message": {"content": self.says}} if body is not None else answer)

    def turn_of(self, prompt, session=None):
        status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {"prompt": prompt + PAGE, "evidence_ids": [], "session_id": session})
        self.assertEqual(status, 200)
        return [json.loads(b.split("\n")[1][6:]) for b in data.decode().split("\n\n") if b.startswith("event: ")][-1]

    def test_a_question_gets_its_sources_and_the_answer_cites_one(self):
        final = self.turn_of("What does the auditor do about going concern?")
        self.assertIn("[1] SA 570 (Revised): Going Concern", self.here[-1]["messages"][0]["content"])
        self.assertIn("**Sources**", final["content"])
        self.assertEqual((final["status"], [w["code"] for w in final["warnings"]]), ("COMPLETED_WITH_WARNINGS", ["title_only_source"]))       # the title of SA 570 is no proof of what it says
        again = self.turn_of("What is materiality?", final["session_id"])          # the next question has sources of its own
        self.assertIn("[1] SA 320", self.here[-1]["messages"][0]["content"])
        self.assertNotIn("SA 570", self.here[-1]["messages"][0]["content"])
        self.assertIn("SA 320", again["content"])

    def test_an_answer_that_cites_nothing_says_so_and_is_not_plainly_completed(self):
        self.says = "It is about the future."
        final = self.turn_of("What does the auditor do about going concern?")
        self.assertIn("SA 570 (Revised): Going Concern", final["content"])
        self.assertEqual((final["status"], [w["code"] for w in final["warnings"]]), ("COMPLETED_WITH_WARNINGS", ["no_source"]))

    def test_a_question_about_a_clause_of_caro_is_answered_from_its_content(self):
        self.says = "Arrears of undisputed statutory dues outstanding for more than six months are reported, and disputed dues with the forum [1]."
        for prompt in ("What must be reported under CARO 3(vii)?", "caro 2020 clause 7 me kya report karna hai"):
            final = self.turn_of(prompt)
            self.assertIn("more than six months from the date they became payable", self.here[-1]["messages"][0]["content"], prompt)
            self.assertIn("- [1] CARO 2020, paragraph 3, clause (vii): Statutory dues (clause (vii) of CARO 2020, MCA notification S.O. 849(E), 25 Feb 2020)", final["content"], prompt)
            self.assertEqual((final["status"], final["warnings"]), ("COMPLETED", []), prompt)
        for says, code in (("Arrears of undisputed statutory dues outstanding for more than one year are reported [1].", "no_source"),
                           ("Undisputed statutory dues are deposited regularly [1]. Arrears of undisputed dues are reported after one year [1].", "unsupported_citation")):
            self.says = says
            final = self.turn_of("What must be reported under CARO 3(vii)?")
            self.assertEqual((final["status"], [w["code"] for w in final["warnings"]]), ("COMPLETED_WITH_WARNINGS", [code]), says)
            self.assertIn("Not in the note: “one year”", final["content"])
        self.says = "The capital of France is Paris [1]."
        final = self.turn_of("What must be reported under CARO 3(vii)?")
        self.assertIn("**Cited but not supported**", final["content"])
        self.assertEqual((final["status"], [w["code"] for w in final["warnings"]]), ("COMPLETED_WITH_WARNINGS", ["no_source"]))

    def test_a_question_that_could_be_about_a_file_is_answered_when_there_is_none(self):
        for prompt in ("caro clause vii me kya report karna hota hai?", "Which clause of CARO covers loans given?", "List what SA 580 asks for"):
            self.assertNotEqual(self.turn_of(prompt)["status"], "NEEDS_INPUT", prompt)
        self.assertEqual(self.turn_of("What is the closing balance in this file?")["status"], "NEEDS_INPUT")

    def test_which_clause_and_which_form_is_answered_from_the_library(self):
        self.says = "Clause (xi) asks about fraud, and a report under section 143(12) is filed in Form ADT-4 [1]."
        for prompt in ("Which clause of CARO asks about fraud, and which form is filed?", "CARO ka kaun sa clause fraud ke baare me hai aur kaunsa form bharna hota hai?", "Which form is filed for fraud?"):
            final = self.turn_of(prompt)
            self.assertIn("ADT-4", self.here[-1]["messages"][0]["content"], prompt)
            self.assertIn("- [1] CARO 2020, paragraph 3, clause (xi)", final["content"], prompt)
            self.assertEqual((final["status"], final["warnings"]), ("COMPLETED", []), prompt)
        for question, want in (("Which clause of CARO is about cost records and who keeps them?", "(vi)"), ("which clause of caro is about nidhi companies", "(xii)"), ("CARO clause on resignation of auditors", "(xviii)"),
                               ("What does CARO say about inventory and how big must a discrepancy be?", "(ii)"), ("Under CARO what do I report about cash losses?", "(xvii)")):
            self.assertEqual(knowledge.passages(question)[0].title.split(": ")[0], f"CARO 2020, paragraph 3, clause {want}", question)
        for question in ("which caro clause covers the weather in Paris", "what form does a haiku take", "Which form do I use for leave application?"):
            self.assertEqual(titles(question), [], question)

    def test_a_file_in_the_chat_does_not_answer_for_the_law(self):
        """"What must be reported under CARO 3(vii)?" got the rows of a rent list, marked completed, because the chat held one."""
        file = self.upload("rent.csv", b"Party,Rent,Dues\nAsha,1200,10\nVimal,1500,0\n")
        status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {"prompt": "hello" + PAGE, "evidence_ids": [file], "session_id": None})
        session = json.loads(data.decode().split("\n\n")[0].split("\n")[1][6:])["session_id"]
        self.says = "Arrears of undisputed statutory dues outstanding for more than six months are reported [1]."
        final = self.turn_of("What must be reported under CARO 3(vii)?", session)
        self.assertEqual((final["status"], final["warnings"]), ("COMPLETED", []))
        self.assertIn("- [1] CARO 2020, paragraph 3, clause (vii)", final["content"])
        self.assertNotIn("Asha", json.dumps(self.here[-1]["messages"]) + final["content"])
        self.says = "Clause (xi) asks about fraud, and a report under section 143(12) is filed in Form ADT-4 [1]."
        final = self.turn_of("Which clause of CARO asks about fraud, and which form is filed?", session)
        self.assertEqual((final["status"], final["warnings"]), ("COMPLETED", []))
        dues = self.upload("dues.csv", b"Statutory head,Amount\nESI,900\nPF,1500\n")
        for evidence, law in (([self.upload("rent_2.csv", b"Party,Rent\nAsha,1300\nVimal,1600\n")], True), ([dues], False)):          # a file that comes with the question
            self.says = "Arrears of undisputed statutory dues outstanding for more than six months are reported [1]."
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {"prompt": "What must be reported under CARO 3(vii)?" + PAGE, "evidence_ids": evidence, "session_id": None})
            final = [json.loads(b.split("\n")[1][6:]) for b in data.decode().split("\n\n") if b.startswith("event: ")][-1]
            self.assertEqual("**Sources**" in final["content"] and final["status"] == "COMPLETED", law, final["content"])
        for about_the_file in ("Which dues must be reported under CARO 3(vii)?", "What does this file show for CARO 3(vii)?", "Check the rent list against section 186"):
            self.assertNotIn("**Sources**", self.turn_of(about_the_file, session)["content"], about_the_file)

    def test_a_note_of_another_country_or_time_is_not_used(self):
        store = KnowledgeStore(self.tmp / "out" / "knowledge.sqlite3")
        for title, tied in (("Gate pass rule of last year", {"effective_to": "2025-12-31"}), ("Gate pass rule of Nepal", {"jurisdiction": "Nepal"}), ("Gate pass rule of this year", {"effective_from": "2026-01-01"})):
            store.create(title=title, content=f"{title}: lorry gate passes are numbered and counted each week.", status="APPROVED", provenance=tied)
        self.says = "Lorry gate passes are numbered and counted each week [1]."
        self.addCleanup(self.call, "POST", f"/api/engagements/{self.engagement}", {"reporting_period": "", "jurisdiction": "", "framework": ""}, "admin")

        def shown(**engagement):
            status, made = self.call("POST", f"/api/engagements/{self.engagement}", engagement, "admin")
            self.assertEqual(status, 200, made)
            self.turn_of("How are lorry gate passes counted?")
            return sorted(title for title in ("last year", "Nepal", "this year") if f"Gate pass rule of {title}" in self.here[-1]["messages"][-1]["content"])
        self.assertEqual(shown(reporting_period="Year ended 31 March 2026"), ["this year"])
        self.assertEqual(shown(reporting_period="2024-25"), ["last year"])
        self.assertEqual(shown(reporting_period="FY 2025-26", jurisdiction="Nepal"), ["Nepal", "this year"])
        final = self.turn_of("What must be reported under CARO 3(vii)?")          # the law of India, asked about in Nepal: no source, and no file is asked for
        self.assertIn(knowledge.NO_SOURCE, final["content"])
        self.assertEqual(final["status"], "COMPLETED_WITH_WARNINGS")

    def test_a_short_follow_up_keeps_its_subject(self):
        first = self.turn_of("What does the auditor do about going concern?")
        self.turn_of("and for a small company?", first["session_id"])
        self.assertIn("SA 570", self.here[-1]["messages"][0]["content"])

    def test_a_greeting_and_work_that_waits_for_files_get_no_sources(self):
        self.says = "Hello."
        for prompt in ("hello there", "how are you?", "Good morning!", "Please prepare a bank reconciliation"):
            final = self.turn_of(prompt)
            self.assertNotIn(knowledge.NO_SOURCE, final["content"], prompt)

    def test_the_firms_own_approved_note_is_used_here_and_never_sent_out(self):
        store = KnowledgeStore(self.tmp / "out" / "knowledge.sqlite3")
        store.create(title="Petty cash limit", content="Our firm asks about petty cash balances above five thousand.", status="APPROVED")
        policy = gateway.Policy({"outside": True}, {"outside": True})
        policy.save(self.home / "model_policy.json")
        self.says = "The firm asks about petty cash balances above five thousand [1]."
        final = self.turn_of("What petty cash limit does the firm ask about?")
        self.assertIn("Our firm asks about petty cash", self.here[-1]["messages"][-1]["content"])
        self.assertEqual(self.outside.got, [])
        self.assertIn("[1] Petty cash limit", final["content"])
        self.assertEqual((final["status"], [w["code"] for w in final["warnings"]]), ("COMPLETED_WITH_WARNINGS", ["no_primary_source"]))
        self.turn_of("What does the auditor do about going concern?", final["session_id"])
        self.assertNotIn("Our firm asks", json.dumps(self.outside.got))

    def test_nobody_approves_their_own_note(self):
        def post(role, rid="", **body):
            return self.call("POST", f"/api/knowledge{'/' + rid if rid else ''}", body, role)
        for writer, other in (("auditor", "admin"), ("admin", "auditor")):
            status, made = post(writer, title=f"Gate passes, noted by {writer}", content="Every lorry leaves with a gate pass.", created_by="somebody else", provenance={"source": "SA 230"})
            self.assertEqual(status, 201, made)
            rid, me = made["record"]["id"], made["record"]["created_by"]
            self.assertTrue(me and me != "somebody else")
            self.assertEqual(post(writer, rid, action="approve")[0], 403)
            self.assertEqual(post(writer, rid, changes={"created_by": "", "content": "Every lorry leaves with a numbered gate pass."})[1]["record"]["created_by"], me)
            self.assertEqual(post(writer, rid, action="approve")[0], 403)
            status, approved = post(other, rid, action="approve")
            self.assertEqual((status, approved["record"]["status"]), (200, "APPROVED"))
            status, changed = post(other, rid, changes={"content": "No lorry needs a gate pass."})          # an approval is for the words it was given for
            self.assertEqual((status, changed["record"]["status"]), (200, "PENDING"))
            self.assertEqual([post(role, rid, action="approve")[0] for role in (writer, other)], [403, 403])

    def test_a_register_from_before_gets_the_new_columns(self):
        path = self.tmp / "old.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("""CREATE TABLE knowledge_records (id TEXT PRIMARY KEY, title TEXT NOT NULL, content TEXT NOT NULL, category TEXT NOT NULL, status TEXT NOT NULL, scope TEXT NOT NULL, engagement_id TEXT,
                       provenance TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL, duplicate_of TEXT, version INTEGER NOT NULL DEFAULT 1)""")
            db.execute("INSERT INTO knowledge_records VALUES ('r1','Tides','The pans fill at spring tide.','general','PENDING','GENERAL',NULL,'{}','2026-01-01','2026-01-01',NULL,1)")
        for _ in range(2):
            store = KnowledgeStore(path)
        self.assertEqual((store.get("r1")["content"], store.get("r1")["created_by"]), ("The pans fill at spring tide.", ""))
        self.assertEqual(store.create(title="Bunds", content="Bunds are repaired in May.", created_by="u1")["created_by"], "u1")


if __name__ == "__main__":
    unittest.main()
