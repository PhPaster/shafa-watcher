"""OLX: правила пошуку й чисті фільтри (без мережі). Логіка — як у shafa_watch: пошук → відсів → картка.

Ключі в olx_rules.yaml: settings / defaults / searches. Пошук перевизначає defaults (поверхнево).
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

KYIV = ZoneInfo("Europe/Kyiv")
TOKEN_SPLIT = re.compile(r"[\s/,;()|\-]+")
MONTHS = {"січня": 1, "лютого": 2, "березня": 3, "квітня": 4, "травня": 5, "червня": 6,
          "липня": 7, "серпня": 8, "вересня": 9, "жовтня": 10, "листопада": 11, "грудня": 12}


@dataclass(frozen=True)
class Search:
    name: str
    query: str
    max_price: float | None
    sizes: tuple[str, ...]              # верхній регістр: «L», «XL»
    materials: tuple[str, ...]          # стеми в нижньому регістрі; порожньо = матеріал не перевіряти
    materials_if_unknown: str           # send | skip — якщо матеріал не вказано ні в параметрах, ні в тексті
    exclude: re.Pattern | None          # ключові слова-виключення (назва + опис)
    max_age_hours: float
    bad_states: tuple[str, ...] = ()    # стеми стану, які відсіюються («пошкоджене», «на запчастини»…)
    min_price: float | None = None      # дешевше — запчастини, аксесуари, неробоче
    title_include: re.Pattern | None = None   # назва мусить збігатися (модель: «3090», «14600KF»)
    title_exclude: re.Pattern | None = None   # лише назва: «ПК» у назві — збірка, а в описі це нормально
    pages: int = 1                      # скільки сторінок списку читати (найновіші спершу); далі — лише якщо є ще картки
    materials_in_description: bool = False  # шукати матеріал у тексті лише в описі, не в назві (назва «пуховик» містить «пух»)


@dataclass(frozen=True)
class Settings:
    items_per_search: int = 40
    max_detail_per_run: int = 25
    request_delay_sec: float = 2.0
    photos: int = 3


@dataclass
class Config:
    settings: Settings
    searches: list[Search] = field(default_factory=list)


class ConfigError(ValueError):
    pass


def _stems(v) -> tuple[str, ...]:
    if v is None:
        return ()
    if isinstance(v, str):
        v = [v]
    return tuple(str(x).strip().lower() for x in v if str(x).strip())


def _pattern(src: str | None, where: str) -> re.Pattern | None:
    if not src:
        return None
    try:
        return re.compile(src, re.IGNORECASE)
    except re.error as e:
        raise ConfigError(f"{where}: поганий regex {src!r}: {e}") from e


def _merge_exclude(base: str | None, extra: str | None) -> str | None:
    """keywords_exclude_extra доповнює загальний regex (альтернативою), не замінює його."""
    if not extra:
        return base
    return f"(?:{base})|(?:{extra})" if base else extra


def _join_extra(defaults: dict, raw: dict) -> str | None:
    # явне «keywords_exclude_extra: null» у пошуку вимикає й загальні доповнення (техніка: «3 роки гарантії»)
    if "keywords_exclude_extra" in raw and not raw["keywords_exclude_extra"]:
        return None
    parts = [str(x.get("keywords_exclude_extra")) for x in (defaults, raw) if x.get("keywords_exclude_extra")]
    return "|".join(f"(?:{p})" for p in parts) or None


def build_search(raw: dict, defaults: dict) -> Search:
    d = {**defaults, **raw}
    name = str(d.get("name") or "").strip()
    if not name:
        raise ConfigError("пошук без name")
    if not str(d.get("query") or "").strip():
        raise ConfigError(f"{name}: порожній query")
    mats = d.get("materials") or {}
    if isinstance(mats, list):
        mats = {"only": mats}
    if_unknown = str(mats.get("if_unknown", "send"))
    if if_unknown not in ("send", "skip"):
        raise ConfigError(f"{name}: materials.if_unknown має бути send або skip")
    return Search(
        name=name,
        query=str(d["query"]).strip(),
        max_price=float(d["max_price"]) if d.get("max_price") else None,
        sizes=tuple(str(s).strip().upper() for s in (d.get("sizes") or [])),
        materials=_stems(mats.get("only")),
        materials_if_unknown=if_unknown,
        materials_in_description=str(mats.get("text", "")) == "description",
        exclude=_pattern(_merge_exclude(d.get("keywords_exclude"), _join_extra(defaults, raw)), name),
        max_age_hours=float(d.get("max_age_hours", 72)),
        bad_states=_stems(d.get("bad_states")),
        min_price=float(d["min_price"]) if d.get("min_price") else None,
        title_include=_pattern(d.get("title_include"), name),
        title_exclude=_pattern(d.get("title_exclude"), name),
        pages=max(1, int(d.get("pages", 1))),
    )


def load(path: str | Path) -> Config:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    s = raw.get("settings") or {}
    settings = Settings(
        items_per_search=int(s.get("items_per_search", 40)),
        max_detail_per_run=int(s.get("max_detail_per_run", 25)),
        request_delay_sec=float(s.get("request_delay_sec", 2.0)),
        photos=int(s.get("photos", 3)),
    )
    defaults = raw.get("defaults") or {}
    searches = [build_search(x, defaults) for x in (raw.get("searches") or [])]
    names = [x.name for x in searches]
    dup = {n for n in names if names.count(n) > 1}
    if dup:
        raise ConfigError(f"повторювані назви пошуків: {sorted(dup)}")
    return Config(settings=settings, searches=searches)


# ---------- чисті фільтри ----------

def price_of(label: str | None) -> float | None:
    """«1 450 грн.» → 1450.0; «Договірна» → None."""
    if not label:
        return None
    m = re.search(r"\d[\d\s\u00a0]*", label)
    if not m:
        return None
    digits = re.sub(r"\s", "", m.group(0))
    return float(digits) if digits else None


def posted_at(text: str | None, now: dt.datetime) -> dt.datetime | None:
    """Час із рядка картки: «Сьогодні о 13:13», «Вчора о 09:00», «21 грудня 2026 р.». Невідомо → None."""
    if not text:
        return None
    t = text.lower()
    today = now.astimezone(KYIV).date()
    m = re.search(r"(сьогодні|вчора) о (\d{1,2}):(\d{2})", t)
    if m:
        day = today if m.group(1) == "сьогодні" else today - dt.timedelta(days=1)
        return dt.datetime(day.year, day.month, day.day, int(m.group(2)), int(m.group(3)), tzinfo=KYIV)
    m = re.search(r"(\d{1,2}) ([а-яїієґ]+) (\d{4})", t)
    if m and m.group(2) in MONTHS:
        # без години: 12:00 — нейтральна середина дня, щоб не відсіяти свіже й не пропустити старе
        return dt.datetime(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)), 12, 0, tzinfo=KYIV)
    return None


def too_old(text: str | None, s: Search, now: dt.datetime) -> bool:
    when = posted_at(text, now)
    return when is not None and (now - when).total_seconds() > s.max_age_hours * 3600


def size_status(s: Search, params: dict[str, str], title: str) -> str:
    """match | unknown | mismatch. Розмір шукаємо в параметрах «Розмір…», інакше — словом у назві."""
    if not s.sizes:
        return "match"
    allowed = set(s.sizes)
    tokens: set[str] = set()
    for k, v in params.items():
        if k.lower().startswith("розмір"):
            tokens |= {t.upper() for t in TOKEN_SPLIT.split(v) if t}
    if tokens:
        return "match" if tokens & allowed else "mismatch"
    title_tokens = {t.upper() for t in TOKEN_SPLIT.split(title) if t}
    return "match" if title_tokens & allowed else "unknown"


def material_status(s: Search, params: dict[str, str], text: str) -> str:
    """ok | unknown | bad. Стеми шукаємо в параметрі «Матеріал…», інакше — в тексті оголошення."""
    if not s.materials:
        return "ok"
    mat = " ".join(v for k, v in params.items() if k.lower().startswith(("матеріал", "склад")))
    if mat:
        return "ok" if any(x in mat.lower() for x in s.materials) else "bad"
    if any(x in text.lower() for x in s.materials):
        return "ok"
    return "unknown"


def excluded(s: Search, text: str) -> bool:
    return bool(s.exclude and s.exclude.search(text))


def title_mismatch(s: Search, title: str) -> bool:
    if s.title_include and not s.title_include.search(title):
        return True
    return bool(s.title_exclude and s.title_exclude.search(title))


CATEGORY_KEY = "Категорія OLX"   # шлях категорії зі сторінки оголошення, напр. moda-i-stil/zhenskaya-odezhda/...
_WOMEN_KIDS_SECTION = re.compile(r"zhensk|detsk", re.IGNORECASE)


def wrong_section(params: dict[str, str]) -> bool:
    """Жіночий або дитячий розділ OLX — навіть якщо в тексті немає слів «жіноч» чи «дитяч»."""
    cat = params.get(CATEGORY_KEY, "")
    return bool(cat and _WOMEN_KIDS_SECTION.search(cat))


def bad_state(s: Search, params: dict[str, str]) -> bool:
    state = " ".join(v for k, v in params.items() if k.lower().startswith("стан")).lower()
    return bool(state) and any(x in state for x in s.bad_states)


def list_url(s: Search, page: int = 1) -> str:
    """Сторінка пошуку за словами, найновіші спершу. Ціна — серверний фільтр OLX.
    Фільтр категорії разом із q-пошуком OLX віддає 404, тому категорії в запиті немає."""
    from urllib.parse import quote, urlencode
    base = f"https://www.olx.ua/uk/list/q-{quote(s.query)}/"
    params = {"search[order]": "created_at:desc"}
    if s.min_price:
        params["search[filter_float_price:from]"] = str(int(s.min_price))
    if s.max_price:
        params["search[filter_float_price:to]"] = str(int(s.max_price))
    if page > 1:
        params["page"] = str(page)
    return f"{base}?{urlencode(params)}"


def item_key(url: str) -> str:
    """Стабільний ключ оголошення: шлях URL без query (id у картці OLX не числовий).
    OLX віддає те саме оголошення то як /d/uk/obyavlenie/…, то як /d/obyavlenie/… — зводимо до однієї форми."""
    path = url.split("?", 1)[0]
    return re.sub(r"(https?://[^/]+)/d/(?:uk/|ru/)?", r"\1/d/uk/", path)
