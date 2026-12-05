"""Plain-English requests, and the plan they produce.

The property that matters most here is the one a person cannot check for
themselves: a request that could not be carried out must be reported, never
quietly dropped. Someone who asked for something and was not refused will
assume it happened.
"""
import os
import unittest

os.environ.setdefault("MODEL_PROVIDER", "deterministic")

from engineer_runtime.cleaning_intent import (
    BLOCKED, CAST, CATEGORY, DATE, DEDUPE, EXCLUDED, FILL, OFFERED, PROTECTED,
    READY, TRIM, build_plan, parse_request,
)

COLUMNS = ["order_id", "customer_email", "status", "signup_date", "order_total", "zip_code"]
HINTS = {"order_id": "identifier", "customer_email": "email", "status": "categorical",
         "signup_date": "datetime_candidate", "order_total": "numeric",
         "zip_code": "identifier"}


def parse(text):
    return parse_request(text, columns=COLUMNS, hints=HINTS)


class ReadingTheRequestTests(unittest.TestCase):
    def test_one_thing(self):
        self.assertEqual(parse("trim the extra spaces")["actions"], {TRIM})

    def test_several_things_at_once(self):
        found = parse("remove duplicate rows and fix the dates")["actions"]
        self.assertEqual(found, {DEDUPE, DATE})

    def test_the_words_people_actually_use(self):
        cases = {
            "get rid of the padding": TRIM,
            "there are repeated rows in here": DEDUPE,
            "some cells are blank": FILL,
            "the statuses are inconsistent": CATEGORY,
            "the totals are stored as text": CAST,
            "the date format is a mess": DATE,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertIn(expected, parse(text)["actions"])

    def test_clean_it_up_means_offer_everything(self):
        for text in ("just clean it up", "fix it all", "do what you think is best"):
            with self.subTest(text=text):
                self.assertTrue(parse(text)["wants_everything"])

    def test_saying_nothing_is_not_the_same_as_asking_for_everything(self):
        for text in ("", "   ", None):
            with self.subTest(text=text):
                parsed = parse_request(text, columns=COLUMNS, hints=HINTS)
                self.assertTrue(parsed["empty"])
                self.assertFalse(parsed["wants_everything"])
                self.assertEqual(parsed["actions"], set())

    def test_a_word_inside_another_word_does_not_count(self):
        """"identity" must not register as "id"."""
        parsed = parse("check the identity of the sender")
        self.assertEqual(parsed["excluded"], set())


class ExclusionTests(unittest.TestCase):
    def test_leave_the_ids_alone_excludes_every_identifier(self):
        parsed = parse("trim the spaces but leave the ids alone")
        self.assertEqual(parsed["actions"], {TRIM})
        self.assertIn("order_id", parsed["excluded"])
        self.assertIn("zip_code", parsed["excluded"])

    def test_a_named_column_can_be_excluded(self):
        parsed = parse("clean it up but don't touch signup_date")
        self.assertIn("signup_date", parsed["excluded"])

    def test_excluding_something_does_not_also_request_it(self):
        """"leave the dates alone" must not register as "fix the dates"."""
        parsed = parse("trim the spaces and leave the dates alone")
        self.assertEqual(parsed["actions"], {TRIM})
        self.assertNotIn(DATE, parsed["actions"])
        self.assertIn("signup_date", parsed["excluded"])

    def test_or_joins_a_list_of_columns_too(self):
        parsed = parse("trim spaces, dedupe, but don't touch zip_code or order_id")
        self.assertEqual(parsed["actions"], {TRIM, DEDUPE})
        self.assertEqual(parsed["excluded"], {"zip_code", "order_id"})

    def test_and_can_start_a_new_instruction_instead_of_continuing_a_list(self):
        """The scanner exists for this: "and" means two different things.

        In "keep order_id and customer_email as is" it continues a list of
        columns. In "keep the ids and trim the spaces" it begins a new
        instruction, and swallowing it would silently drop the trim.
        """
        continues = parse("keep order_id and customer_email as is")
        self.assertEqual(continues["excluded"], {"order_id", "customer_email"})
        self.assertEqual(continues["actions"], set())

        new_instruction = parse("keep the ids and trim the spaces")
        self.assertEqual(new_instruction["actions"], {TRIM})
        self.assertEqual(new_instruction["excluded"], {"order_id", "zip_code"})

    def test_everything_else_scopes_an_action_rather_than_asking_for_all_of_them(self):
        """"trim everything else" is about columns, not about actions."""
        parsed = parse("fix the dates. leave status alone. trim everything else")
        self.assertFalse(parsed["wants_everything"])
        self.assertEqual(parsed["actions"], {DATE, TRIM})
        self.assertEqual(parsed["excluded"], {"status"})

    def test_several_exclusions_in_one_breath(self):
        parsed = parse("dedupe it, but keep order_id and customer_email as is")
        self.assertIn(DEDUPE, parsed["actions"])
        self.assertIn("order_id", parsed["excluded"])
        self.assertIn("customer_email", parsed["excluded"])


class UnmatchedRequestTests(unittest.TestCase):
    """The honesty property: say so when you cannot do it."""

    def test_something_the_engine_cannot_do_is_reported(self):
        parsed = parse("trim the spaces and then email the finance team a summary")
        self.assertIn(TRIM, parsed["actions"])
        self.assertTrue(parsed["unmatched"])
        self.assertIn("finance", " ".join(parsed["unmatched"]))

    def test_a_fully_understood_request_reports_nothing_unmatched(self):
        for text in ("trim the spaces", "remove duplicates and fix the dates",
                     "clean it up", "trim the spaces but leave the ids alone"):
            with self.subTest(text=text):
                self.assertEqual(parse(text)["unmatched"], [])

    def test_a_request_we_understood_none_of_is_entirely_unmatched(self):
        parsed = parse("please join this with last quarter's spreadsheet")
        self.assertEqual(parsed["actions"], set())
        self.assertTrue(parsed["unmatched"])

    def test_an_overlong_request_is_truncated_not_rejected(self):
        parsed = parse("trim the spaces " + "x" * 5000)
        self.assertIn(TRIM, parsed["actions"])


DIAGNOSIS = {
    "row_count": 1000,
    "columns": [
        {"column": "order_id", "semantic_hint": "identifier", "protected": True,
         "issues": [{"type": "numeric_identifier_suffix", "count": 12}]},
        {"column": "customer_email", "semantic_hint": "email", "protected": True,
         "issues": [{"type": "invalid_email_format", "count": 4}]},
        {"column": "status", "semantic_hint": "categorical", "protected": False,
         "issues": [{"type": "blank_string", "count": 7}]},
        {"column": "signup_date", "semantic_hint": "datetime_candidate", "protected": False,
         "issues": [{"type": "ambiguous_date", "count": 240}]},
        {"column": "order_total", "semantic_hint": "numeric", "protected": False,
         "issues": [{"type": "type_mismatch", "count": 1000}]},
    ],
}
PADDED = {"status": 1284}


def plan(text):
    return build_plan(DIAGNOSIS, parse(text), duplicate_rows=18, whitespace_counts=PADDED)


class PlanTests(unittest.TestCase):
    def test_what_you_asked_for_is_ready_and_the_rest_is_only_offered(self):
        result = plan("trim the extra spaces")
        states = {item["id"]: item["state"] for item in result["decisions"]}
        self.assertEqual(states["whitespace:status"], READY)
        self.assertEqual(states["duplicates:@rows"], OFFERED)

    def test_nothing_is_selected_when_nothing_was_asked_for(self):
        result = plan("")
        self.assertTrue(result["asked_for_nothing"])
        self.assertEqual(result["counts"][READY], 0)
        self.assertFalse(any(item["selected"] for item in result["decisions"]))
        self.assertIn("Tell me what you want done", result["summary"])

    def test_protected_columns_stay_protected_even_when_asked(self):
        """The request cannot widen what the engine is willing to touch."""
        result = build_plan(DIAGNOSIS,
                            parse("fix absolutely everything including the ids and emails"),
                            duplicate_rows=0, whitespace_counts={})
        for item in result["decisions"]:
            if item["column"] in ("order_id", "customer_email"):
                with self.subTest(column=item["column"]):
                    self.assertEqual(item["state"], PROTECTED)
                    self.assertFalse(item["selectable"])
                    self.assertFalse(item["selected"])

    def test_an_excluded_column_is_not_acted_on(self):
        result = build_plan(DIAGNOSIS, parse("clean everything but leave status alone"),
                            duplicate_rows=0, whitespace_counts=PADDED)
        for item in result["decisions"]:
            if item["column"] == "status":
                with self.subTest(finding=item["type"]):
                    self.assertEqual(item["state"], EXCLUDED)
                    self.assertFalse(item["selected"])

    def test_a_decision_the_engine_cannot_make_blocks_rather_than_guesses(self):
        result = plan("fix the dates")
        dates = next(item for item in result["decisions"] if item["id"] == "ambiguous_date:signup_date")
        self.assertEqual(dates["state"], BLOCKED)
        self.assertFalse(dates["selected"])
        self.assertEqual(dates["decision"]["kind"], "date_order")
        self.assertEqual(len(dates["decision"]["options"]), 2)

    def test_blocked_decisions_come_first(self):
        """They are the only ones that need something from the person."""
        result = plan("trim the spaces and fix the dates")
        states = [item["state"] for item in result["decisions"]]
        self.assertEqual(states[0], BLOCKED)
        self.assertLess(states.index(READY), states.index(OFFERED))

    def test_every_decision_says_what_it_found_what_it_will_do_and_why(self):
        for item in plan("clean it up")["decisions"]:
            with self.subTest(id=item["id"]):
                for field in ("finding", "proposal", "why", "reason"):
                    self.assertTrue(str(item[field]).strip(), field)
                self.assertTrue(str(item["finding"]).endswith("."))

    def test_counts_appear_in_the_wording_not_only_in_the_data(self):
        whitespace = next(item for item in plan("trim spaces")["decisions"]
                          if item["type"] == "whitespace")
        self.assertIn("1,284", whitespace["finding"])

    def test_a_clean_file_says_so(self):
        result = build_plan({"columns": []}, parse("clean it up"), duplicate_rows=0)
        self.assertEqual(result["decisions"], [])
        self.assertIn("Nothing needs attention", result["summary"])

    def test_an_unfixable_finding_is_shown_but_not_offered_as_an_action(self):
        """A damaged identifier must not read as clean, nor as fixable here."""
        result = plan("clean it up")
        suffix = next(item for item in result["decisions"]
                      if item["type"] == "numeric_identifier_suffix")
        self.assertFalse(suffix["selectable"])
        self.assertIn("exported", suffix["proposal"])

    def test_the_unmatched_request_survives_into_the_plan(self):
        result = plan("trim the spaces and then post the results to our slack")
        self.assertTrue(result["unmatched"])


if __name__ == "__main__":
    unittest.main()
