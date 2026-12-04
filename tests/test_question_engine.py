"""Answering questions about a dataset.

The property under test throughout is that the words and the arithmetic
cannot come apart. The pipeline this replaces assembled sentences from
templates beside the computation rather than from it, and so could answer a
question about regions with a fact about statuses, or report 1,240 rows as
"1.04K records". Several tests here exist only to make that class of bug fail
loudly.
"""
import os
import re
import unittest

os.environ.setdefault("MODEL_PROVIDER", "deterministic")

import pandas as pd

from analyst_runtime import question_engine as qe
from analyst_runtime.question_engine import QuestionRefused


def frame():
    return pd.DataFrame({
        "order_id": [f"A{i:04d}" for i in range(12)],
        "region": ["North"] * 5 + ["South"] * 4 + ["East"] * 3,
        "status": ["open"] * 6 + ["closed"] * 6,
        "order_total": [100.0, 200.0, 300.0, 400.0, 500.0,
                        10.0, 20.0, 30.0, 40.0,
                        1.0, 2.0, 3.0],
        "units": [1, 2, 3, 4, 5, 1, 2, 3, 4, 1, 2, 3],
        "zip_code": ["02127"] * 12,
        "signup_date": pd.to_datetime(
            ["2026-01-05"] * 4 + ["2026-02-05"] * 4 + ["2026-03-05"] * 4),
    })


def ask(question, history=None, data=None):
    return qe.answer(question, data if data is not None else frame(),
                     llm=None, history=history or [])


