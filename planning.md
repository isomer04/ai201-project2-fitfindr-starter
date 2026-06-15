# FitFindr — planning.md

> Complete this document before writing any implementation code.
> Your spec and agent diagram are what you'll use to direct AI tools (Claude, Copilot, etc.) to generate your implementation — the more specific they are, the more useful the generated code will be.
> Your planning.md will be reviewed as part of your submission.
> Update it before starting any stretch features.

---

## Tools

List every tool your agent will use. For each tool, fill in all four fields.
You must have at least 3 tools. The three required tools are listed — add any additional tools below them.

### Tool 1: search_listings

**What it does:**
Searches the mock listings dataset (`data/listings.json`) for items that match a free-text description, optional size, and optional max price, and returns the best matches sorted by relevance.

**Input parameters:**
- `description` (str): Free-text keywords describing what the user wants (e.g. "vintage graphic tee"). Tokenized into lowercase word tokens (e.g. `"vintage graphic tee"` → `{"vintage", "graphic", "tee"}`) and matched against word tokens extracted from the listing's `title` + `description` + `style_tags`. Word-token matching (not raw substring) prevents accidental matches like `"tee"` inside `"committee"`.
- `size` (str or None): Size string to filter by (e.g. `"M"`). Token-based match: the query size is split into normalized tokens (e.g. `"S/M"` → `{"s", "m"}`) and a listing matches only if **all** of the query's tokens appear in the listing's size tokens. This avoids substring false positives (a query for `"S"` won't match `"One Size"` or `"XL (oversized)"`, and `"L"` won't match `"L30"` in a pant-length size). `None` skips size filtering.
- `max_price` (float or None): Maximum price, inclusive. If None, no price filtering is applied.

**What it returns:**
A list of listing dicts (each with `id`, `title`, `description`, `category`, `style_tags`, `size`, `condition`, `price`, `colors`, `brand`, `platform`), filtered by `max_price` and `size`, scored by `matches / sqrt(word_count)` where `matches` is the number of query keywords that appear as word tokens in the listing's title/description/tags. The square-root normalization penalizes listings whose keywords are diluted across a long description, so a 3-word listing with all 3 keywords ranks above a 15-word listing with the same 3 keywords buried in unrelated text. Sorted highest score first. Listings with a score of 0 (no word-token overlap) are excluded. Returns an empty list `[]` if nothing matches — never raises.

**What happens if it fails or returns nothing:**
The agent sets `session["error"]` to a message telling the user no listings matched, states which filters were applied (size/price), suggests they try loosening those filters or rewording the description, and returns the session immediately. `suggest_outfit` and `create_fit_card` are NOT called.

---

### Tool 2: suggest_outfit

**What it does:**
Given a specific thrifted item and the user's current wardrobe, asks the LLM (Groq `llama-3.3-70b-versatile`) to suggest one or two complete outfit combinations that pair the new item with pieces the user already owns.

**Input parameters:**
- `new_item` (dict): A listing dict (as returned by `search_listings`) — the item the user is considering buying.
- `wardrobe` (dict): A wardrobe dict with an `items` key containing a list of wardrobe item dicts (`id`, `name`, `category`, `colors`, `style_tags`, `notes`). May have an empty `items` list.

**What it returns:**
A non-empty string containing 1-2 outfit suggestions. If `wardrobe["items"]` is non-empty, the suggestion names specific wardrobe pieces by name and explains how to combine/style them with the new item. If `wardrobe["items"]` is empty, the LLM instead returns general styling advice for the new item (what kinds of pieces pair well with it, what vibe/occasion it suits) — never an empty string.

**What happens if it fails or returns nothing:**
If the Groq API call raises an exception (e.g. missing API key, network error), the function catches it and returns a fallback string with generic styling advice based on the item's `category` and `style_tags` (no LLM needed), prefixed with a note that personalized suggestions are temporarily unavailable. The agent still proceeds to `create_fit_card` using this fallback text, since it is a valid non-empty outfit string.

---

### Tool 3: create_fit_card

**What it does:**
Generates a short, casual, Instagram/TikTok-style caption ("fit card") for the thrifted item + outfit, mentioning the item, price, and platform naturally.

