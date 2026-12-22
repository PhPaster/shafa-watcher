"""OLX-клієнт: сторінка пошуку й сторінка оголошення через olx-ua-mcp (olxscraper).

Беремо HTML-бекенд бібліотеки: REST-API olx.ua (/api/v1/offers) з датацентрових IP віддає 403,
а HTML-ланцюжок транспорту (curl → httpx) проходить. Reader-проксі jina не використовуємо (бібліотека
його для HTML і так не бере). Між запитами — пауза, як у shafa_watch.
"""
from __future__ import annotations

import asyncio
import time

from olxscraper.models import AdFull, AdSummary
from olxscraper.service import OlxService

from .rules import Search, list_url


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
        """Картки з першої сторінки, найновіші спершу (сортування в URL)."""
        await self._pace()
        html = await self.svc.html._get_html(list_url(s))
        return self.svc.html.parse_cards(html, max_ads)

    async def ad(self, url: str) -> AdFull:
        await self._pace()
        return await self.svc.html.get_ad_by_url(url)

    async def aclose(self) -> None:
        await self.svc.aclose()
