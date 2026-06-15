"""
tools.py

The FitFindr tools. Each tool is a standalone function that can be called and
tested independently of the agent loop.

Tools:
    search_listings(description, size, max_price)  → list[dict]
    suggest_outfit(new_item, wardrobe)              → str
    create_fit_card(outfit, new_item)               → str
    compare_price(item, listings)                   → dict
    get_trends(size, listings, trends_data)         → dict
"""

import logging
import os
import re
import statistics

from dotenv import load_dotenv
from groq import APIConnectionError, APIError, Groq, GroqError

from utils.data_loader import load_listings, load_trends

logger = logging.getLogger(__name__)

# Exceptions that represent a "the LLM couldn't give us a usable answer" failure
# and should trigger the tools' templated fallbacks. Programmer errors (KeyError,
# AttributeError, TypeError) are intentionally NOT caught — we want those to
# surface during development rather than be silently turned into a generic
# fallback string.
_LLM_FAILURE = (ValueError, GroqError, APIError, APIConnectionError)

load_dotenv()


# ── Groq client ───────────────────────────────────────────────────────────────

def _get_groq_client():
    """Initialize and return a Groq client using GROQ_API_KEY from .env."""
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise ValueError(
            "GROQ_API_KEY not set. Add it to a .env file in the project root."
        )
    return Groq(api_key=api_key)


def _complete(prompt: str, temperature: float) -> str:
    """
    Send a single-message chat prompt to the model and return its stripped text.

    Raises if the model returns an empty/whitespace-only completion, so callers
    can let it fall through to their templated fallback instead of surfacing a
    blank string to the user. A successful API call that happens to return no
    text does NOT raise on its own, which is why this guard is needed.
    """
    client = _get_groq_client()
    response = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
    )
    text = (response.choices[0].message.content or "").strip()
    if not text:
        raise ValueError("LLM returned an empty completion")
    return text


# ── Tool 1: search_listings ───────────────────────────────────────────────────

def _size_tokens(size_str: str) -> set[str]:
    """
    Break a size string into normalized, comparable tokens.

    e.g. "S/M" -> {"s", "m"}, "XL (oversized)" -> {"xl", "oversized"},
    "US 8.5" -> {"us", "8.5"}, "W30 L30" -> {"w30", "l30"}.

    Matching on tokens instead of raw substrings prevents a query for "S" from
    matching "One Size", "XL (oversized)", or "US 8" just because those strings
    contain the letter "s", and stops "L" from matching the "L30" pant length.
    """
    return set(re.findall(r"[a-z0-9.]+", size_str.lower()))


def _word_tokens(text: str) -> set[str]:
    """
    Extract unique lowercase word tokens from arbitrary text.

    Used to score keyword matches against listing text without inflating the
    score via substring containment (e.g. a search for "tee" matching the
    substring "tee" inside "committee") or via long descriptions simply having
    more chances to contain a keyword by accident.
    """
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def search_listings(
    description: str,
    size: str | None = None,
    max_price: float | None = None,
) -> list[dict]:
    """
    Search the mock listings dataset for items matching the description,
    optional size, and optional price ceiling.

    Args:
        description: Keywords describing what the user is looking for
                     (e.g., "vintage graphic tee").
        size:        Size string to filter by, or None to skip size filtering.
                     Matching is case-insensitive (e.g., "M" matches "S/M").
        max_price:   Maximum price (inclusive), or None to skip price filtering.

    Returns:
        A list of matching listing dicts, sorted by relevance (best match first).
        Returns an empty list if nothing matches — does NOT raise an exception.

    Each listing dict has the following fields:
        id, title, description, category, style_tags (list), size,
        condition, price (float), colors (list), brand, platform
    """
    # `load_listings()` is cached, so wrap the working list in a fresh list() to
    # make sure we never accidentally mutate the cached object via filter/sort.
    listings = list(load_listings())

    if max_price is not None:
        listings = [item for item in listings if item["price"] <= max_price]

    if size is not None:
        wanted = _size_tokens(size)
        listings = [
            item for item in listings
            if wanted <= _size_tokens(item["size"])
        ]

    keywords = _word_tokens(description)

    scored = []
    for item in listings:
        haystack = " ".join(
            [item["title"], item["description"], *item["style_tags"]]
        )
        haystack_words = _word_tokens(haystack)
        matches = len(keywords & haystack_words)
        if matches > 0:
            # Normalize by sqrt(word_count) so longer descriptions don't win
            # purely by having more text. A 50-word listing with 3 matches
            # scores ~0.67, a 10-word listing with 3 matches scores ~0.95 —
            # density matters more than raw count, but a long detailed
            # listing is still slightly preferred over a terse one.
            score = matches / (len(haystack_words) ** 0.5)
            scored.append((score, item))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored]


# ── Tool 2: suggest_outfit ────────────────────────────────────────────────────

