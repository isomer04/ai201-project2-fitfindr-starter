# FitFindr

FitFindr is a multi-tool AI agent that helps users find secondhand clothing, figure out how to style it with what they already own, and generate a shareable "fit card" caption — all from a single natural-language query.

## Demo

📹 **[Watch the walkthrough on Loom](https://www.loom.com/share/2284ab01643a4744be69ced177847860)**

## Setup

```bash
python -m venv .venv
source .venv/Scripts/activate   # Windows (Git Bash)
pip install -r requirements.txt
```

Create a `.env` file in the repo root:

```
GROQ_API_KEY=your_key_here
```

Run the app:

```bash
python app.py
```

Then open the URL printed in the terminal (usually `http://localhost:7860`).

Run the tests:

```bash
pytest tests/
```

---

## Tool Inventory

### `search_listings(description: str, size: str | None, max_price: float | None) -> list[dict]`

Searches `data/listings.json` for items matching the user's request.

- **Inputs:**
  - `description` (str) — free-text keywords (e.g. `"vintage graphic tee"`), tokenized into lowercase word tokens and matched against word tokens extracted from each listing's `title`, `description`, and `style_tags`. Word-token matching (not raw substring) prevents accidental matches like `"tee"` matching the substring inside `"committee"`.
  - `size` (str or None) — token-based match against the listing's `size` field: the query size is split into normalized tokens (e.g. `"S/M"` → `{s, m}`) and a listing matches only if **all** of the query's tokens appear in the listing's size tokens. This avoids substring false positives (a query for `"S"` won't match `"One Size"` or `"XL (oversized)"`, and `"L"` won't match `"L30"` in a pant-length size). `None` skips size filtering.
  - `max_price` (float or None) — inclusive price ceiling. `None` skips price filtering.
- **Output:** A list of listing dicts (`id`, `title`, `description`, `category`, `style_tags`, `size`, `condition`, `price`, `colors`, `brand`, `platform`), filtered by price/size, scored by `matches / sqrt(word_count)` (where `matches` is the number of query keywords that appear as word tokens in the listing's text), and sorted best-match first. The square-root normalization penalizes keywords that are diluted across a long description, so a 3-word listing with all 3 keywords ranks above a 15-word listing with the same 3 keywords buried in unrelated text. Returns `[]` if nothing matches.
- **Purpose:** Finds candidate secondhand items for the agent to work with.

### `suggest_outfit(new_item: dict, wardrobe: dict) -> str`

Asks the LLM to suggest outfit combinations pairing a new item with the user's existing wardrobe.

- **Inputs:**
  - `new_item` (dict) — a listing dict, typically the top result from `search_listings`.
  - `wardrobe` (dict) — `{"items": [...]}`, each item having `id`, `name`, `category`, `colors`, `style_tags`, `notes`. `items` may be empty.
- **Output:** A non-empty string with 1-2 outfit suggestions. If the wardrobe has items, it names specific wardrobe pieces by name. If the wardrobe is empty, it gives general styling advice for the item instead.
- **Purpose:** Turns a single item into a wearable outfit idea grounded in the user's actual closet.

### `create_fit_card(outfit: str, new_item: dict) -> str`

Generates a short, casual, shareable caption for the outfit.

- **Inputs:**
  - `outfit` (str) — the outfit suggestion string from `suggest_outfit`.
  - `new_item` (dict) — the listing dict for the thrifted item.
- **Output:** A 2-4 sentence casual caption mentioning the item, price, and platform, written at a high LLM temperature so it varies between calls. If `outfit` is empty, returns the string `"Can't generate a fit card: no outfit suggestion was provided."` instead of calling the LLM.
- **Purpose:** Produces the final, postable artifact of the whole interaction.

### `compare_price(item: dict, listings: list[dict] | None = None) -> dict` *(stretch)*

Estimates whether a listing's price is fair against comparable items already in the dataset. No LLM call — pure data, fully deterministic and unit-testable offline.

- **Inputs:**
  - `item` (dict) — a listing dict (typically the selected item). Uses its `id`, `category`, `style_tags`, and `price`.
  - `listings` (list[dict] or None) — the dataset to compare against; defaults to `load_listings()`. Overridable for testing.
- **Output:** `{"verdict", "message", "median", "n_comparables", "item_price"}`. Comparables are same-`category` listings that share ≥1 `style_tag` (widening to category-only if fewer than 3 such matches); `verdict` is `"great_deal"` (price ≤ 0.85× median), `"fair"` (within ±15%), `"pricey"` (≥ 1.15× median), or `"unknown"` when no comparables exist. `message` is a one-line human summary (e.g. *"$18.00 is a steal — comparable tops typically go for ~$24.00 (based on 6 similar listings)."*).
- **Purpose:** Tells the user whether a find is actually a deal before they buy it.

### `get_trends(size: str | None = None, listings=None, trends_data=None) -> dict` *(stretch)*

Surfaces what styles are currently trending, narrowed to the user's size. No LLM call. Because there's no live fashion-platform API in this offline project, "what's trending" is read from a curated feed (`data/trends.json`) that simulates recently-popular tags, then cross-referenced with live inventory — swapping in a real API/scrape later is a one-function change.

- **Inputs:**
  - `size` (str or None) — size to filter available examples by (same `_size_tokens` logic as `search_listings`). `None` = all sizes.
  - `listings` / `trends_data` — optional overrides; default to `load_listings()` and `load_trends()`.
- **Output:** `{"size", "trends", "message"}`, where `trends` is a ≤5-entry list of `{tag, rank, available_examples}` ordered by the feed's rank, and `available_examples` are titles of in-stock listings carrying that tag in the requested size. A missing/empty feed returns `{"trends": [], "message": "Trend data is unavailable right now."}`.
- **Purpose:** Connects "what's popular right now" to "what you can actually buy in your size."

---

## How the Planning Loop Works

`run_agent(query, wardrobe)` in `agent.py` is not a fixed pipeline — it branches based on what each tool returns:

1. **Parse** the query into `description`, `size`, and `max_price` using regex (e.g. `"size M"` → `size="M"`, `"under $30"` → `max_price=30.0`; the remaining text becomes `description`).
2. **Call `get_trends(size)`** *(stretch)* and store `session["trends"]`. This runs up front so the trends panel is populated on **every** path — including the no-results branch below.
3. **Search with automatic retry** *(stretch)* — `_search_with_retry` calls `search_listings`, and if the exact query returns `[]` it retries with progressively looser filters (drop size → drop price → drop both), stopping at the first hit. It returns `(results, adjustments)`.
   - **If `results == []` even after loosening:** the loop sets `session["error"]` to a message that restates which filters were applied and suggests loosening them or rewording the description, then **returns immediately**. `suggest_outfit`/`create_fit_card` are never called — the key conditional branch that makes the loop "real": behavior visibly changes based on the search outcome.
   - **If `results` is non-empty:** the top result becomes `session["selected_item"]`. If the result was only found by relaxing filters, `session["notice"]` records exactly what was adjusted (shown above the listing in the UI).
4. **Call `compare_price(selected_item)`** *(stretch)* and store `session["price_assessment"]` — a fair/great-deal/pricey verdict vs. comparable listings. Pure data, never blocks the loop.
5. **Call `suggest_outfit(selected_item, wardrobe)`** and store the result.
6. **Call `create_fit_card(outfit_suggestion, selected_item)`** and store the result.
7. Return the completed `session`.

The loop terminates either at step 3 (error branch) or after step 6 (success branch) — both are well-defined end states.

---

## State Management

A single `session` dict is created at the start of `run_agent()` and carried through the whole interaction — nothing is re-entered by the user:

| Key | Set by | Consumed by |
|---|---|---|
| `query`, `parsed` | query parsing | `search_listings` |
| `search_results`, `selected_item` | `search_listings` | `suggest_outfit`, `create_fit_card` |
| `wardrobe` | caller (Gradio) | `suggest_outfit` |
| `outfit_suggestion` | `suggest_outfit` | `create_fit_card` |
| `fit_card` | `create_fit_card` | final output |
| `trends` *(stretch)* | `get_trends` (before search) | 🔥 trends panel |
| `price_assessment` *(stretch)* | `compare_price` | 💰 price-check panel |
| `adjustments`, `notice` *(stretch)* | `_search_with_retry` | listing panel (notice prepended) |
| `error` | early-exit branch | final output |

`session["selected_item"]` is passed by reference into `compare_price`, `suggest_outfit`, and `create_fit_card` — it's the exact same dict returned by `search_listings`, so the item's title/price/platform stay consistent across the whole interaction. `app.py`'s `handle_query()` reads the finished `session` dict and maps it to the five UI panels (listing, outfit, fit card, price check, trends).

---

## Error Handling

| Tool | Failure mode | Agent response |
|---|---|---|
| `search_listings` | No listings match (after price/size filtering and word-token scoring) | Returns `[]`. The loop **first retries** via `_search_with_retry`, progressively dropping the size then the price filter; if a looser search hits, it proceeds and records what was relaxed in `session["notice"]`. Only if **every** loosened attempt is still empty does the loop set `session["error"]` (naming the applied filters, omitting the clause when none were set) and stop — `suggest_outfit`/`create_fit_card` are not called. |
| `compare_price` *(stretch)* | No comparable listings exist (e.g. the only item in its category) | Returns `{"verdict": "unknown", "message": "Not enough comparable listings to judge this price.", "median": None, ...}` instead of dividing by an empty set. Never raises; the loop continues and the UI shows the "unknown" message. |
| `get_trends` *(stretch)* | Trends feed (`data/trends.json`) missing/empty, or no inventory in the requested size | Missing/empty feed → `{"trends": [], "message": "Trend data is unavailable right now."}` (`load_trends` returns `{}` rather than raising). Size with no inventory → still lists trending tags with empty `available_examples` and a "nothing in stock in that size" note. Never raises. |
| `profile_store` *(stretch)* | Profile file missing/corrupt; save fails (disk/permissions) | `load_profile()` catches `FileNotFoundError`/`JSONDecodeError`/`OSError` and returns a shape-normalized default profile, overlaying only correctly-typed preference fields (a hand-edited `max_budget` of `"40"` is dropped rather than crashing `app.py`'s `f"${max_budget:g}"` formatting). A failed `save_profile` is caught in the Gradio save handler and reported as a non-fatal status message, so the rest of the app keeps working. |
| `suggest_outfit` | Wardrobe is empty, or the Groq call raises an LLM-class error **or returns an empty completion** | If `wardrobe["items"]` is empty, the prompt asks for general styling advice instead of wardrobe-specific pairings. If the Groq API call raises a `ValueError`, `GroqError`, `APIError`, or `APIConnectionError` **or comes back with only whitespace**, the function returns a templated suggestion built from the item's `category`/`style_tags` so the loop can still proceed (a successful-but-empty response is treated as a failure, never surfaced as a blank panel). **Programmer errors (`KeyError`, `TypeError`, etc.) are intentionally NOT caught** — they propagate so bugs surface to the developer instead of being silently hidden behind the fallback string. Failures are logged via `logger.warning`. |
| `create_fit_card` | `outfit` is empty/whitespace, or the Groq call raises an LLM-class error **or returns an empty completion** | If `outfit` is empty, returns `"Can't generate a fit card: no outfit suggestion was provided."` without calling the LLM. If the Groq call raises any of the same LLM-class exceptions **or comes back with only whitespace**, returns a templated caption built from the item's title/price/platform plus the outfit text verbatim. Programmer errors propagate as above. |

**Concrete example from testing** (`designer ballgown size XXS under $5`):

```
session["error"] = "No listings matched 'designer ballgown' (size: XXS, under $5.00).
Try removing the size filter, raising your budget, or using broader keywords."
session["outfit_suggestion"] = None
session["fit_card"] = None
```

The Gradio UI shows this message in the "Top listing found" panel and leaves the other two panels empty, rather than crashing or showing nothing.

---

## Spec Reflection

**How the spec helped:** Writing out the exact branch logic for `search_listings` returning `[]` in `planning.md` *before* coding meant the early-return in `run_agent()` was a direct translation of the spec — no guessing about what "handle no results" should mean in practice.

**Where implementation diverged (query parsing):** The spec described query parsing only loosely ("extract description, size, max_price"). In practice, getting a clean `description` required stripping filler words ("looking for", "what's out there", "and", etc.) after pulling out the size/price tokens — otherwise the leftover description string included phrases like "what's out there and how would I style it" which hurt the keyword-matching score in `search_listings`. This filler-stripping step wasn't in the original plan but was necessary for the parser to produce a usable `description`.

**Where implementation diverged (size matching):** The spec (`planning.md`, Tool 1) described size filtering as a "case-insensitive substring match." During testing that produced false positives — a query for size `"S"` matched `"One Size"` and `"XL (oversized)"` because the letter "s" appears in those strings, and `"L"` matched the `"L30"` pant-length token. I replaced the substring check with token-based matching (`_size_tokens` splits both the query and the listing size into normalized tokens and requires the query's tokens to be a subset), which eliminated the false matches while still letting `"M"` match `"S/M"`.

**Where implementation diverged (keyword matching + scoring):** The spec said the score was "how many description keywords overlap" the listing text. The first implementation did `sum(1 for kw in keywords if kw in haystack)` — a raw substring check on the lowercased blob. Two problems showed up:

1. **Substring inflation.** A query for `"tee"` matched the substring `"tee"` anywhere it appeared, including inside unrelated words like `"committee"`. A listing with three accidental substring matches could outrank a listing with one real word match.
2. **Length bias.** Longer listing descriptions scored higher simply because there were more chances to contain a keyword by accident. A terse 3-word description with all 3 query keywords would tie a 15-word description with the same 3 keywords buried in unrelated text.

I replaced the substring check with `_word_tokens(description) & _word_tokens(haystack)` (an exact-word intersection), and added a normalized score `matches / sqrt(word_count)` so denser matches rank above diluted ones. The square root (rather than a straight division) keeps longer detailed listings slightly preferred over terse ones, but the penalty grows sublinearly. A test (`test_search_results_sorted_by_relevance`) guards against future regressions to substring matching.

**Where implementation diverged (exception handling):** The spec said the tools "catch the exception" from the Groq call and fall back to templated text. I implemented this with bare `except Exception`, which was over-broad — it would also catch `KeyError`/`TypeError` from a bug in the prompt-building code and silently turn it into a generic fallback string, hiding the bug. I narrowed the catch to `_LLM_FAILURE = (ValueError, GroqError, APIError, APIConnectionError)` so programmer errors propagate to the developer, and added `logger.warning(...)` so the silent failures aren't completely silent. This wasn't called out in the spec, but the spec's intent ("catch API failures, return a fallback") is preserved.

**Where implementation diverged (listings loading):** The spec didn't say anything about caching, but `search_listings` is called once per `run_agent` invocation and a single Gradio session can make many calls in a row. I added `@lru_cache(maxsize=1)` to `load_listings()` so the JSON file is parsed once per process instead of once per search. `search_listings` then wraps the cached list in `list(...)` so filter/sort operations can never accidentally mutate the cached object.

---

## Recent Improvements (Round 2)

After the initial implementation, a code review surfaced five concrete issues. All were addressed:

| # | Issue | Fix |
|---|---|---|
| 1 | `search_listings` used raw substring matching for keywords, inflating scores via accidental matches like `"tee"` → `"committee"` | Switched to word-token intersection + `matches / sqrt(word_count)` normalized score |
| 2 | `search_listings` re-read and re-parsed `listings.json` on every call | Added `@lru_cache(maxsize=1)` to `load_listings()`; defensive `list(...)` copy in `search_listings` to prevent cache mutation |
| 3 | Bare `except Exception` in `suggest_outfit`/`create_fit_card` would silently swallow programmer errors (KeyError, TypeError, etc.) | Narrowed to `_LLM_FAILURE = (ValueError, GroqError, APIError, APIConnectionError)` + `logger.warning(...)` |
| 4 | `run_agent` had no happy-path test, no test for no-results-with-no-filters, and no test for the API-error fallback path | Added 6 new tests (suite grew from 16 → 22): happy-path-with-mock, no-results-no-filters, API-error fallback for both LLM-using tools, word-token regression guard, and relevance-order guard |
| 5 | Gradio output components needed verification for HTML-escape safety | Confirmed all three are `gr.Textbox` (plain text, no HTML rendering) — no code change needed |

All 22 tests passed at the end of Round 2.

---

## Recent Improvements (Round 3)

A second code review surfaced five more issues. Each was verified against the current code, fixed minimally, and locked in with a regression test where applicable:

| # | Issue | Fix |
|---|---|---|
| 1 | The query parser's size regex (`agent.py`) used `[A-Za-z0-9/]`, which stops at `.` and `-` — so `"size 8.5"` parsed as `"8"` and `"size W30-L30"` as `"W30"`, silently dropping valid sizes and mis-routing real searches (the dataset has `US 8.5` and `W30 L30` items) to no-results | Added `.` and `-` to the character class (`[A-Za-z0-9/.-]`); the trailing `\b` still prevents capturing a trailing period. New test: `test_parse_query_keeps_decimal_and_hyphen_in_size` |
| 2 | `test_run_agent_no_results_returns_error_without_llm` was defined twice in `test_tools.py` (the second silently shadowed the first) | Removed the duplicate definition |
| 3 | `compare_price` did arithmetic and `$`-formatting on `item.get("price")` with no guard, so a missing/non-numeric price would raise — breaking its documented "never raises" contract | Added an early `isinstance` guard returning a `"unknown"` verdict. New test: `test_compare_price_unknown_when_price_invalid` |
| 4 | `load_trends` caught only `FileNotFoundError`/`JSONDecodeError`, so a permission error or a non-UTF-8 file would crash instead of degrading | Broadened to `except (OSError, ValueError)` (a clean superset covering permission/IO and decode/parse errors). New test: `test_load_trends_returns_empty_on_unreadable_feed` |
| 5 | `load_profile` did a blanket `preferences.update(prefs)` with no type checks, so a hand-edited `max_budget` of `"40"` (string) would crash `app.py`'s `f"${max_budget:g}"` formatting | Overlay only known preference fields, each gated on its expected type. New test: `test_profile_rejects_malformed_preference_types` |

All **42 tests pass** at the end of Round 3 (`tests/test_tools.py` 23 + `tests/test_stretch.py` 19).

---

## Stretch Features

Four optional features were built on top of the required three-tool agent. Each was specced in `planning.md` *before* implementation, and each new **data** tool is deterministic (no LLM call) so it's fully unit-tested offline in `tests/test_stretch.py`.

### 1. Price comparison tool (`compare_price`)

A fourth tool that judges whether a listing's price is fair against comparable items in the dataset (same category + shared style tags, median-based verdict). Wired into the loop right after item selection (`session["price_assessment"]`) and shown in a 💰 panel. Full signature in the tool inventory above.

### 2. Retry logic with fallback

When `search_listings` returns nothing, `_search_with_retry` (in `agent.py`) automatically retries with progressively looser constraints — drop size → drop price → drop both — and reports exactly what it relaxed via `session["notice"]` (e.g. *"…so I broadened the search: ignored the size filter (was XXL)."*). This is the clearest example of the loop's behavior changing based on a tool's output; only a genuinely unmatchable query falls through to the error message.

### 3. Trend awareness (`get_trends`)

A tool that surfaces currently-popular styles in the user's size. **Design decision:** there's no real public-platform API wired into this offline project, so live scraping would be fragile and untestable. Instead a curated feed (`data/trends.json`) simulates recently-popular tags, which the tool cross-references against live inventory to show only trends you can actually shop in your size. Runs *before* the search branch so trends appear even on the no-results path. Shown in a 🔥 panel.

### 4. Style profile memory

`utils/profile_store.py` persists a user's wardrobe + style preferences to `data/style_profile.json` (a single local profile — the app is a single-user local demo, so no per-user auth; the file is git-ignored as user data). The Gradio UI gains a **"My saved profile"** wardrobe option and a **"💾 Save as my profile"** button; saved size/budget preferences then seed future queries so a returning user doesn't have to restate them. Corrupt or missing files fall back to a default profile rather than crashing.

All **42 tests pass** (`pytest tests/`) — 23 in `tests/test_tools.py` + 19 in `tests/test_stretch.py`, all runnable offline (no API key needed).

---

## AI Usage

1. **`search_listings` implementation** — I gave Claude the Tool 1 spec block from `planning.md` (exact input params, return value shape, and the "score by keyword overlap, drop zero scores" failure behavior) along with the existing docstring/TODOs in `tools.py`. Claude generated the filter-then-score-then-sort implementation. I reviewed it to confirm it filtered by `max_price` and `size` *before* scoring (so scores aren't wasted on excluded items) and that it returned `[]` rather than raising when nothing scores above 0 — both matched the spec, so I kept it as-is.

2. **`run_agent` planning loop** — I gave Claude the full Architecture diagram and the Planning Loop / State Management sections of `planning.md`. The generated code initially called `suggest_outfit`/`create_fit_card` unconditionally and only set `session["error"]` as an extra field without returning early. I revised it to `return session` immediately inside the `if not results:` branch, matching the spec's requirement that the agent "must not call `suggest_outfit` with empty input."

3. **`create_fit_card` variation/fallback** — I gave Claude the Tool 3 spec, including the requirement that outputs vary across calls and that API failures fall back to a templated string. The first draft used `temperature=0.7`, which produced very similar captions across repeated calls; I bumped it to `0.9` after testing and confirming two calls with identical inputs produced noticeably different captions.

---

## Project Structure

```
ai201-project2-fitfindr-starter/
├── agent.py             # Planning loop (run_agent) + _search_with_retry
├── app.py               # Gradio interface (5 panels + save-profile UI)
├── tools.py             # search_listings, suggest_outfit, create_fit_card,
│                        #   compare_price, get_trends
├── tests/
│   ├── test_tools.py    # tests for the 3 core tools + loop + failure modes (23)
│   └── test_stretch.py  # tests for compare_price, retry, get_trends, profiles (19)
├── data/
│   ├── listings.json
│   ├── wardrobe_schema.json
│   ├── trends.json          # curated "currently trending" feed (stretch)
│   └── style_profile.json   # saved user profile (git-ignored, created at runtime)
├── utils/
│   ├── data_loader.py   # @lru_cache'd load_listings(), load_trends()
│   └── profile_store.py # load/save/clear the persisted style profile (stretch)
├── planning.md          # Spec written before implementation
└── pytest.ini           # pythonpath = . (so tests/ can import the project root)
```
