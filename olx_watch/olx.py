"""OLX-клієнт: сторінка пошуку й сторінка оголошення через olx-ua-mcp (olxscraper).

Беремо HTML-бекенд бібліотеки: REST-API olx.ua (/api/v1/offers) з датацентрових IP віддає 403,
а HTML-ланцюжок транспорту (curl → httpx) проходить. Reader-проксі jina не використовуємо (бібліотека
його для HTML і так не бере). Між запитами — пауза, як у shafa_watch.
"""
from __future__ import annotations

import asyncio
import re
import time

from olxscraper.models import AdFull, AdSummary
from olxscraper.service import OlxService

from .rules import CATEGORY_KEY, Search, item_key, list_url


class OlxClient:
    def __init__(self, delay_sec: float):
        self.svc = OlxService()
        self.delay = delay_sec
        self._last = 0.0

    async def _pace(self) -> None:
        wait = self._last + self.delay - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        self._last = time.monotonic()

    async def search(self, s: Search, max_ads: int) -> list[AdSummary]:
        """Картки зі сторінок 1…s.pages, найновіші спершу (сортування в URL).
        Далі не йдемо, коли сторінка неповна (список закінчився) або повторила вже бачене."""
        out: list[AdSummary] = []
        seen: set[str] = set()
        for page in range(1, s.pages + 1):
            await self._pace()
            html = await self.svc.html._get_html(list_url(s, page))
            cards = self.svc.html.parse_cards(html, max_ads)
            fresh = []
            for c in cards:
                k = item_key(c.url)
                if k not in seen:
                    seen.add(k)
                    fresh.append(c)
            out.extend(fresh)
            if len(cards) < max_ads or not fresh:
                break
        return out

    async def ad(self, url: str) -> AdFull:
        await self._pace()
        html = await self.svc.html._get_html(url)
        ad = self.svc.html.parse_ad(html)
        m = re.search(r'"category":"https://www\.olx\.ua/([^"]+)"', html)
        if m:
            ad.params[CATEGORY_KEY] = m.group(1)
        return ad

    async def aclose(self) -> None:
        await self.svc.aclose()
