"""
agent.py

The FitFindr planning loop. Orchestrates the tools in response to a
natural language user query, passing state between them via a session dict.

Usage:
    from agent import run_agent
    from utils.data_loader import get_example_wardrobe

    result = run_agent(
        query="vintage graphic tee under $30, size M",
        wardrobe=get_example_wardrobe(),
    )
    print(result["fit_card"])
    print(result["error"])   # None on success
"""

import re

from tools import (
    search_listings,
    suggest_outfit,
    create_fit_card,
    compare_price,
    get_trends,
)


# ── session state ─────────────────────────────────────────────────────────────

def _new_session(query: str, wardrobe: dict) -> dict:
    """
    Initialize and return a fresh session dict for one user interaction.

    The session dict is the single source of truth for everything that happens
    during a run — it stores the original query, parsed parameters, tool results,
    and any error that caused early termination.

    You may add fields to this dict as needed for your implementation.
    """
    return {
        "query": query,              # original user query
        "parsed": {},                # extracted description / size / max_price
        "search_results": [],        # list of matching listing dicts
        "selected_item": None,       # top result, passed into suggest_outfit
        "wardrobe": wardrobe,        # user's wardrobe dict
        "outfit_suggestion": None,   # string returned by suggest_outfit
        "fit_card": None,            # string returned by create_fit_card
        "price_assessment": None,    # dict returned by compare_price
        "trends": None,              # dict returned by get_trends
        "adjustments": [],           # filters relaxed by the retry fallback
        "notice": None,              # message shown when the search was loosened
        "error": None,               # set if the interaction ended early
    }


# ── query parsing ────────────────────────────────────────────────────────────

