"""Designing a pipeline by talking about it.

Two properties matter here. The design must change when the facts change —
otherwise the questions are theatre. And the bill must be arithmetic over a
stated price table, with every line's assumption visible, so it can be
argued with rather than taken on trust.
"""
import os
import unittest

os.environ.setdefault("MODEL_PROVIDER", "deterministic")

from architect_runtime import design_dialogue as dd


def brief_from(*turns):
    brief = {}
    for turn in turns:
        brief = dd.read_brief(turn, brief)
    return brief


class ReadingTheBriefTests(unittest.TestCase):
    def test_sources_and_destinations_are_picked_up(self):
        brief = brief_from("We have Shopify and Stripe and a Postgres database, "
                           "and we want dashboards.")
        self.assertIn("Shopify", brief["sources"])
        self.assertIn("Stripe", brief["sources"])
        self.assertIn("PostgreSQL", brief["sources"])
        self.assertIn("Dashboards", brief["destinations"])

    def test_facts_accumulate_across_turns(self):
        brief = brief_from("We use Stripe.", "Daily is fine.", "We're on AWS.")
        self.assertIn("Stripe", brief["sources"])
        self.assertEqual(brief["freshness"], "daily")
        self.assertEqual(brief["cloud"], "AWS")

    def test_volume_budget_and_freshness_are_read(self):
        brief = brief_from("About 40 GB, refreshed nightly, budget around $150 a month.")
        self.assertEqual(brief["data_gb"], 40.0)
        self.assertEqual(brief["freshness"], "daily")
        self.assertEqual(brief["budget_month"], 150.0)

    def test_streaming_is_told_apart_from_a_daily_batch(self):
        self.assertEqual(brief_from("we need it in real time")["freshness"], "streaming")
        self.assertEqual(brief_from("once a day is fine")["freshness"], "daily")

    def test_a_vague_description_records_nothing_it_is_unsure_of(self):
        """A confident guess here would quietly shape the whole design."""
        brief = brief_from("We want to do something with our data.")
        self.assertEqual(brief["sources"], [])
        self.assertIsNone(brief.get("data_gb"))
        self.assertIsNone(brief.get("freshness"))


class QuestionTests(unittest.TestCase):
    def test_it_asks_for_what_it_does_not_know(self):
        questions = dd.open_questions(brief_from("We use Stripe."))
        keys = [item["key"] for item in questions]
        self.assertNotIn("sources", keys)
        self.assertIn("freshness", keys)

    def test_it_stops_asking_once_told(self):
        """Only three are shown at a time, so the count alone proves nothing —
        what matters is that an answered question is not asked again."""
        told = brief_from("We use Stripe.",
                          "Daily is fine, about 40 GB, we're on AWS.")
        asked = {item["key"] for item in dd.open_questions(told)}
        for answered in ("sources", "freshness", "data_gb", "cloud"):
            self.assertNotIn(answered, asked)
        self.assertGreater(dd.readiness(told)["answered"],
                           dd.readiness(brief_from("We use Stripe."))["answered"])

    def test_every_question_says_why_it_is_being_asked(self):
        for item in dd.QUESTIONS:
            with self.subTest(key=item["key"]):
                self.assertTrue(item["why"].strip())
                self.assertGreaterEqual(len(item["options"]), 2)

    def test_it_can_propose_before_everything_is_answered(self):
        """Refusing to say anything until every box is filled would make this
        a form, which is the thing it replaces."""
        brief = brief_from("Shopify and Stripe, daily, dashboards")
        self.assertTrue(dd.readiness(brief)["enough_to_propose"])


class ShapeTests(unittest.TestCase):
    def test_small_and_daily_gets_the_simple_shape(self):
        shape, reasons = dd.choose_shape(brief_from(
            "40 GB, daily, no data engineer"))
        self.assertEqual(shape, dd.MINIMAL)
        self.assertTrue(reasons)

    def test_real_time_forces_the_streaming_shape(self):
        shape, reasons = dd.choose_shape(brief_from("we need real time data"))
        self.assertEqual(shape, dd.SCALED)
        self.assertIn("minutes", " ".join(reasons))

    def test_large_volume_forces_the_streaming_shape(self):
        shape, _ = dd.choose_shape(brief_from("about 4 TB of data, daily"))
        self.assertEqual(shape, dd.SCALED)

    def test_the_design_changes_when_the_answers_change(self):
        """If the shape never moved, the questions would be theatre."""
        small = dd.propose(brief_from("20 GB, daily, no data engineer"))
        big = dd.propose(brief_from("we need real time, 5 TB"))
        self.assertNotEqual(small["shape"], big["shape"])
        self.assertNotEqual(
            [item["tool"] for item in small["components"]],
            [item["tool"] for item in big["components"]])

    def test_every_component_says_what_it_does_and_why(self):
        for brief_text in ("40 GB daily no engineer", "real time 5 TB",
                           "100 GB hourly on AWS"):
            with self.subTest(brief_text=brief_text):
                for item in dd.propose(brief_from(brief_text))["components"]:
                    self.assertTrue(item["does"].strip(), item["step"])
                    self.assertTrue(item["why"].strip(), item["step"])


