import asyncio
import json
import os
import sys
from datetime import datetime
from playwright.async_api import async_playwright

# ── Config ────────────────────────────────────────────────────────────────────
URL = (
    "https://www.resale.arcteryx.com/collections/mens"
    "?refinementList%5Bmeta.trove-facets.size%5D%5B0%5D=M"
    "&refinementList%5Bmeta.trove-facets.category%5D%5B0%5D=Shell%20Jackets"
    "&refinementList%5Bmeta.trove-facets.category%5D%5B1%5D=Fleece"
    "&refinementList%5Bmeta.trove-facets.category%5D%5B2%5D=Insulated%20Jackets"
    "&refinementList%5Bmeta.trove-facets.condition%5D%5B0%5D=Excellent"
)

SEEN_ITEMS_FILE = "seen_items.json"
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

# ── Telegram ──────────────────────────────────────────────────────────────────
async def send_telegram(session, text: str):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    resp = await session.post(url, data=json.dumps(payload),
                               headers={"Content-Type": "application/json"})
    return await resp.json()


# ── State ─────────────────────────────────────────────────────────────────────
def load_seen() -> set:
    if os.path.exists(SEEN_ITEMS_FILE):
        with open(SEEN_ITEMS_FILE) as f:
            return set(json.load(f))
    return set()


def save_seen(ids: set):
    with open(SEEN_ITEMS_FILE, "w") as f:
        json.dump(sorted(ids), f, indent=2)


# ── Scraper ───────────────────────────────────────────────────────────────────
async def scrape_products() -> list[dict]:
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            args=["--no-sandbox", "--disable-setuid-sandbox"]
        )
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 900},
        )
        page = await context.new_page()

        print(f"[{datetime.utcnow():%Y-%m-%d %H:%M:%S} UTC] Loading page...")
        await page.goto(URL, wait_until="networkidle", timeout=60_000)

        # Give JS time to render product cards after network settles
        await page.wait_for_timeout(3_000)

        # Try to grab all product card links — Trove renders <a href="/products/...">
        products = await page.evaluate("""
            () => {
                const seen = new Set();
                const results = [];

                // Collect all links pointing to individual product pages
                const anchors = document.querySelectorAll('a[href*="/products/"]');
                anchors.forEach(a => {
                    const href = a.href;
                    if (seen.has(href)) return;
                    seen.add(href);

                    // Walk up to find the card container for richer data
                    const card = a.closest('article, li, [class*="card"], [class*="Card"], [class*="item"], [class*="Item"]') || a;

                    const titleEl = card.querySelector(
                        'h2, h3, h4, [class*="title"], [class*="Title"], [class*="name"], [class*="Name"]'
                    );
                    const priceEl = card.querySelector(
                        '[class*="price"], [class*="Price"], [data-testid*="price"]'
                    );
                    const imgEl = card.querySelector('img');

                    results.push({
                        url: href,
                        id: href.split('/products/')[1]?.split('?')[0] || href,
                        title: (titleEl?.innerText || a.innerText || '').trim().slice(0, 120),
                        price: (priceEl?.innerText || '').trim(),
                        image: imgEl?.src || '',
                    });
                });

                return results;
            }
        """)

        await browser.close()

        # Deduplicate by ID just in case
        seen_ids = set()
        unique = []
        for p in products:
            if p["id"] not in seen_ids:
                seen_ids.add(p["id"])
                unique.append(p)

        print(f"  Found {len(unique)} products on page")
        return unique


# ── Main ──────────────────────────────────────────────────────────────────────
async def main():
    import aiohttp

    seen_ids = load_seen()
    print(f"  Previously seen: {len(seen_ids)} items")

    products = await scrape_products()

    if not products:
        print("  No products found — page may not have rendered correctly.")
        sys.exit(1)

    new_items = [p for p in products if p["id"] not in seen_ids]
    print(f"  New items: {len(new_items)}")

    async with aiohttp.ClientSession() as session:
        if new_items:
            for item in new_items:
                title = item["title"] or "Arc'teryx item"
                price = f"  {item['price']}" if item["price"] else ""
                msg = (
                    f"🧥 <b>New Arc'teryx item!</b>\n"
                    f"{title}{price}\n"
                    f'<a href="{item["url"]}">View listing</a>'
                )
                result = await send_telegram(session, msg)
                if result.get("ok"):
                    print(f"  Notified: {title}")
                else:
                    print(f"  Telegram error: {result}")
        else:
            print("  No new items — nothing to notify.")

    # Always update seen set with everything currently on page
    all_ids = seen_ids | {p["id"] for p in products}
    save_seen(all_ids)
    print(f"  Saved {len(all_ids)} total seen items")


if __name__ == "__main__":
    asyncio.run(main())
