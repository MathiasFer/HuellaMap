"""Lee el feed de un grupo con Playwright y la sesión de un usuario miembro."""
import asyncio
import json
import logging
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from playwright.async_api import async_playwright

from ...application.ports import GroupFeed, SessionExpired
from .parser import (
    find_group_name,
    find_stories,
    group_key,
    parse_documents,
    published_at,
    to_post,
    walk,
)

log = logging.getLogger(__name__)

HEAVY_RESOURCES = {"image", "media", "font"}


async def skip_heavy_resources(route) -> None:
    """Sin esto llenan la caché de Chromium, que descarta respuestas aún sin leer."""
    if route.request.resource_type in HEAVY_RESOURCES:
        await route.abort()
    else:
        await route.continue_()


def load_cookies(path: Path) -> list:
    """Adapta el export de Cookie-Editor al formato de Playwright."""
    same_site = {"no_restriction": "None", "none": "None", "strict": "Strict"}
    cookies = []
    for c in json.loads(path.read_text(encoding="utf-8")):
        cookie = {
            "name": c["name"],
            "value": c["value"],
            "domain": c["domain"],
            "path": c.get("path", "/"),
            "secure": bool(c.get("secure", True)),
            "httpOnly": bool(c.get("httpOnly", False)),
            "sameSite": same_site.get(str(c.get("sameSite")).lower(), "Lax"),
        }
        if c.get("expirationDate"):
            cookie["expires"] = int(c["expirationDate"])
        cookies.append(cookie)
    return cookies


class FacebookFeedSource:
    def __init__(self, cookies_file: Path, headless: bool, max_scrolls: int):
        self._cookies_file = cookies_file
        self._headless = headless
        self._max_scrolls = max_scrolls

    async def __aenter__(self):
        cookies = load_cookies(self._cookies_file)
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(headless=self._headless)
        self._context = await self._browser.new_context(
            viewport={"width": 1280, "height": 800}, locale="es-EC"
        )
        await self._context.add_cookies(cookies)
        await self._context.route("**/*", skip_heavy_resources)
        return self

    async def __aexit__(self, *_):
        await self._browser.close()
        await self._playwright.stop()

    async def read_group(
        self, key: str, monitored: set[str], cutoff_for: Callable[[str], datetime]
    ) -> GroupFeed:
        stories, tasks, unread = {}, set(), 0
        aliases = {key}

        def add(text):
            for story in find_stories(text):
                if group_key(story["permalink_url"]) in aliases:
                    stories.setdefault(story["post_id"], story)

        async def read(response):
            nonlocal unread
            try:
                add(await response.text())
            except Exception as exc:
                unread += 1
                log.warning("  respuesta no leída: %s", exc)

        def on_response(response):
            name = response.request.headers.get("x-fb-friendly-name", "")
            if "/api/graphql/" in response.url and name.startswith("GroupsCometFeed"):
                task = asyncio.create_task(read(response))
                tasks.add(task)
                task.add_done_callback(tasks.discard)

        page = await self._context.new_page()
        try:
            page.on("response", on_response)
            await page.goto(
                f"https://www.facebook.com/groups/{key}/?sorting_setting=CHRONOLOGICAL",
                wait_until="domcontentloaded", timeout=60_000,
            )
            await asyncio.sleep(4)
            logged_in = any(c["name"] == "c_user" for c in await self._context.cookies())
            if not logged_in or re.search(r"login|checkpoint|two_step", page.url):
                raise SessionExpired("sesión inválida: vuelve a exportar cookies.json")

            # Las primeras publicaciones vienen dentro del HTML, no por GraphQL.
            scripts = await page.eval_on_selector_all(
                'script[type="application/json"]', "els => els.map(e => e.textContent)"
            )
            group_id = key
            if not key.isdigit():
                match = re.search(r'"groupID":"(\d+)"', "\n".join(scripts))
                if not match:
                    raise RuntimeError("no se encontró el ID numérico del grupo")
                group_id = match.group(1)
            # Los enlaces de los posts pueden usar el ID o el nombre: se aceptan ambos.
            aliases.add(group_id)
            for text in scripts:
                if group_id in text:
                    aliases.update(
                        group_key(n.get("url")) for n in walk(parse_documents(text))
                        if n.get("__typename") == "Group" and n.get("id") == group_id
                    )
            aliases.discard(None)
            names = (find_group_name(parse_documents(t), group_id) for t in scripts if group_id in t)
            group_name = next(filter(None, names), group_id)
            cutoff = cutoff_for(group_id)
            log.info("  %s, desde %s", group_name, cutoff.isoformat())
            for text in scripts:
                if "post_id" in text:
                    add(text)

            def reached_cutoff():
                # 3 seguidas, para que un post fijado y viejo no corte la corrida.
                last = list(stories.values())[-3:]
                return len(last) == 3 and all(published_at(s) < cutoff for s in last)

            scrolls = idle = 0
            while not reached_cutoff() and scrolls < self._max_scrolls and idle < 4:
                before = len(stories)
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                for _ in range(12):  # hasta 6 s, pero sigue apenas lleguen publicaciones
                    await asyncio.sleep(0.5)
                    if len(stories) > before:
                        break
                await asyncio.sleep(1)
                if tasks:
                    await asyncio.gather(*tasks)
                idle = 0 if len(stories) > before else idle + 1
                scrolls += 1
            if not reached_cutoff():
                log.warning("  no se llegó a la fecha de corte (%d scrolls)", scrolls)
        finally:
            await page.close()

        if not stories:
            raise RuntimeError("no se leyó ninguna publicación")
        recent = [s for s in stories.values() if published_at(s) >= cutoff]
        posts = [p for s in recent if (p := to_post(s, group_id, group_name, monitored))]
        return GroupFeed(
            group_id=group_id,
            group_name=group_name,
            newest_at=max(published_at(s) for s in stories.values()),
            complete=reached_cutoff() and not unread,
            discarded=len(recent) - len(posts),
            posts=posts,
        )
