# Amazon India Deal → Telegram Bot

Scheduled GitHub Actions job (not a persistent daemon) that checks a list of
ASINs via Amazon's PA-API, and posts price-drop deals with your affiliate
link to a Telegram channel.

## Data source: direct scraping (read this first)

This version scrapes product pages on amazon.in directly with `requests` +
`BeautifulSoup`, and appends your affiliate tag to the URL at post time.
No PA-API approval needed to run it. That's the whole appeal — and the
whole risk profile:

- **This violates Amazon's site Terms of Service and the Associates
  Operating Agreement.** The affiliate tag being appended after scraping
  doesn't change that; it just means the tag tracking your account is on
  content sourced in violation of the agreement you accepted to get that
  tag. If Amazon audits your account's traffic pattern, this is what they'd
  flag.
- **It's fragile.** Amazon changes page markup without notice. The
  selectors in `fetch_item_scrape()` are current as of this writing and
  will eventually break. Expect maintenance, not a "set and forget" bot.
- **It will eventually get rate-limited or CAPTCHA'd**, especially running
  from GitHub Actions' shared IP ranges rather than a residential IP.
  There's no reliable fix for this that isn't itself a further ToS
  violation (rotating proxies, IP masking).

If you later become PA-API eligible (3 qualifying sales within 180 days of
joining Associates), swap `fetch_item_scrape()` for an API call — it's a
straight drop-in since the rest of the pipeline (state tracking, Telegram
posting) doesn't care where the data came from.

## Setup

### 1. Telegram
- Create a bot via [@BotFather](https://t.me/BotFather), get the bot token.
- Add the bot as an admin of your channel.
- Get your channel ID (numeric, looks like `-1001234567890`) — easiest way
  is to forward a channel message to [@userinfobot](https://t.me/userinfobot),
  or use `@username` directly if your channel is public.

### 2. Repo secrets
In your GitHub repo: Settings → Secrets and variables → Actions → New repository secret.
Add each of:

| Secret name | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | from BotFather |
| `TELEGRAM_CHANNEL_ID` | your channel ID or `@handle` |
| `AMAZON_AFFILIATE_TAG` | your Associates tracking ID (e.g. `yourtag-21`) |

### 3. ASIN list
Edit `asins.txt` — one ASIN per line. This is the product catalog the bot
watches. There's no discovery step; you decide what to track.

### 4. Enable the workflow
Push this repo to GitHub. The workflow in
`.github/workflows/post-deals.yml` runs every 30 minutes automatically.
You can also trigger it manually from the Actions tab
(`workflow_dispatch`) to test before waiting on the schedule.

## Automatic deal discovery

By default (`AUTO_DISCOVER_DEALS=true`), the bot also scrapes
`amazon.in/deals` for candidate ASINs on every run, on top of whatever's in
`asins.txt`. Discovered items still have to clear `MIN_DISCOUNT_PERCENT`
before posting — discovery finds candidates, it doesn't bypass the quality
filter.

**This is the least-tested part of the whole repo.** [Guessing] The deals
page may be JS-rendered rather than static HTML, in which case
`discover_asins_from_deals_page()` will return an empty list every time —
check the "Discovered N candidate ASIN(s)" log line after your first
manual run. If it's consistently 0, the fix is a headless-browser render
step (Playwright), not a selector tweak, and that's a bigger change than
this repo currently makes.

Set `AUTO_DISCOVER_DEALS` to `"false"` in the workflow env to fall back to
manual-watchlist-only behavior if discovery turns out to be unreliable or
you decide you'd rather curate by hand.

## Known limitations

- **No real background process.** Each run is a fresh container; nothing
  persists except what's committed to `state.json`. If two runs somehow
  overlap or the commit-back step fails, state can drift — check the
  Actions log if deals stop posting.
- **Cron timing isn't exact.** GitHub's scheduler can delay runs under
  platform load, especially on the hour.
- **Selector breakage.** If `fetch_item_scrape` starts returning `None` for
  everything, the first thing to check is whether Amazon changed the HTML
  structure — inspect a live product page and update the CSS selectors.
- **Blocking/CAPTCHA.** If status codes come back as 503 or the response
  body doesn't contain the expected elements even on a known-good ASIN,
  you're likely being rate-limited. Slowing the schedule down is the only
  low-risk mitigation; there isn't a way to make this fully reliable
  without escalating into further ToS violations.
- **`MIN_DISCOUNT_PERCENT`** defaults to 15% to avoid spamming your channel
  every time a price wiggles by ₹10. Set it via a repo variable/secret if
  you want a different threshold.

## Extending to Pinterest

Since you're already posting to Pinterest via Make.com, the cleanest split
is: keep this repo doing Telegram only, and have Make.com watch the same
Telegram channel (via a Telegram trigger module) to mirror posts to
Pinterest. That keeps the Amazon-facing logic in one place instead of
duplicated across two systems.
