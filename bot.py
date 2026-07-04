"""
Amazon India Deal -> Telegram Channel poster.

Data source: direct scrape of amazon.in product pages listed in asins.txt.
The affiliate tag is appended to the URL at post time — this requires no
PA-API approval, but scraping itself is still against Amazon's ToS and the
Associates Operating Agreement. See README before running this at scale.

State (last posted price per ASIN) persists in state.json, which the
GitHub Actions workflow commits back to the repo after every run.
"""

import json
import os
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

# ---- Config from environment (set as GitHub Actions secrets) ----
TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHANNEL_ID = os.environ["TELEGRAM_CHANNEL_ID"]  # e.g. "@yourchannel" or "-1001234567890"
AFFILIATE_TAG = os.environ["AMAZON_AFFILIATE_TAG"]        # e.g. "yourtag-21"

# Minimum price drop % before we bother posting (avoids spamming on noise)
MIN_DISCOUNT_PERCENT = float(os.environ.get("MIN_DISCOUNT_PERCENT", "15"))

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-IN,en;q=0.9",
}

BASE_DIR = Path(__file__).parent
ASIN_FILE = BASE_DIR / "asins.txt"
STATE_FILE = BASE_DIR / "state.json"


def load_asins() -> list[str]:
    """
    Combines your manually curated watchlist (asins.txt) with auto-discovered
    ASINs from the deals page. Manual entries are checked every run
    regardless of discount size at time of discovery; auto-discovered ones
    still pass through MIN_DISCOUNT_PERCENT before posting, so junk deals
    get filtered rather than flooding the channel.
    """
    manual = []
    if ASIN_FILE.exists():
        lines = ASIN_FILE.read_text().splitlines()
        manual = [l.strip() for l in lines if l.strip() and not l.startswith("#")]
    else:
        print(f"No {ASIN_FILE} found — continuing with auto-discovery only.")

    auto_discover = os.environ.get("AUTO_DISCOVER_DEALS", "true").lower() == "true"
    discovered = discover_asins_from_deals_page() if auto_discover else []

    combined = manual + [a for a in discovered if a not in manual]
    print(f"Watchlist: {len(manual)} manual + {len(discovered)} discovered = {len(combined)} total")
    return combined


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2))


def discover_asins_from_deals_page(max_items: int = 40) -> list[str]:
    """
    Scrape amazon.in's deals listing page for candidate ASINs using a real
    headless browser (Playwright), since a plain `requests` call returns
    zero deal tiles — confirmed empirically: the page ships an empty shell
    and populates deal cards via client-side JS after load. `requests`
    never executes that JS, so it never sees the tiles.

    Still fragile: Amazon can change the wait target, the grid layout, or
    add bot-detection challenges that Playwright's default headless
    fingerprint gets flagged by. This gets you past the JS-rendering
    problem specifically — it does not eliminate blocking risk generally.
    """
    from playwright.sync_api import sync_playwright

    asins = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(
                user_agent=HEADERS["User-Agent"],
                locale="en-IN",
            )
            page.goto("https://www.amazon.in/deals", timeout=30000)
            # Give client-side rendering time to populate deal tiles.
            page.wait_for_timeout(4000)

            html = page.content()
            browser.close()
    except Exception as e:
        print(f"Deals page render failed: {e}")
        return []

    soup = BeautifulSoup(html, "html.parser")

    for el in soup.select("[data-asin]"):
        asin = el.get("data-asin", "").strip()
        if asin and re.fullmatch(r"[A-Z0-9]{10}", asin) and asin not in asins:
            asins.append(asin)
        if len(asins) >= max_items:
            break

    if not asins:
        # Fallback: pull ASINs out of any /dp/ links in the rendered page
        for link in soup.select("a[href*='/dp/']"):
            match = re.search(r"/dp/([A-Z0-9]{10})", link.get("href", ""))
            if match and match.group(1) not in asins:
                asins.append(match.group(1))
            if len(asins) >= max_items:
                break

    print(f"Discovered {len(asins)} candidate ASIN(s) from deals page")
    return asins


def _parse_price(text: str) -> float | None:
    """Turn '₹1,234.00' or '1,234' into 1234.0. Returns None if unparseable."""
    if not text:
        return None
    cleaned = re.sub(r"[^\d.]", "", text)
    try:
        return float(cleaned)
    except ValueError:
        return None


