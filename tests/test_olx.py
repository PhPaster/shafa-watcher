"""Офлайн-тести OLX-вотчера (без мережі): python -m unittest discover -s tests -v"""
from __future__ import annotations

import datetime as dt
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from olx_watch import rules  # noqa: E402
from olx_watch.main import evaluate_ad, evaluate_card  # noqa: E402
from olx_watch.state import State  # noqa: E402

KYIV = rules.KYIV
NOW = dt.datetime(2026, 12, 22, 15, 0, tzinfo=KYIV)


def search(**kw) -> rules.Search:
    base = dict(name="T", query="льняна сорочка", max_price=800, materials={"only": ["льон", "льн", "лля"]},
                sizes=["L", "XL"], max_age_hours=72, keywords_exclude="жіноч", keywords_exclude_extra=None)
    base.update(kw)
    return rules.build_search(base, {})


def ad(params=None, description=""):
    return SimpleNamespace(params=params or {}, description=description)


class PriceAndAge(unittest.TestCase):
    def test_price(self):
        self.assertEqual(rules.price_of("1 450 грн."), 1450.0)
        self.assertEqual(rules.price_of("330 грн.Договірна"), 330.0)
        self.assertIsNone(rules.price_of("Договірна"))
        self.assertIsNone(rules.price_of(None))

    def test_posted_at(self):
        t = rules.posted_at("Київ, Шевченківський - Сьогодні о 13:13", NOW)
        self.assertEqual(t, dt.datetime(2026, 12, 22, 13, 13, tzinfo=KYIV))
        t = rules.posted_at("Луцьк - 21 грудня 2026 р.", NOW)
        self.assertEqual(t.date(), dt.date(2026, 12, 21))
        self.assertIsNone(rules.posted_at("Миргород", NOW))

    def test_too_old(self):
        s = search()
        self.assertFalse(rules.too_old("Сьогодні о 13:00", s, NOW))
        self.assertTrue(rules.too_old("20 грудня 2026 р.", search(max_age_hours=24), NOW))
        self.assertFalse(rules.too_old(None, s, NOW))


class Filters(unittest.TestCase):
    def test_size(self):
        s = search()
        self.assertEqual(rules.size_status(s, {"Розмір (EU / Міжнародний / UA)": "40 / L / 48"}, ""), "match")
        self.assertEqual(rules.size_status(s, {"Розмір": "M"}, "Сорочка"), "mismatch")
        self.assertEqual(rules.size_status(s, {}, "Сорочка XL"), "match")
        self.assertEqual(rules.size_status(s, {}, "Сорочка"), "unknown")
        # «XL» не має давати збіг з «L» через підрядок
        self.assertEqual(rules.size_status(s, {"Розмір": "XL"}, ""), "match")
        self.assertEqual(rules.size_status(search(sizes=["L"]), {"Розмір": "XL"}, ""), "mismatch")

    def test_material(self):
        s = search()
        self.assertEqual(rules.material_status(s, {"Матеріал": "Бавовна"}, "льняна"), "bad")
        self.assertEqual(rules.material_status(s, {"Матеріал": "Льон 100%"}, ""), "ok")
        self.assertEqual(rules.material_status(s, {}, "Сорочка лляна"), "ok")
        self.assertEqual(rules.material_status(s, {}, "Сорочка"), "unknown")
        self.assertEqual(rules.material_status(search(materials=None), {}, ""), "ok")

    def test_exclude_merge(self):
        s = search(keywords_exclude_extra="блуз|сукн")
        self.assertTrue(rules.excluded(s, "Блуза з льону"))
        self.assertTrue(rules.excluded(s, "Жіноча сорочка"))
        self.assertFalse(rules.excluded(s, "Чоловіча сорочка"))

    def test_defaults_extra_is_kept_when_search_adds_its_own(self):
        d = {"keywords_exclude_extra": "шкільн"}
        s = rules.build_search({"name": "X", "query": "q", "keywords_exclude_extra": "блуз"}, d)
        self.assertTrue(rules.excluded(s, "Шкільна форма"))
        self.assertTrue(rules.excluded(s, "Блуза"))

    def test_bad_state(self):
        s = search(bad_states=["пошкодж"])
        self.assertTrue(rules.bad_state(s, {"Стан": "Пошкоджене"}))
        self.assertFalse(rules.bad_state(s, {"Стан": "Нове"}))

    def test_list_url_has_order_and_price_but_no_category(self):
        url = rules.list_url(search())
        self.assertIn("search%5Border%5D=created_at%3Adesc", url)
        self.assertIn("filter_float_price%3Ato%5D=800", url)
        self.assertNotIn("category", url)
        self.assertEqual(rules.item_key("https://x/a-IDabc.html?search_reason=1"), "https://x/a-IDabc.html")