def numbers_in(text):
    """Every number a reader would take away from the sentence."""
    return {part.replace(",", "") for part in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


class CountTests(unittest.TestCase):
    def test_a_count_is_the_exact_number(self):
        """1,240 rows is not "1.04K". A count that has been rounded into a
        different number is a wrong answer."""
        result = ask("How many orders are there?")
        self.assertIn("12", result["answer"])
        self.assertEqual(result["spec"]["operation"], "count")

    def test_a_single_number_gets_no_chart(self):
        self.assertIsNone(ask("How many rows are there?")["chart"])

    def test_large_counts_keep_every_digit(self):
        big = pd.DataFrame({"x": range(1240)})
        self.assertIn("1,240", ask("How many rows are there?", data=big)["answer"])


class GroupingTests(unittest.TestCase):
    def test_a_question_about_regions_is_answered_about_regions(self):
        """The failure that prompted this engine: asked which region led,
        the old pipeline answered with a status."""
        result = ask("Which region has the highest average order total?")
        self.assertEqual(result["spec"]["group_by"], "region")
        self.assertEqual(result["spec"]["metric"], "order_total")
        self.assertEqual(result["spec"]["aggregation"], "mean")
        self.assertIn("North", result["answer"])
        self.assertNotIn("status", result["answer"])
        self.assertNotIn("closed", result["answer"])

    def test_the_grouping_column_is_never_used_as_the_measure(self):
        result = ask("What is the total order total by region?")
        self.assertEqual(result["spec"]["group_by"], "region")
        self.assertNotEqual(result["spec"]["metric"], "region")

    def test_the_reported_figure_matches_the_computation(self):
        data = frame()
        result = ask("What is the total order total by region?", data=data)
        expected = data.groupby("region")["order_total"].sum().max()
        # A whole value renders without a decimal tail; what must hold is that
        # the figure in the sentence is the figure that was computed.
        self.assertIn(qe.number(expected), result["answer"])
        self.assertEqual(float(expected), max(row["value"] for row in result["table"]))

    def test_every_number_in_the_sentence_was_computed(self):
        """Nothing may appear in the prose that is not in the result."""
        for question in ("What is the total order total by region?",
                         "Which region has the highest average order total?",
                         "How many orders are there?"):
            with self.subTest(question=question):
                result = ask(question)
                computed = {float(row["value"]) for row in result["table"]
                            if row["value"] is not None}
                computed |= {float(result["rows_considered"]), float(len(result["table"]))}
                if result["value"] is not None:
                    computed.add(float(result["value"]))
                if result.get("groups_total"):
                    computed.add(float(result["groups_total"]))
                for found in numbers_in(result["answer"]):
                    self.assertIn(
                        float(found), computed,
                        f"{found!r} appears in the answer but was not computed: "
                        f"{result['answer']}",
                    )

    def test_several_groups_earn_a_bar_chart(self):
        chart = ask("What is the total order total by region?")["chart"]
        self.assertIsNotNone(chart)
        self.assertEqual(chart["type"], "bar")
        self.assertEqual(len(chart["points"]), 3)

    def test_many_groups_are_charted_as_a_top_few_and_said_to_be(self):
        """200 bars is not a comparison. The top handful is, as long as the
        screen says that is what it is showing."""
        wide = pd.DataFrame({"name": [f"n{i}" for i in range(200)],
                             "value": range(200)})
        result = ask("What is the total value by name?", data=wide)
        self.assertEqual(len(result["chart"]["points"]), 10)
        self.assertIn("200 groups in total", result["answer"])
        self.assertTrue(any("200" in note for note in result["caveats"]))


class TrendTests(unittest.TestCase):
    def test_a_trend_reads_from_first_period_to_last(self):
        result = ask("How has order total changed over time?")
        self.assertEqual(result["spec"]["operation"], "trend")
        self.assertEqual(result["chart"]["type"], "line")
        self.assertIn("2026-01", result["answer"])
        self.assertIn("2026-03", result["answer"])

    def test_unreadable_dates_are_declared_not_dropped_quietly(self):
        data = frame()
        data.loc[0:3, "signup_date"] = pd.NaT
        result = ask("How has order total changed over time?", data=data)
        self.assertTrue(any("could not be read" in note for note in result["caveats"]))


class RefusalTests(unittest.TestCase):
    def test_an_unknown_column_is_refused_by_name(self):
        with self.assertRaises(QuestionRefused) as caught:
            qe.validate_spec({"operation": "aggregate", "metric": "revenue",
                              "aggregation": "sum"}, frame())
        self.assertIn("revenue", str(caught.exception))

    def test_an_average_of_text_is_refused_rather_than_computed(self):
        with self.assertRaises(QuestionRefused) as caught:
            ask("What is the average zip_code?")
        self.assertIn("zip_code", str(caught.exception))
        self.assertIn("text", str(caught.exception))

    def test_a_question_naming_no_known_column_is_refused_not_guessed(self):
        """It must not quietly answer a different question — a row count in
        place of the average that was asked for is a wrong answer."""
        with self.assertRaises(QuestionRefused) as caught:
            ask("What is the average price by planet?")
        self.assertIn("could not tell which column", str(caught.exception))
        self.assertIn("order_total", str(caught.exception))

    def test_an_empty_question_is_refused(self):
        for text in ("", "   ", None):
            with self.subTest(text=text):
                with self.assertRaises(QuestionRefused):
                    ask(text)

    def test_a_model_that_invents_a_column_is_not_trusted(self):
        """The validation gate is what makes a model's answer safe to use."""
        class Inventive:
            def generate(self, prompt, max_tokens=None):
                return '{"operation":"aggregate","metric":"profit_margin",' \
                       '"aggregation":"mean","group_by":"region"}'

        with self.assertRaises(QuestionRefused) as caught:
            qe.answer("average profit by region", frame(), llm=Inventive())
        self.assertIn("profit_margin", str(caught.exception))

    def test_a_model_that_returns_rubbish_falls_back_to_the_literal_reading(self):
        class Broken:
            def generate(self, prompt, max_tokens=None):
                return "I'm sorry, I can't help with that."

        result = qe.answer("What is the total order total by region?", frame(), llm=Broken())
        self.assertEqual(result["planned_by"], "rules")
        self.assertEqual(result["spec"]["group_by"], "region")


class ConversationTests(unittest.TestCase):
    def test_a_follow_up_inherits_what_was_being_measured(self):
        first = ask("Which region has the highest average order total?")
        history = [{"question": first["question"], "spec": first["spec"]}]
        second = ask("What about the lowest?", history=history)
        self.assertEqual(second["spec"]["metric"], "order_total")
        self.assertEqual(second["spec"]["group_by"], "region")

    def test_a_follow_up_naming_nothing_is_answered_not_refused(self):
        first = ask("Which region has the highest average order total?")
        history = [{"question": first["question"], "spec": first["spec"]}]
        second = ask("Is that meaningful?", history=history)
        self.assertEqual(second["spec"]["metric"], "order_total")

    def test_a_significance_question_gets_an_honest_non_answer(self):
        """Describing the gap is fine. Pronouncing on it is not, because no
        test was run."""
        first = ask("Which region has the highest average order total?")
        history = [{"question": first["question"], "spec": first["spec"]}]
        second = ask("Is that difference statistically significant?", history=history)
        self.assertIn("does not run", second["answer"])

    def test_a_fresh_question_does_not_inherit_the_previous_one(self):
        first = ask("Which region has the highest average order total?")
        history = [{"question": first["question"], "spec": first["spec"]}]
        second = ask("What is the total units by status?", history=history)
        self.assertEqual(second["spec"]["group_by"], "status")
        self.assertEqual(second["spec"]["metric"], "units")


class SuggestionTests(unittest.TestCase):
    def test_suggestions_never_measure_a_column_by_itself(self):
        """The old pipeline offered "Which region is contributing the most to
        region?" — the grouping column used as the measure."""
        for question in ("What is the total order total by region?",
                         "How many orders are there?"):
            with self.subTest(question=question):
                result = ask(question)
                for suggestion in result["follow_ups"]:
                    columns = [str(name) for name in frame().columns
                               if str(name) in suggestion]
                    self.assertEqual(len(columns), len(set(columns)),
                                     f"a column is used twice in: {suggestion}")

    def test_suggestions_do_not_repeat_the_question_just_asked(self):
        result = ask("How has order total changed over time?")
        for suggestion in result["follow_ups"]:
            self.assertNotIn("changed over time", suggestion)


class EdgeTests(unittest.TestCase):
    def test_missing_values_in_the_metric_are_declared(self):
        data = frame()
        data.loc[0:2, "order_total"] = None
        result = ask("What is the total order total by region?", data=data)
        self.assertTrue(any("no order_total" in note for note in result["caveats"]))

    def test_an_empty_file_is_refused_clearly(self):
        with self.assertRaises(QuestionRefused):
            ask("How many rows?", data=pd.DataFrame())

    def test_groups_with_no_value_are_labelled_not_hidden(self):
        data = frame()
        data.loc[0:1, "region"] = None
        result = ask("What is the total order total by region?", data=data)
        self.assertIn("(no value)", [row["key"] for row in result["table"]])


if __name__ == "__main__":
    unittest.main()


class PreparingTheFrameTests(unittest.TestCase):
    """What a text column is allowed to become for the purposes of reading it.

    The loader keeps anything it cannot prove canonical as text, because
    writing a changed value back is destructive. Analysis only reads, so it
    may reinterpret — but only where the reinterpretation cannot change what
    a value means.
    """

    def test_a_fully_numeric_text_column_becomes_numeric(self):
        data = pd.DataFrame({"order_total": pd.array(["79.78", "43.21", "5.00"], dtype="string")})
        prepared, converted = qe.prepare_frame(data)
        self.assertEqual(converted["numeric"], ["order_total"])
        self.assertAlmostEqual(prepared["order_total"].sum(), 127.99, places=2)

    def test_leading_zeros_are_never_reinterpreted(self):
        """02127 is a postal code. 2127 is a different thing entirely."""
        data = pd.DataFrame({"zip": pd.array(["02127", "01970", "07030"], dtype="string")})
        prepared, converted = qe.prepare_frame(data)
        self.assertEqual(converted["numeric"], [])
        self.assertEqual(prepared["zip"].tolist(), ["02127", "01970", "07030"])

    def test_identifier_columns_are_left_alone(self):
        data = pd.DataFrame({"order_id": pd.array(["100001", "100002"], dtype="string")})
        _, converted = qe.prepare_frame(data)
        self.assertEqual(converted["numeric"], [])

    def test_a_partly_numeric_column_is_not_converted(self):
        """A column that is 99% numeric is text with numbers in it. Averaging
        the part that parses would answer about a subset without saying so."""
        values = [str(index) for index in range(99)] + ["not a number"]
        data = pd.DataFrame({"amount": pd.array(values, dtype="string")})
        _, converted = qe.prepare_frame(data)
        self.assertEqual(converted["numeric"], [])

    def test_date_like_text_is_parsed_when_nearly_all_of_it_parses(self):
        data = pd.DataFrame({"signup_date": pd.array(
            ["2026-01-05", "2026-02-05", "2026-03-05"], dtype="string")})
        prepared, converted = qe.prepare_frame(data)
        self.assertEqual(converted["datetime"], ["signup_date"])
        self.assertTrue(pd.api.types.is_datetime64_any_dtype(prepared["signup_date"]))

    def test_the_original_frame_is_not_modified(self):
        data = pd.DataFrame({"order_total": pd.array(["1.5", "2.5"], dtype="string")})
        qe.prepare_frame(data)
        self.assertEqual(data["order_total"].tolist(), ["1.5", "2.5"])

    def test_an_average_works_after_preparing_a_text_numeric_column(self):
        data = pd.DataFrame({
            "region": ["North", "North", "South"],
            "order_total": pd.array(["100", "200", "50"], dtype="string"),
        })
        prepared, _ = qe.prepare_frame(data)
        result = qe.answer("What is the average order_total by region?", prepared, llm=None)
        self.assertEqual(result["spec"]["metric"], "order_total")
        self.assertIn("150", result["answer"])
