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


class Hardware(unittest.TestCase):
    """Правила техніки з olx_rules_pc.yaml (і одягу з olx_rules.yaml для перевірки дефолтів)."""
    def setUp(self):
        root = Path(__file__).resolve().parent.parent
        self.by = {s.name: s for f in ("olx_rules_pc.yaml", "olx_rules.yaml")
                   for s in rules.load(root / f).searches}

    def card(self, name, title, price):
        return evaluate_card(self.by[name], title, "Київ - Сьогодні о 13:00", price, NOW)

    def test_gpu(self):
        n = "RTX 3090 24GB"
        self.assertIsNone(self.card(n, "Відеокарта Palit RTX3090 24gb (Повний комплект, стан ідеал)", "56 000 грн."))
        self.assertIn("назва", self.card(n, "Ігровий ПК i7-13700K RTX 3090", "60 000 грн."))
        self.assertIn("назва", self.card(n, "Відеокарта RTX 3080 Ti", "40 000 грн."))
        self.assertIn("виключення", self.card(n, "KFA2 Rtx 3090 не робоча", "35 000 грн."))
        self.assertIn("назва", self.card(n, "RTX 3090 водоблок", "3 000 грн."))
        self.assertIsNone(self.card(n, "RTX 3090", "70 000 грн."))

    def test_cpu(self):
        n = "i5-14600KF"
        self.assertIsNone(self.card(n, "процесор Intel i5 14600kf", "8 784 грн."))
        self.assertIn("назва", self.card(n, "Intel Core i5-14600К", "9 000 грн."))
        self.assertIn("ціна", self.card(n, "процесор i5 14600kf", "500 грн."))
        self.assertIn("назва", self.card(n, "Процесор Intel Core i5-14500", "8 500 грн."))
        self.assertIn("назва", self.card(n, "Комплект i5-14600KF + B760", "9 400 грн."))

    def test_i7(self):
        n = "i7-14700KF"
        self.assertIsNone(self.card(n, "Процесор Intel Core i7-14700KF", "11 000 грн."))
        self.assertIn("назва", self.card(n, "Intel Core i7-14700K", "11 000 грн."))
        self.assertIn("назва", self.card(n, "Комплект i7-14700KF + Z790", "14 000 грн."))
        self.assertIn("ціна", self.card(n, "Процесор i7-14700KF", "2 000 грн."))

    def test_i7_listings_above_12k_are_kept(self):
        n = "i7-14700KF"
        self.assertIsNone(self.card(n, "Intel Core i7-14700KF — 20 ядер / 28 потоків, до 5.6 GHz, LGA1700", "13 999 грн."))
        self.assertIsNone(self.card(n, "Процесор Intel Core i7-14700KF 3.4GHz/33MB", "13 000 грн."))

    def test_pages_and_page_param(self):
        s = self.by["i5-14600KF"]
        self.assertEqual(s.pages, 4)
        self.assertNotIn("page=", rules.list_url(s))
        self.assertIn("page=2", rules.list_url(s, 2))
        self.assertEqual(self.by["Лляні сорочки"].pages, 1)

    def test_item_key_same_ad_in_both_url_forms(self):
        a = "https://www.olx.ua/d/obyavlenie/intel-core-i5-14600kf-ID11Tibq.html?search_reason=search%7Corganic"
        b = "https://www.olx.ua/d/uk/obyavlenie/intel-core-i5-14600kf-ID11Tibq.html"
        self.assertEqual(rules.item_key(a), rules.item_key(b))

    def test_gpu_accessories_below_min_price(self):
        n = "RTX 3090 24GB"
        self.assertIn("назва", self.card(n, "Блок живлення SilverStone 2050 Вт для 3090 4090", "16 000 грн."))
        self.assertIn("ціна", self.card(n, "Відеокарта RTX 3090 24GB", "500 грн."))

    def test_clothes_filters_are_off(self):
        s = self.by["RTX 3090 24GB"]
        text = "Гарантія 3 роки. Стояла в домашньому ПК, у ремонті не була, без артефактів"
        self.assertEqual(evaluate_ad(s, "RTX 3090", ad({"Стан": "Вживане"}, text))[0], "send")
        self.assertEqual(evaluate_ad(s, "RTX 3090", ad({}, "Видає помилку 43"))[0], "skip")

    def test_url_has_min_price(self):
        self.assertIn("filter_float_price%3Afrom%5D=15000", rules.list_url(self.by["RTX 3090 24GB"]))
        self.assertNotIn("from", rules.list_url(search()))

    def test_down_jacket_material_not_from_title(self):
        s = self.by["Пуховики чоловічі"]
        self.assertTrue(s.materials_in_description)
        self.assertEqual(evaluate_ad(s, "Пуховик чоловічий L", ad({"Розмір": "L", "Стан": "Вживане"}))[0], "skip")
        self.assertEqual(evaluate_ad(s, "Пуховик чоловічий L", ad({"Розмір": "L", "Стан": "Вживане"}, "Натуральний пух"))[0], "send")

    def test_women_section_skipped_even_without_word_in_text(self):
        s = self.by["Вовняні светри"]
        woman = ad({"Розмір": "L", "Матеріал": "Вовна", "Стан": "Вживане",
                    "Категорія OLX": "moda-i-stil/zhenskaya-odezhda/svitery-kardigany-hudi/svitery/"}, "Светр мохер")
        self.assertEqual(evaluate_ad(s, "Светр мохер вовна", woman)[0], "skip")
        men = ad({"Розмір": "L", "Матеріал": "Вовна", "Стан": "Вживане",
                  "Категорія OLX": "moda-i-stil/muzhskaya-odezhda/sviteri/"}, "Светр")
        self.assertEqual(evaluate_ad(s, "Светр вовна", men)[0], "send")

    def test_clothes_searches_keep_default_extra(self):
        self.assertTrue(rules.excluded(self.by["Худі"], "Худі на 5-8 років"))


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
