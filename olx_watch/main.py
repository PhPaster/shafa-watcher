"""OLX-вотчер: один прохід. Запускається за розкладом (GitHub Actions) або вручну.

python3 -m olx_watch --dry-run            # перевірка без Telegram і без збереження стану
python3 -m olx_watch --only сорочки       # лише пошуки, у назві яких є «сорочки»
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import logging
import os
import sys
from pathlib import Path

from shafa_watch.telegram import Telegram, esc

from . import rules
from .olx import OlxClient
from .rules import Search, item_key
from .state import State

log = logging.getLogger("olx_watch")
ROOT = Path(__file__).resolve().parent.parent
BUTTON = "Відкрити на OLX"


def evaluate_card(s: Search, title: str, location: str | None, price_label: str | None,
                  now: dt.datetime) -> str | None:
    """Перший відсів по картці (до запиту оголошення). Повертає причину або None."""
    if rules.excluded(s, title):
        return "ключові слова-виключення"
    if rules.title_mismatch(s, title):
        return "назва не та"
    price = rules.price_of(price_label)
    if s.max_price and price is not None and price > s.max_price:
        return f"ціна {price:.0f} > {s.max_price:.0f}"
    if s.min_price and price is not None and price < s.min_price:
        return f"ціна {price:.0f} < {s.min_price:.0f}"
    if rules.too_old(location, s, now):
        return "старіше за max_age_hours"
    return None


def evaluate_ad(s: Search, title: str, ad) -> tuple[str, str]:
    """Другий відсів по оголошенню: send | quiet | skip, і причина."""
    text = f"{title} {ad.description}"
    if rules.excluded(s, text):
        return "skip", "опис: ключові слова-виключення"
    if rules.bad_state(s, ad.params):
        return "skip", "стан"
    if rules.wrong_section(ad.params):
        return "skip", "жіночий або дитячий розділ OLX"
    size = rules.size_status(s, ad.params, title)
    if size == "mismatch":
        return "skip", "розмір"
    mat = rules.material_status(s, ad.params, ad.description if s.materials_in_description else text)
    if mat == "bad":
        return "skip", "матеріал"
    if mat == "unknown" and s.materials_if_unknown == "skip":
        return "skip", "матеріал не вказано"
    quiet = size == "unknown" or mat == "unknown"
    return ("quiet" if quiet else "send"), ""


def build_caption(s: Search, title: str, card, ad, verdict: str) -> str:
    sizes = [v for k, v in ad.params.items() if k.lower().startswith("розмір")]
    cond = next((v for k, v in ad.params.items() if k.lower().startswith("стан")), "")
    mats = next((v for k, v in ad.params.items() if k.lower().startswith(("матеріал", "склад"))), "")
    tag = esc(s.name) + (f" · розмір {esc(sizes[0])}" if sizes else "")
    lines = [f"{'🔎' if verdict == 'quiet' else '🆕'} <b>{esc(title)}</b>", f"🏷 {tag}"]
    if cond:
        lines.append(f"✨ Стан: {esc(cond)}")
    lines.append(f"💰 <b>{esc(card.price.label or 'ціна не вказана')}</b>")
    if mats:
        lines.append(f"🧵 {esc(mats)}")
    if card.location.city:
        lines.append(f"📍 {esc(card.location.city)}")
    link = item_key(card.url)
    lines.append(f'🔗 <a href="{esc(link)}">{esc(link)}</a>')
    return "\n".join(lines)[:1024]


async def run(args) -> int:
    cfg = rules.load(args.rules)
    searches = [s for s in cfg.searches if not args.only or args.only.lower() in s.name.lower()]
    if not searches:
        log.error("немає пошуків (перевір --only і %s)", args.rules)
        return 1
    st = State(None if args.dry_run else args.state)
    tg = Telegram(os.environ.get("TG_TOKEN"), os.environ.get("TG_CHAT"))
    client = OlxClient(cfg.settings.request_delay_sec)
    now = dt.datetime.now(dt.timezone.utc)
    budget = cfg.settings.max_detail_per_run
    failed: list[str] = []
    sent = 0
    try:
        for s in searches:
            try:
                cards = await client.search(s, cfg.settings.items_per_search)
            except Exception as e:  # блок або мережа: стан пошуку не чіпаємо, попередження в лог
                log.warning("пошук «%s»: %s — пропущено, стан не змінено", s.name, e)
                failed.append(s.name)
                continue
            log.info("пошук «%s»: %d карток", s.name, len(cards))
            if not args.dry_run and not st.ready(s.name):
                # перший прохід: лише запам'ятати, без спаму
                for c in cards:
                    st.mark_seen(s.name, item_key(c.url))
                st.set_ready(s.name)
                log.info("«%s»: перший прохід — %d оголошень запам'ятовано", s.name, len(cards))
                continue
            for c in cards:
                key = item_key(c.url)
                if not args.dry_run and st.seen(s.name, key):
                    continue
                title = c.title or ""
                reason = evaluate_card(s, title, c.location.city, c.price.label, now)
                if reason:
                    log.debug("відсіяно (картка): %s — %s", title[:60], reason)
                    st.mark_seen(s.name, key)
                    continue
                if budget <= 0:
                    break  # решта лишається непереглянутою — піде в наступному запуску
                budget -= 1
                try:
                    ad = await client.ad(c.url)
                except Exception as e:
                    log.warning("оголошення %s: %s — повторимо наступним разом", c.url, e)
                    continue
                verdict, reason = evaluate_ad(s, title, ad)
                if verdict == "skip":
                    log.debug("відсіяно: %s — %s", title[:60], reason)
                    st.mark_seen(s.name, key)
                    continue
                if not args.dry_run and st.was_sent(key):
                    st.mark_seen(s.name, key)
                    continue
                caption = build_caption(s, title, c, ad, verdict)
                photos = (ad.photos or [])[: cfg.settings.photos] or ([c.photo] if c.photo else [])
                if args.dry_run:
                    print(f"--- {s.name} [{verdict}] {c.url}\n{caption}\nфото: {len(photos)}\n")
                else:
                    try:
                        tg.listing(caption, photos, item_key(c.url), silent=verdict == "quiet", button=BUTTON)
                    except Exception as e:
                        log.warning("Telegram: %s — повторимо наступним разом", e)
                        continue
                    st.mark_sent(key)
                    st.mark_seen(s.name, key)
                    sent += 1
                    log.info("надіслано [%s]: %s", verdict, title[:80])
    finally:
        await client.aclose()
        if not args.dry_run:
            st.save()
    log.info("готово: надіслано %d, пошуків з помилкою %d", sent, len(failed))
    if failed and len(failed) == len(searches):
        return 1
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="OLX-вотчер: нові оголошення → Telegram")
    ap.add_argument("--rules", default=str(ROOT / "olx_rules.yaml"))
    ap.add_argument("--state", default="olx_state.json")
    ap.add_argument("--only", default="", help="лише пошуки, у назві яких є цей текст")
    ap.add_argument("--dry-run", action="store_true",
                    help="не слати в Telegram, не чіпати стан; вивести картки в консоль")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        stream=sys.stdout)
    return asyncio.run(run(args))