def suggest_outfit(new_item: dict, wardrobe: dict) -> str:
    """
    Given a thrifted item and the user's wardrobe, suggest 1–2 complete outfits.

    Args:
        new_item: A listing dict (the item the user is considering buying).
        wardrobe: A wardrobe dict with an 'items' key containing a list of
                  wardrobe item dicts. May be empty — handle this gracefully.

    Returns:
        A non-empty string with outfit suggestions.
        If the wardrobe is empty, offer general styling advice for the item
        rather than raising an exception or returning an empty string.
    """
    items = wardrobe.get("items", [])

    item_desc = (
        f"{new_item.get('title')} — {new_item.get('category')}, "
        f"colors: {', '.join(new_item.get('colors', []))}, "
        f"style: {', '.join(new_item.get('style_tags', []))}, "
        f"${new_item.get('price')} on {new_item.get('platform')}"
    )

    if not items:
        prompt = (
            "A user just found this secondhand item they're considering buying:\n"
            f"{item_desc}\n\n"
            "They don't have any wardrobe items on file yet. Give them general "
            "styling advice for this piece in 2-3 sentences: what kinds of items "
            "pair well with it, and what vibe or occasion it suits."
        )
    else:
        wardrobe_lines = "\n".join(
            f"- {it['name']} ({it['category']}, colors: {', '.join(it.get('colors', []))}, "
            f"style: {', '.join(it.get('style_tags', []))}"
            + (f", notes: {it['notes']}" if it.get("notes") else "")
            + ")"
            for it in items
        )
        prompt = (
            "A user just found this secondhand item they're considering buying:\n"
            f"{item_desc}\n\n"
            "Here is their current wardrobe:\n"
            f"{wardrobe_lines}\n\n"
            "Suggest 1-2 complete outfits that pair the new item with specific "
            "pieces from their wardrobe (refer to wardrobe pieces by name). "
            "Keep it to 2-4 sentences, casual and practical."
        )

    try:
        return _complete(prompt, temperature=0.7)
    except _LLM_FAILURE as exc:
        logger.warning("suggest_outfit LLM call failed (%s); using fallback.", exc)
        category = new_item.get("category", "this piece")
        tags = ", ".join(new_item.get("style_tags", [])) or "versatile"
        return (
            "Personalized outfit suggestions are temporarily unavailable, but "
            f"here's some general advice: {category} with {tags} style tends to "
            "pair well with neutral basics and simple sneakers or boots for an "
            "easy, everyday look."
        )


# ── Tool 3: create_fit_card ───────────────────────────────────────────────────

def create_fit_card(outfit: str, new_item: dict) -> str:
    """
    Generate a short, shareable outfit caption for the thrifted find.

    Args:
        outfit:   The outfit suggestion string from suggest_outfit().
        new_item: The listing dict for the thrifted item.

    Returns:
        A 2–4 sentence string usable as an Instagram/TikTok caption.
        If outfit is empty or missing, return a descriptive error message
        string — do NOT raise an exception.

    The caption should:
    - Feel casual and authentic (like a real OOTD post, not a product description)
    - Mention the item name, price, and platform naturally (once each)
    - Capture the outfit vibe in specific terms
    - Sound different each time for different inputs (use higher LLM temperature)
    """
    if not outfit or not outfit.strip():
        return "Can't generate a fit card: no outfit suggestion was provided."

    title = new_item.get("title", "this piece")
    price = new_item.get("price", "?")
    platform = new_item.get("platform", "a thrift platform")

    prompt = (
        f"Write a short (2-4 sentence) casual Instagram/TikTok-style OOTD caption "
        f"for a thrifted outfit post. The thrifted item is '{title}', bought for "
        f"${price} on {platform}. The outfit styling is: {outfit}\n\n"
        "Mention the item name, price, and platform naturally (each once). "
        "Sound like a real person posting, not a product listing — casual, "
        "lowercase is fine, emoji ok but not required."
    )

    try:
        return _complete(prompt, temperature=0.9)
    except _LLM_FAILURE as exc:
        logger.warning("create_fit_card LLM call failed (%s); using fallback.", exc)
        return (
            f"thrifted this {title} for ${price} on {platform} and styled it like "
            f"this: {outfit}"
        )


# ── Tool 4: compare_price ─────────────────────────────────────────────────────