def _parse_query(query: str) -> dict:
    """
    Extract a description, size, and max_price from a natural-language query
    using simple regex/keyword matching.
    """
    text = query

    size = None
    size_match = re.search(r"\bsize\s+([A-Za-z0-9/.-]+)\b", text, re.IGNORECASE)
    if size_match:
        size = size_match.group(1)
        text = text[: size_match.start()] + text[size_match.end():]

    max_price = None
    price_match = re.search(
        r"(?:under|below|less than)\s*\$?\s*(\d+(?:\.\d+)?)", text, re.IGNORECASE
    )
    if not price_match:
        price_match = re.search(r"\$\s*(\d+(?:\.\d+)?)", text)
    if price_match:
        max_price = float(price_match.group(1))
        text = text[: price_match.start()] + text[price_match.end():]

    # Strip filler phrases so what's left is mostly the item description.
    text = re.sub(
        r"\b(i'?m looking for|looking for|i want|i need|a|an|in|for|under|"
        r"what's out there|how would i style (it|this)|and|\?)\b",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    description = re.sub(r"\s+", " ", text).strip().strip(",.")

    return {"description": description, "size": size, "max_price": max_price}


# ── search with retry/fallback ────────────────────────────────────────────────

def _search_with_retry(
    description: str,
    size: str | None,
    max_price: float | None,
) -> tuple[list[dict], list[str]]:
    """
    Search for listings, progressively loosening constraints until something
    matches. Returns (results, adjustments).

    `adjustments` is a human-readable list of the filters that were relaxed to
    get the returned results — empty when the original, unmodified search already
    matched. If even the fully-loosened search finds nothing, returns ([], []).

    Attempts (stopping at the first non-empty result, skipping any step whose
    filter isn't set):
        1. exact: (description, size, max_price)
        2. drop size
        3. drop max_price
        4. drop both
    """
    # (size_to_use, price_to_use, adjustments-if-this-attempt-wins)
    attempts: list[tuple[str | None, float | None, list[str]]] = [(size, max_price, [])]

    drop_size_note = f"ignored the size filter (was {size})" if size else None
    drop_price_note = (
        f"removed the ${max_price:g} price cap" if max_price is not None else None
    )

    if size is not None:
        attempts.append((None, max_price, [drop_size_note]))
    if max_price is not None:
        attempts.append((size, None, [drop_price_note]))
    if size is not None and max_price is not None:
        attempts.append((None, None, [drop_size_note, drop_price_note]))

    for try_size, try_price, adjustments in attempts:
        results = search_listings(
            description=description, size=try_size, max_price=try_price
        )
        if results:
            return results, adjustments

    return [], []


# ── planning loop ─────────────────────────────────────────────────────────────

def run_agent(query: str, wardrobe: dict) -> dict:
    """
    Main agent entry point. Runs the FitFindr planning loop for a single
    user interaction and returns the completed session dict.

    Args:
        query:    Natural language user request
                  (e.g., "vintage graphic tee under $30, size M")
        wardrobe: User's wardrobe dict — use get_example_wardrobe() or
                  get_empty_wardrobe() from utils/data_loader.py

    Returns:
        The session dict after the interaction completes. Check session["error"]
        first — if it is not None, the interaction ended early and the other
        output fields (outfit_suggestion, fit_card) will be None.
    """
    session = _new_session(query, wardrobe)

    parsed = _parse_query(query)
    session["parsed"] = parsed

    # Computed before the search branch so trends still show even if the
    # search itself finds nothing.
    session["trends"] = get_trends(parsed["size"])

    results, adjustments = _search_with_retry(
        description=parsed["description"],
        size=parsed["size"],
        max_price=parsed["max_price"],
    )
    session["search_results"] = results
    session["adjustments"] = adjustments

    filters = []
    if parsed["size"]:
        filters.append(f"size: {parsed['size']}")
    if parsed["max_price"] is not None:
        filters.append(f"under ${parsed['max_price']:.2f}")
    filter_text = f" ({', '.join(filters)})" if filters else ""

    if not results:
        session["error"] = (
            f"No listings matched '{parsed['description']}'{filter_text}. "
            "Try removing the size filter, raising your budget, or using "
            "broader keywords."
        )
        return session

    # If we only found results by relaxing the original filters, tell the user
    # exactly what was adjusted so the loosened match isn't surprising.
    if adjustments:
        session["notice"] = (
            f"No exact matches for '{parsed['description']}'{filter_text}, so I "
            f"broadened the search: {'; '.join(adjustments)}. Here's the closest find:"
        )

    selected_item = results[0]
    session["selected_item"] = selected_item

    session["price_assessment"] = compare_price(selected_item)
    session["outfit_suggestion"] = suggest_outfit(selected_item, wardrobe)
    session["fit_card"] = create_fit_card(session["outfit_suggestion"], selected_item)

    return session


# ── CLI test ──────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    # Windows consoles default to cp1252, which can't print emoji the LLM may
    # include in a fit card. Force UTF-8 so the CLI test never crashes on output.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    from utils.data_loader import get_example_wardrobe, get_empty_wardrobe

    print("=== Happy path: graphic tee ===\n")
    session = run_agent(
        query="looking for a vintage graphic tee under $30",
        wardrobe=get_example_wardrobe(),
    )
    if session["error"]:
        print(f"Error: {session['error']}")
    else:
        print(f"Found: {session['selected_item']['title']}")
        print(f"Price check: {session['price_assessment']['message']}")
        print(f"Trends: {session['trends']['message']}")
        print(f"\nOutfit: {session['outfit_suggestion']}")
        print(f"\nFit card: {session['fit_card']}")

    print("\n\n=== Retry/fallback path: no exact match, loosened filter ===\n")
    session3 = run_agent(
        query="vintage graphic tee size XXL",
        wardrobe=get_example_wardrobe(),
    )
    print(f"Adjustments: {session3['adjustments']}")
    print(f"Notice: {session3['notice']}")
    if not session3["error"]:
        print(f"Found: {session3['selected_item']['title']}")

    print("\n\n=== No-results path (even after loosening) ===\n")
    session2 = run_agent(
        query="designer ballgown size XXS under $5",
        wardrobe=get_example_wardrobe(),
    )
    print(f"Error message: {session2['error']}")