**Input parameters:**
- `outfit` (str): The outfit suggestion string returned by `suggest_outfit`.
- `new_item` (dict): The listing dict for the thrifted item (used for title, price, platform, condition).

**What it returns:**
A 2-4 sentence string written like a real OOTD caption (casual tone, may include an emoji), mentioning the item name, price, and platform once each, and capturing the outfit vibe described in `outfit`. Uses a higher LLM temperature (~0.9) so repeated calls with the same input produce varied wording.

**What happens if it fails or returns nothing:**
If `outfit` is empty/whitespace-only or `new_item` is missing required fields, the function returns a descriptive error string (e.g. `"Can't generate a fit card: no outfit suggestion was provided."`) without raising. If the Groq API call itself raises an exception, the function catches it and returns a simple templated caption built from `new_item`'s fields (title, price, platform) plus a generic line referencing the outfit text, so the agent still has something to show the user.

---

### Additional Tools (stretch)

### Tool 4: compare_price

**What it does:**
Given a thrifted listing, estimates whether its price is fair by comparing it to
comparable listings already in the dataset (`data/listings.json`). Pure data — no
LLM call — so it is deterministic and testable in isolation.

**Input parameters:**
- `item` (dict): A listing dict (as returned by `search_listings`) — the item whose price we want to judge. Uses its `id`, `category`, `style_tags`, and `price`.
- `listings` (list[dict] or None): Optional dataset override for testing. If None, loads the full dataset with `load_listings()`.

**What it returns:**
A dict `{"verdict", "message", "median", "n_comparables", "item_price"}`.
Comparables are listings in the **same `category`** that share **at least one
`style_tag`** with `item` (excluding `item` itself by `id`); if fewer than 3 such
matches exist, it widens to same-category-only. `median` is the median comparable
price; `verdict` is `"great_deal"` (price ≤ 0.85× median), `"fair"` (within ±15%),
or `"pricey"` (≥ 1.15× median). `message` is a one-line human summary
(e.g. *"$18.00 is a steal — comparable tops typically go for ~$24.00 (based on 6 similar listings)."*).

**What happens if it fails or returns nothing:**
If no comparable listings exist at all, returns
`{"verdict": "unknown", "message": "Not enough comparable listings to judge this price.", "median": None, "n_comparables": 0, "item_price": item["price"]}`.
Never raises. The agent stores the result in `session["price_assessment"]` and the
UI shows `message` in a "💰 Price check" panel; the loop continues regardless of verdict.

---

### Tool 5: get_trends

**What it does:**
Surfaces what styles are currently popular, optionally narrowed to the user's
size. Because there's no live fashion-platform API wired into this offline
project, "what's trending" is read from a small curated feed
(`data/trends.json`) that simulates recently-popular tags scraped from a
platform; the tool then **cross-references that feed with the live listings** so
it only highlights trends the user can actually shop in their size. Swapping in a
real `WebFetch`/API call later is a one-function change. No LLM call.

**Input parameters:**
- `size` (str or None): Size to filter available examples by (token-matched via `_size_tokens`, same logic as `search_listings`). If None, examples are drawn from all listings.
- `listings` (list[dict] or None): Optional dataset override for testing. Defaults to `load_listings()`.
- `trends_data` (dict or None): Optional trends-feed override for testing. Defaults to `load_trends()`.

**What it returns:**
A dict `{"size", "trends", "message"}`. `trends` is a list (≤5) of
`{"tag", "rank", "available_examples": [titles]}` for the top-ranked trending tags,
where `available_examples` are titles of in-stock listings carrying that tag in the
requested size. `message` is a one-line human summary
(e.g. *"Trending right now: y2k, vintage, grunge — 7 matching pieces in size M."*).

**What happens if it fails or returns nothing:**
If the trends feed is missing/empty, returns
`{"size": size, "trends": [], "message": "Trend data is unavailable right now."}`.
If a size is given but no inventory matches, it still lists the trending tags and
notes nothing's in stock in that size. Never raises. Stored in `session["trends"]`
and shown in a "🔥 Trending in your size" panel; runs **before** the search branch
so trends appear even when the search itself returns nothing.

---

## Planning Loop

**How does your agent decide which tool to call next?**

The planning loop in `run_agent(query, wardrobe)` follows this conditional logic:

1. **Parse the query.** Extract `description`, `size`, and `max_price` from the natural-language `query` using simple regex/keyword parsing (for size, look for the word `size` followed by whitespace and a size token — e.g. `"size M"`, `"size 8"`, `"size S/M"`; for max price, look for `"under $X"`, `"below $X"`, or `"less than $X"`, falling back to a bare `"$X"`; whatever text remains after stripping those tokens becomes `description`). Store in `session["parsed"]`.

2. **Call `search_listings(description, size, max_price)`.** Store the returned list in `session["search_results"]`.
   - **Branch A (empty results):** If `search_results == []`, set `session["error"]` to a message naming the filters that were applied and suggesting the user loosen size/price or reword the description. Return the session immediately. `suggest_outfit` and `create_fit_card` are never called.
   - **Branch B (results found):** Take the first (highest-scoring) result, store it in `session["selected_item"]`. Then call `compare_price(selected_item)` (stretch Tool 4) and store the verdict dict in `session["price_assessment"]` before continuing — this runs on every successful search and never blocks the loop.

3. **Call `suggest_outfit(selected_item, wardrobe)`.** Store the result string in `session["outfit_suggestion"]`. This always runs in Branch B because `suggest_outfit` itself handles the empty-wardrobe case and always returns a non-empty string — there is no branch here, but the *content* of the suggestion differs based on whether `wardrobe["items"]` is empty (that logic lives inside the tool, not the loop).

4. **Call `create_fit_card(outfit_suggestion, selected_item)`.** Store the result string in `session["fit_card"]`.

5. **Return the session.** `session["error"]` is `None` on the happy path; `session["selected_item"]`, `session["outfit_suggestion"]`, and `session["fit_card"]` are all populated.

The loop "knows it's done" once `fit_card` is set (Branch B) or once `error` is set (Branch A) — both are terminal states with no further tool calls.

### Stretch: Retry logic with fallback

Branch A no longer dead-ends on the first empty result. Step 2 routes through a
helper `_search_with_retry(description, size, max_price)` that retries with
progressively looser filters, stopping at the first non-empty result:

1. exact `(description, size, max_price)` — no adjustment
2. drop the **size** filter
3. drop the **max_price** filter
4. drop **both**

(only steps whose filter is actually set are attempted). It returns
`(results, adjustments)`, where `adjustments` is a human-readable list of what was
relaxed. If `results` is non-empty after loosening, the loop sets
`session["notice"]` (e.g. *"No exact matches for 'flowy midi skirt' (size: M,
under $20), so I broadened the search: ignored the size filter (was M). Here's the
closest find:"*) and proceeds through Branch B normally. Only if even the
fully-loosened search is empty does it fall back to the Branch A
`session["error"]` early return. This is the clearest example of the loop's
behavior changing based on what a tool returned.

---

## State Management

**How does information from one tool get passed to the next?**

A single `session` dict is created at the start of `run_agent()` and threaded through every step (no global state, no re-prompting the user mid-flow):

- `session["query"]` / `session["parsed"]`: the original and parsed user request.
- `session["search_results"]`: full list returned by `search_listings`.
- `session["selected_item"]`: `search_results[0]`, a listing dict — passed directly as the `new_item` argument to both `suggest_outfit` and `create_fit_card`.
- `session["wardrobe"]`: passed in by the caller (Gradio chooses example vs. empty), passed directly as the `wardrobe` argument to `suggest_outfit`.
- `session["outfit_suggestion"]`: the string returned by `suggest_outfit`, passed directly as the `outfit` argument to `create_fit_card`.
- `session["fit_card"]`: the final string returned by `create_fit_card`.
- `session["price_assessment"]`: dict from `compare_price` (Tool 4) for the selected item.
- `session["trends"]`: dict from `get_trends` (Tool 5); set right after parsing, before the search branch, so it's available on every path.
- `session["adjustments"]` / `session["notice"]`: filters the retry fallback relaxed, and the user-facing message describing them (both empty/None when the exact search matched).
- `session["error"]`: `None` unless the loop terminated early at Branch A.

Because each tool's output is written into `session` immediately after the call and the next tool reads its inputs from `session`, no data is re-entered by the user and every value can be inspected by printing `session` at the end.