def compare_price(item: dict, listings: list[dict] | None = None) -> dict:
    """
    Estimate whether `item`'s price is fair relative to comparable listings.

    "Comparable" means the same `category` and at least one shared `style_tag`
    (excluding `item` itself by id). If fewer than 3 such listings exist, the
    pool widens to all same-category listings so the estimate still has data to
    stand on.

    No LLM call — this is a deterministic data lookup, safe to unit test offline.

    Args:
        item:     A listing dict (as returned by search_listings). Uses its
                  id, category, style_tags, and price.
        listings: Optional dataset to compare against. Defaults to the full
                  dataset via load_listings().

    Returns:
        A dict with keys:
          - verdict        "great_deal" | "fair" | "pricey" | "unknown"
          - message        one-line human summary
          - median         median comparable price (float) or None
          - n_comparables  number of comparable listings used (int)
          - item_price     the item's own price
        Never raises; returns verdict "unknown" when no comparables exist.
    """
    if listings is None:
        listings = load_listings()

    item_price = item.get("price")
    item_id = item.get("id")
    category = item.get("category")
    tags = set(item.get("style_tags", []))

    # The rest of this function does arithmetic and $-formatting on item_price,
    # so bail out cleanly (honoring the "never raises" contract) if it's missing
    # or non-numeric rather than blowing up on `item_price / median`.
    if not isinstance(item_price, (int, float)):
        return {
            "verdict": "unknown",
            "message": "This item has no valid price to compare.",
            "median": None,
            "n_comparables": 0,
            "item_price": item_price,
        }

    same_category = [
        other for other in listings
        if other.get("id") != item_id and other.get("category") == category
    ]
    # Prefer listings that also share a style tag; fall back to category-only if
    # that pool is too thin to give a meaningful median.
    comparables = [
        other for other in same_category
        if tags & set(other.get("style_tags", []))
    ]
    if len(comparables) < 3:
        comparables = same_category

    if not comparables:
        return {
            "verdict": "unknown",
            "message": "Not enough comparable listings to judge this price.",
            "median": None,
            "n_comparables": 0,
            "item_price": item_price,
        }

    median = statistics.median(other["price"] for other in comparables)
    n = len(comparables)
    cat_label = category or "similar items"
    ratio = item_price / median if median else 1.0

    if ratio <= 0.85:
        verdict = "great_deal"
        message = (
            f"${item_price:.2f} is a steal — comparable {cat_label} typically go "
            f"for ~${median:.2f} (based on {n} similar listings)."
        )
    elif ratio >= 1.15:
        verdict = "pricey"
        message = (
            f"${item_price:.2f} runs above the going rate — comparable {cat_label} "
            f"typically go for ~${median:.2f} (based on {n} similar listings)."
        )
    else:
        verdict = "fair"
        message = (
            f"${item_price:.2f} is right around the typical price — comparable "
            f"{cat_label} go for ~${median:.2f} (based on {n} similar listings)."
        )

    return {
        "verdict": verdict,
        "message": message,
        "median": median,
        "n_comparables": n,
        "item_price": item_price,
    }


# ── Tool 5: get_trends ────────────────────────────────────────────────────────

def get_trends(
    size: str | None = None,
    listings: list[dict] | None = None,
    trends_data: dict | None = None,
) -> dict:
    """
    Surface currently-trending styles, optionally narrowed to the user's size.

    "What's trending" comes from a curated feed (data/trends.json via
    load_trends) that simulates recently-popular tags from a fashion platform.
    Each trending tag is cross-referenced against the live listings so we only
    highlight trends the user can actually shop — and, if a size is given, only
    pieces available in that size (token-matched, same logic as search_listings).

    No LLM call — deterministic and testable offline.

    Args:
        size:        Size to filter available examples by, or None for all sizes.
        listings:    Optional dataset override. Defaults to load_listings().
        trends_data: Optional trends-feed override. Defaults to load_trends().

    Returns:
        A dict with keys:
          - size     the size that was requested (echoed back)
          - trends   list (≤5) of {tag, rank, available_examples: [titles]}
          - message  one-line human summary
        Never raises; returns an empty trends list with an "unavailable" message
        if the feed is missing/empty.
    """
    if listings is None:
        listings = load_listings()
    if trends_data is None:
        trends_data = load_trends()

    trending_tags = (trends_data or {}).get("trending_tags", [])
    if not trending_tags:
        return {
            "size": size,
            "trends": [],
            "message": "Trend data is unavailable right now.",
        }

    wanted = _size_tokens(size) if size else None

    def in_size(item: dict) -> bool:
        return wanted is None or wanted <= _size_tokens(item["size"])

    trends = []
    matched_ids = set()
    for entry in sorted(trending_tags, key=lambda e: e.get("rank", 999))[:5]:
        tag = entry.get("tag")
        examples = []
        for item in listings:
            if tag in item.get("style_tags", []) and in_size(item):
                examples.append(item["title"])
                matched_ids.add(item["id"])
        trends.append({
            "tag": tag,
            "rank": entry.get("rank"),
            "available_examples": examples[:3],
        })

    tag_names = ", ".join(t["tag"] for t in trends)
    size_label = f" in size {size}" if size else ""
    n = len(matched_ids)
    if n == 0 and size:
        message = (
            f"Trending right now: {tag_names} — but nothing's in stock{size_label} "
            "at the moment."
        )
    else:
        message = (
            f"Trending right now: {tag_names} — {n} matching "
            f"piece{'s' if n != 1 else ''}{size_label}."
        )

    return {"size": size, "trends": trends, "message": message}