def fetch_item_scrape(asin: str) -> dict | None:
    """
    Scrape title/price/image directly from the amazon.in product page.

    Fragile by nature: Amazon changes their HTML/CSS selectors without
    notice, and requests using a static header set will eventually get
    CAPTCHA'd or blocked outright. This is not a stable long-term data
    source — treat breakage here as expected, not a bug to chase forever.
    """
    url = f"https://www.amazon.in/dp/{asin}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
    except requests.RequestException as e:
        print(f"Request failed for {asin}: {e}")
        return None

    if resp.status_code != 200:
        print(f"{asin}: got status {resp.status_code} (possibly blocked/CAPTCHA)")
        return None

    soup = BeautifulSoup(resp.text, "html.parser")

    title_el = soup.select_one("#productTitle")
    title = title_el.get_text(strip=True) if title_el else None

    # Amazon uses several different markup patterns for price depending on
    # category/layout test group — try a few known selectors in order.
    price_el = (
        soup.select_one("span.a-price.a-text-price.a-size-medium.apexPriceToPay span.a-offscreen")
        or soup.select_one("span.a-price span.a-offscreen")
        or soup.select_one("#priceblock_dealprice")
        or soup.select_one("#priceblock_ourprice")
    )
    current_price = _parse_price(price_el.get_text()) if price_el else None

    was_price_el = soup.select_one("span.a-price.a-text-price span.a-offscreen")
    was_price = _parse_price(was_price_el.get_text()) if was_price_el else None

    image_el = soup.select_one("#landingImage")
    image = image_el.get("src") if image_el else None

    if not title or current_price is None or not image:
        print(f"{asin}: could not extract required fields (page structure may have changed)")
        return None

    affiliate_url = f"https://www.amazon.in/dp/{asin}?tag={AFFILIATE_TAG}&linkCode=ogi"

    return {
        "asin": asin,
        "title": title,
        "image": image,
        "current_price": current_price,
        "was_price": was_price,
        "url": affiliate_url,
    }


def build_caption(item: dict, previous_price: float | None) -> str:
    current = item["current_price"]
    was = previous_price or item.get("was_price")

    lines = [f"🔥 <b>{item['title'][:150]}</b>"]

    if was and was > current:
        discount = round((was - current) / was * 100)
        lines.append(f"~₹{was:,.0f}~ → <b>₹{current:,.0f}</b> ({discount}% off)")
    else:
        lines.append(f"<b>₹{current:,.0f}</b>")

    lines.append(f'\n🛒 <a href="{item["url"]}">Buy on Amazon</a>')
    return "\n".join(lines)


def post_to_telegram(item: dict, caption: str) -> bool:
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    payload = {
        "chat_id": TELEGRAM_CHANNEL_ID,
        "photo": item["image"],
        "caption": caption,
        "parse_mode": "HTML",
    }
    resp = requests.post(url, data=payload, timeout=30)
    if resp.status_code != 200:
        print(f"Telegram post failed for {item['asin']}: {resp.status_code} {resp.text}")
        return False
    return True


def main() -> None:
    asins = load_asins()
    if not asins:
        print("No ASINs to process. Exiting.")
        return

    state = load_state()
    posted = 0

    for asin in asins:
        item = fetch_item_scrape(asin)
        time.sleep(3)  # space out requests; doesn't prevent blocking, just slows it

        if item is None:
            print(f"Skipping {asin}: could not fetch item data")
            continue

        previous_price = state.get(asin, {}).get("last_price")
        current_price = item["current_price"]

        # Skip if we've already posted this exact price
        if previous_price == current_price:
            print(f"{asin}: no price change, skipping")
            continue

        # Skip if the drop doesn't clear our threshold (avoid noise-posting)
        reference_price = previous_price or item.get("was_price")
        if reference_price and reference_price > 0:
            discount_pct = (reference_price - current_price) / reference_price * 100
            if discount_pct < MIN_DISCOUNT_PERCENT:
                print(f"{asin}: discount {discount_pct:.1f}% below threshold, skipping")
                state.setdefault(asin, {})["last_price"] = current_price
                continue

        caption = build_caption(item, previous_price)
        if post_to_telegram(item, caption):
            posted += 1
            state[asin] = {"last_price": current_price, "last_posted_ts": int(time.time())}
            time.sleep(2)  # be polite to Telegram's rate limits

    save_state(state)
    print(f"Done. Posted {posted} deal(s).")


if __name__ == "__main__":
    main()