### Stretch: Style profile memory

`session` lives for a single interaction, but a user's wardrobe + style
preferences now persist **across** sessions via a single on-disk profile at
`data/style_profile.json` (single-user local demo — no per-user auth). The
`utils/profile_store.py` module owns all disk access:

- `load_profile()` → `{"wardrobe": {"items": [...]}, "preferences": {...}}`, returning a safe default (empty wardrobe, empty prefs) if the file is missing/corrupt — never raises.
- `save_profile(profile)` → writes the profile as UTF-8 JSON.
- `has_profile()` / `clear_profile()` → existence check / reset.

`preferences` holds `{"default_size", "max_budget", "favorite_styles"}`. In the
Gradio UI the wardrobe selector gains a **"My saved profile"** option that loads
the saved wardrobe, plus a **"💾 Save as my profile"** button that persists the
currently selected wardrobe and the last query's parsed size/budget. When "My
saved profile" is active and a query omits size/budget, the saved preference
defaults seed the search (by augmenting the query before `run_agent`) so the user
doesn't restate them. The profile file is git-ignored — it's user data, not source.

---

## Error Handling

For each tool, describe the specific failure mode you're handling and what the agent does in response.

| Tool | Failure mode | Agent response |
|------|-------------|----------------|
| search_listings | No results match the query (after filtering by size/price and keyword scoring) | Returns `[]`. The loop first retries via `_search_with_retry`, progressively dropping the size then price filters; if a looser search succeeds it proceeds through Branch B and records what was relaxed in `session["notice"]`. Only if **every** loosened attempt is also empty does the agent set `session["error"]` (*"No listings matched 'description' (size: X, under $Y). Try removing the size filter, raising your budget, or using broader keywords."*) and stop — `suggest_outfit`/`create_fit_card` are not called. |
| suggest_outfit | Wardrobe is empty (`wardrobe["items"] == []`), or the Groq API call raises an LLM-class error or returns an empty/whitespace completion | If wardrobe is empty: the LLM prompt is changed to ask for general styling advice for the item alone (still returns a useful non-empty string). If the API call fails (network/5xx/empty completion — caught as `ValueError`, `GroqError`, `APIError`, or `APIConnectionError`): the function returns a templated fallback string using the item's `category`/`style_tags` (e.g. "This pairs well with neutral basics and clean sneakers for an easy streetwear look."), prefixed with a note that personalized suggestions are temporarily unavailable. The exception is logged via `logger.warning` for visibility. **Programmer errors (KeyError, TypeError, etc.) are intentionally NOT caught** — they surface to the developer so bugs aren't silently hidden behind the generic fallback. The agent proceeds to `create_fit_card` either way. |
| create_fit_card | Outfit input is missing/empty/whitespace, or the Groq API call raises an LLM-class error or returns an empty/whitespace completion | If `outfit` is empty/whitespace: returns the string `"Can't generate a fit card: no outfit suggestion was provided."` without calling the LLM. If the API call fails (same exception list as `suggest_outfit`): returns a templated caption built from `new_item`'s title/price/platform plus the outfit text verbatim, so the user still gets a usable caption. The exception is logged via `logger.warning`. Programmer errors propagate as above. |
| compare_price (Tool 4) | No comparable listings exist for the item (e.g. only item in its category) | Returns `{"verdict": "unknown", "message": "Not enough comparable listings to judge this price.", "median": None, ...}` instead of dividing by an empty set. Never raises; the loop continues and the UI shows the "unknown" message. |
| get_trends (Tool 5) | The trends feed (`data/trends.json`) is missing/empty, or no inventory matches the requested size | Missing/empty feed → `{"trends": [], "message": "Trend data is unavailable right now."}` (handled in `load_trends`, which returns `{}` rather than raising). Size with no inventory → still lists the trending tags with empty `available_examples` and a "nothing in stock in that size" note. Never raises. |
| profile_store | Profile file missing or corrupt JSON; save fails (disk/permissions) | `load_profile()` catches `FileNotFoundError`/`JSONDecodeError`/`OSError` and returns a shape-normalized default profile, overlaying only correctly-typed preference fields (a hand-edited `max_budget` of `"40"` is dropped rather than crashing `app.py`'s `f"${max_budget:g}"` formatting). A failed `save_profile` is caught in the Gradio save handler and reported as a non-fatal status message so the rest of the app keeps working. |

---

## Architecture

```
User query + wardrobe choice (Example / Empty / My saved profile)
        │
        ▼
┌──────────────────────────────────────────────────────────────────┐
│                          Planning Loop                             │
│                        (agent.run_agent)                           │
│                                                                    │
│  1. Parse query → session["parsed"] = {description, size,          │
│     max_price}                                                     │
│        │                                                           │
│        ▼                                                           │
│  1b. get_trends(size) → session["trends"]   (Tool 5; runs on       │
│        │                 every path, even no-results)              │
│        ▼                                                           │
│  2. _search_with_retry(description, size, max_price)               │
│        │   tries exact → drop size → drop price → drop both,        │
│        │   returns (results, adjustments)                          │
│        │                                                           │
│        ├── results = [] (even loosened) ──► [ERROR] session         │
│        │       ["error"] = "No listings matched ... loosen filters" │
│        │       ──► return session  ─────────────────────────────────┐
│        │                                                            │
│        │ results = [item, ...]                                     │
│        │   if adjustments: session["notice"] = "broadened search…"  │
│        ▼                                                            │
│  Session: search_results = results; selected_item = results[0]      │
│        │                                                            │
│        ▼                                                            │
│  3. compare_price(selected_item) → session["price_assessment"]      │
│        │   (Tool 4; pure data, never blocks)                       │
│        ▼                                                            │
│  4. suggest_outfit(selected_item, wardrobe) → outfit_suggestion     │
│        │   (handles empty wardrobe internally → general advice)    │
│        ▼                                                            │
│  5. create_fit_card(outfit_suggestion, selected_item) → fit_card    │
│        │   (handles empty outfit string internally → error string) │
│        │                                                            │
└────────┼───────────────────────────────────────────────────────────┘
         │                                                            │
         ▼                                                            │
   Return session  ◄────────────────────────────────────────────────┘
         │
         ▼
   app.py (Gradio): maps session → 5 output panels
   (🛍️ listing [+ retry notice], 👗 outfit, ✨ fit card,
    💰 price check, 🔥 trends) — or shows session["error"] in the
   listing panel if set (trends panel still populated).
   "💾 Save as my profile" persists the wardrobe + prefs via profile_store.
```

---

## AI Tool Plan

**Milestone 3 — Individual tool implementations:**

I'll use Claude (Claude Code). For `search_listings`, I'll give Claude the "Tool 1" block above (inputs, return value, failure mode) plus the existing docstring/TODOs in `tools.py`, and ask it to implement the function using `load_listings()`. I'll verify by running it with 3 manual queries: a normal query (e.g. "vintage graphic tee" → expect 1+ results), a query with size+price filters that exclude everything (expect `[]`), and a query with a price filter only (expect all returned items to satisfy `price <= max_price`).

For `suggest_outfit`, I'll give Claude the "Tool 2" block (inputs, return value, empty-wardrobe behavior, API-failure fallback) and ask it to implement it using the Groq client already scaffolded via `_get_groq_client()`. I'll verify by calling it once with the example wardrobe (expect specific wardrobe item names mentioned) and once with the empty wardrobe (expect general advice, non-empty string, no exception).

For `create_fit_card`, I'll give Claude the "Tool 3" block and ask it to implement it with a higher temperature and the empty-outfit guard. I'll verify by calling it twice with the same inputs and confirming the two outputs differ, and once with `outfit=""` to confirm it returns the descriptive error string instead of raising.

**Milestone 4 — Planning loop and state management:**

I'll give Claude the full Architecture diagram above plus the Planning Loop and State Management sections, and ask it to implement `run_agent()` in `agent.py` following the existing numbered TODO steps and `_new_session()` dict. Before running it, I'll check: does it return early (without calling `suggest_outfit`/`create_fit_card`) when `search_listings` returns `[]`? Does it store `selected_item`, `outfit_suggestion`, and `fit_card` into `session` rather than using local-only variables? I'll then run `python agent.py` and confirm both the happy-path and no-results CLI tests in the `__main__` block behave as described.

For `app.py`'s `handle_query()`, I'll give Claude the function's existing TODO list plus the `session` dict shape from `agent.py`, and verify by running `python app.py` and submitting both a normal query and the deliberate no-results example query from `EXAMPLE_QUERIES`.

---

## A Complete Interaction (Step by Step)

Write out what a full user interaction looks like from start to finish — tool call by tool call. Use a specific example query.

**Example user query:** "I'm looking for a vintage graphic tee under $30. I mostly wear baggy jeans and chunky sneakers. What's out there and how would I style it?"

**Step 1:**
The planning loop parses the query: `description = "vintage graphic tee"` (the "under $30" and styling-question text are stripped out), `size = None` (no size mentioned), `max_price = 30.0` (from "under $30"). It calls `search_listings("vintage graphic tee", size=None, max_price=30.0)`.

**Step 2:**
`search_listings` returns a list of matching listings sorted by relevance under the normalized `matches / sqrt(word_count)` score — e.g. the top hit is `{"id": "...", "title": "Graphic Tee — 2003 Tour Bootleg Style", "price": 24.0, "size": "L", "style_tags": ["graphic tee", "vintage", "grunge", "streetwear", "band tee"], ...}`. Since the list is non-empty, the loop stores the full list in `session["search_results"]` and the first item in `session["selected_item"]`. It then calls `suggest_outfit(selected_item=<Graphic Tee>, wardrobe=<example wardrobe>)`.

**Step 3:**
`suggest_outfit` sends the item details and the wardrobe's items (including "Baggy straight-leg jeans, dark wash", "Black combat boots", "Wide-leg khaki trousers", "Chunky white sneakers", and "Vintage black denim jacket") to the LLM, which returns something like: *"To style the Graphic Tee, pair it with the Baggy straight-leg jeans and Black combat boots for a grunge-inspired look. Alternatively, you can wear the Graphic Tee with the Wide-leg khaki trousers and Chunky white sneakers for a more laid-back, streetwear vibe. Both outfits can be topped off with the Vintage black denim jacket for a cool, layered look. This will help tie the Graphic Tee in with your existing wardrobe pieces."* This string is stored in `session["outfit_suggestion"]`. The loop then calls `create_fit_card(outfit=outfit_suggestion, new_item=selected_item)`.

**Step 4:**
`create_fit_card` sends the item (title "Graphic Tee — 2003 Tour Bootleg Style", price $24, platform "depop") and the outfit text to the LLM at temperature 0.9, which returns a short caption like: *"just scored this epic 'graphic tee - 2003 tour bootleg style' on depop for $24 and i'm obsessed 🤘. i've been styling it with my baggy straight-leg jeans and black combat boots for a grunge vibe, but it also looks sick with my wide-leg khaki trousers and chunky white sneakers for a more chill look. either way, throwing on my vintage black denim jacket takes the whole outfit to the next level. 💀"* This is stored in `session["fit_card"]`. The loop returns the completed session.

**Final output to user:**
The Gradio interface shows three panels, each populated directly from the session — all generated from the single original query with no re-entry of information by the user:

- **🛍️ Top listing found:**
  ```
  Graphic Tee — 2003 Tour Bootleg Style
  $24.00 — depop, good condition
  Size: L
  Tags: graphic tee, vintage, grunge, streetwear, band tee
  ```
- **👗 Outfit idea:** *"To style the Graphic Tee, pair it with the Baggy straight-leg jeans and Black combat boots for a grunge-inspired look. Alternatively, you can wear the Graphic Tee with the Wide-leg khaki trousers and Chunky white sneakers for a more laid-back, streetwear vibe. Both outfits can be topped off with the Vintage black denim jacket for a cool, layered look. This will help tie the Graphic Tee in with your existing wardrobe pieces."*

- **✨ Your fit card:** *"just scored this epic 'graphic tee - 2003 tour bootleg style' on depop for $24 and i'm obsessed 🤘. i've been styling it with my baggy straight-leg jeans and black combat boots for a grunge vibe, but it also looks sick with my wide-leg khaki trousers and chunky white sneakers for a more chill look. either way, throwing on my vintage black denim jacket takes the whole outfit to the next level. 💀"*

(LLM output varies between runs, so the exact wording will differ each time — the above is a representative captured run.)