class Pipeline(unittest.TestCase):
    def test_card_stage(self):
        s = search()
        self.assertEqual(evaluate_card(s, "Льняна сорочка", "Луцьк - Сьогодні о 13:00", "500 грн.", NOW), None)
        self.assertIn("ціна", evaluate_card(s, "Льняна сорочка", None, "900 грн.", NOW))
        self.assertIn("виключення", evaluate_card(s, "Жіноча льняна сорочка", None, "500 грн.", NOW))
        self.assertIn("старіше", evaluate_card(search(max_age_hours=24), "Льняна сорочка",
                                               "20 грудня 2026 р.", "500 грн.", NOW))

    def test_ad_stage(self):
        s = search()
        self.assertEqual(evaluate_ad(s, "Льняна сорочка", ad({"Розмір": "L", "Матеріал": "Льон"}))[0], "send")
        self.assertEqual(evaluate_ad(s, "Сорочка біла", ad({"Розмір": "L"}))[0], "quiet")  # матеріал невідомий
        self.assertEqual(evaluate_ad(s, "Льняна сорочка", ad({"Розмір": "M", "Матеріал": "Льон"}))[0], "skip")
        self.assertEqual(evaluate_ad(s, "Льняна сорочка", ad({"Розмір": "L", "Матеріал": "Бавовна"}))[0], "skip")
        strict = search(materials={"only": ["льон"], "if_unknown": "skip"})
        self.assertEqual(evaluate_ad(strict, "Льняна сорочка", ad({"Розмір": "L"}))[0], "skip")
        self.assertEqual(evaluate_ad(s, "Льняна сорочка", ad({"Розмір": "L", "Стан": "x"}, "льон"))[0], "send")


class Config(unittest.TestCase):
    def write(self, text: str) -> Path:
        d = tempfile.mkdtemp()
        p = Path(d) / "rules.yaml"
        p.write_text(textwrap.dedent(text), encoding="utf-8")
        return p

    def test_loads_repo_rules(self):
        cfg = rules.load(Path(__file__).resolve().parent.parent / "olx_rules.yaml")
        self.assertTrue(cfg.searches)
        self.assertTrue(all(s.query for s in cfg.searches))

    def test_duplicate_names_rejected(self):
        p = self.write("""
            searches:
              - {name: A, query: q}
              - {name: A, query: w}
            """)
        with self.assertRaises(rules.ConfigError):
            rules.load(p)

    def test_bad_if_unknown_rejected(self):
        p = self.write("""
            searches:
              - {name: A, query: q, materials: {only: [льон], if_unknown: maybe}}
            """)
        with self.assertRaises(rules.ConfigError):
            rules.load(p)


class StateFile(unittest.TestCase):
    def test_roundtrip_and_ready(self):
        d = tempfile.mkdtemp()
        path = Path(d) / "s.json"
        st = State(path)
        self.assertFalse(st.ready("A"))
        st.set_ready("A")
        st.mark_seen("A", "u1")
        st.mark_sent("u1")
        st.save()
        st2 = State(path)
        self.assertTrue(st2.ready("A"))
        self.assertTrue(st2.seen("A", "u1"))
        self.assertFalse(st2.seen("B", "u1"))
        self.assertTrue(st2.was_sent("u1"))

    def test_prune_drops_old(self):
        st = State(None)
        st.data["seen"] = {"A|old": 0, "A|new": 1e12}
        st.data["sent"] = {"old": 0}
        st.prune()
        self.assertNotIn("A|old", st.data["seen"])
        self.assertIn("A|new", st.data["seen"])
        self.assertNotIn("old", st.data["sent"])


if __name__ == "__main__":
    unittest.main()