class CostTests(unittest.TestCase):
    def test_the_total_is_the_sum_of_its_lines(self):
        for brief_text in ("40 GB daily no engineer", "real time 5 TB on AWS",
                           "200 GB hourly on Google Cloud"):
            with self.subTest(brief_text=brief_text):
                cost = dd.propose(brief_from(brief_text))["cost"]
                self.assertAlmostEqual(
                    cost["total_month"],
                    round(sum(line["monthly"] for line in cost["lines"]), 2),
                    places=2)

    def test_every_line_shows_what_it_assumed(self):
        """An estimate whose working is hidden cannot be argued with, and
        being argued with is the point."""
        for line in dd.propose(brief_from("100 GB daily on AWS"))["cost"]["lines"]:
            with self.subTest(item=line["item"]):
                self.assertTrue(line["basis"].strip())

    def test_prices_are_dated_and_marked_as_list_prices(self):
        note = dd.propose(brief_from("40 GB daily"))["cost"]["note"]
        self.assertIn("2026", note)
        self.assertIn("not a quote", note)

    def test_more_data_costs_more(self):
        small = dd.propose(brief_from("10 GB daily on AWS"))["cost"]["total_month"]
        large = dd.propose(brief_from("900 GB daily on AWS"))["cost"]["total_month"]
        self.assertGreater(large, small)

    def test_refreshing_more_often_costs_more(self):
        daily = dd.propose(brief_from("500 GB daily on AWS"))["cost"]["total_month"]
        hourly = dd.propose(brief_from("500 GB hourly on AWS"))["cost"]["total_month"]
        self.assertGreater(hourly, daily)

    def test_a_self_hosted_tool_appears_as_the_machine_it_runs_on(self):
        """The bill must not quietly disagree with the design beside it."""
        design = dd.propose(brief_from(
            "We have Shopify, Stripe and Postgres. 40 GB, daily, no engineer."))
        tools = " ".join(item["tool"] for item in design["components"])
        self.assertIn("Airbyte", tools)
        items = " ".join(line["item"] for line in design["cost"]["lines"])
        self.assertIn("Airbyte", items)

    def test_the_budget_is_compared_against_the_total(self):
        under = dd.propose(brief_from("40 GB daily, budget $500 a month"))
        self.assertIn("fits", under["cost"]["verdict"])
        over = dd.propose(brief_from("real time, 5 TB, budget $50 a month"))
        self.assertIn("over", over["cost"]["verdict"])

    def test_staff_time_is_named_as_missing(self):
        assumptions = " ".join(dd.propose(brief_from("40 GB daily"))["cost"]["assumptions"])
        self.assertIn("Staff time", assumptions)

    def test_an_assumed_volume_is_declared_as_assumed(self):
        assumptions = " ".join(dd.propose(brief_from("we want dashboards"))["cost"]["assumptions"])
        self.assertIn("assumed", assumptions.lower())


class DiagramTests(unittest.TestCase):
    def test_the_diagram_names_the_real_sources(self):
        design = dd.propose(brief_from("We have Shopify and Stripe, daily, 20 GB"))
        self.assertIn("Shopify", design["diagram"])
        self.assertIn("Stripe", design["diagram"])
        self.assertTrue(design["diagram"].startswith("flowchart"))

    def test_source_names_cannot_break_the_diagram(self):
        """Labels end up inside Mermaid syntax, so quotes and brackets in a
        name would otherwise produce a diagram that will not render."""
        brief = dd.read_brief("we use csv files")
        brief["sources"] = ['Bad"]name[with{syntax}', "Fine"]
        text = dd.diagram(dd.MINIMAL, brief)
        self.assertNotIn('"]name', text)
        self.assertIn("Badnamewithsyntax", text)

    def test_the_streaming_shape_shows_the_streaming_path(self):
        design = dd.propose(brief_from("real time, 5 TB, Kafka"))
        self.assertIn("Kafka", design["diagram"])


if __name__ == "__main__":
    unittest.main()
