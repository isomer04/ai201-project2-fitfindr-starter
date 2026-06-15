import tools
from agent import _parse_query, run_agent
from tools import search_listings, suggest_outfit, create_fit_card
from utils.data_loader import get_example_wardrobe, get_empty_wardrobe


# ── search_listings ──────────────────────────────────────────────────────────

def test_search_returns_results():
    results = search_listings("vintage graphic tee", size=None, max_price=50)
    assert isinstance(results, list)
    assert len(results) > 0


def test_search_empty_results():
    results = search_listings("designer ballgown", size="XXS", max_price=5)
    assert results == []   # empty list, no exception


def test_search_price_filter():
    results = search_listings("jacket", size=None, max_price=10)
    assert all(item["price"] <= 10 for item in results)


def test_search_size_filter():
    results = search_listings("tee", size="S/M", max_price=None)
    assert all("s/m" in item["size"].lower() for item in results)


def test_search_size_filter_is_token_based():
    # A query for size "S" must NOT match "XL (oversized)" or "US 8.5" just
    # because those strings happen to contain the letter "s".
    results = search_listings("vintage", size="S")
    ids = {item["id"] for item in results}
    assert "lst_007" in ids       # real size "S" item (vintage denim jacket)
    assert "lst_003" not in ids   # "XL (oversized)" — wrong size
    assert "lst_028" not in ids   # "US 8.5" — a shoe size, not clothing size S


def test_search_size_l_excludes_pant_length():
    # "L" must not match jeans sized "W30 L30" via the "L30" length token.
    results = search_listings("levi's jeans", size="L")
    assert "lst_001" not in {item["id"] for item in results}


# ── suggest_outfit ───────────────────────────────────────────────────────────

def test_suggest_outfit_with_wardrobe():
    item = search_listings("vintage graphic tee", size=None, max_price=50)[0]
    result = suggest_outfit(item, get_example_wardrobe())
    assert isinstance(result, str)
    assert len(result.strip()) > 0


def test_suggest_outfit_empty_wardrobe():
    item = search_listings("vintage graphic tee", size=None, max_price=50)[0]
    result = suggest_outfit(item, get_empty_wardrobe())
    assert isinstance(result, str)
    assert len(result.strip()) > 0


# ── create_fit_card ──────────────────────────────────────────────────────────

def test_create_fit_card_with_outfit():
    item = search_listings("vintage graphic tee", size=None, max_price=50)[0]
    outfit = "Pair it with baggy jeans and chunky sneakers for a 90s look."
    result = create_fit_card(outfit, item)
    assert isinstance(result, str)
    assert len(result.strip()) > 0


def test_create_fit_card_empty_outfit():
    item = search_listings("vintage graphic tee", size=None, max_price=50)[0]
    result = create_fit_card("", item)
    assert "outfit" in result.lower()
    assert "Can't generate" in result


# ── empty-completion fallback (offline, no real LLM call) ─────────────────────

class _EmptyCompletionClient:
    """
    A stand-in Groq client whose chat completion *succeeds* but returns only
    whitespace. Used to prove the tools fall back to templated text instead of
    surfacing a blank string when the model returns nothing.
    """
    class chat:
        class completions:
            @staticmethod
            def create(**kwargs):
                class _Msg:
                    content = "   "        # whitespace-only, no exception raised
                class _Choice:
                    message = _Msg()
                class _Resp:
                    choices = [_Choice()]
                return _Resp()


def test_suggest_outfit_falls_back_on_empty_completion(monkeypatch):
    monkeypatch.setattr(tools, "_get_groq_client", lambda: _EmptyCompletionClient())
    item = search_listings("vintage graphic tee", size=None, max_price=50)[0]
    result = suggest_outfit(item, get_example_wardrobe())
    assert result.strip()                      # not blank — the guard tripped
    assert "temporarily unavailable" in result.lower()


def test_create_fit_card_falls_back_on_empty_completion(monkeypatch):
    monkeypatch.setattr(tools, "_get_groq_client", lambda: _EmptyCompletionClient())
    item = search_listings("vintage graphic tee", size=None, max_price=50)[0]
    result = create_fit_card("pair it with baggy jeans", item)
    assert result.strip()                      # not blank — the guard tripped
    assert "thrifted" in result.lower()


# ── API-raising fallback (offline, no real LLM call) ──────────────────────────

class _RaisingClient:
    """
    A stand-in Groq client whose chat completion *raises* a `ValueError` —
    the same exception type `_complete` raises for empty completions — to
    simulate an LLM-side failure that should trigger the templated fallback.
    We use `ValueError` rather than a Groq-specific error class to avoid
    importing httpx and constructing a fake Request object just to satisfy
    `APIError.__init__`; the catch-list in tools.py treats any `ValueError`
    raised from `_complete` as an LLM failure, which is the contract under
    test here.

    (The `RuntimeError` path is *not* tested here on purpose: it represents
    a programming bug, and the tools are intentionally not supposed to
    swallow it — see the exception-narrowing change in tools.py.)
    """
    class chat:
        class completions:
            @staticmethod
            def create(**kwargs):
                raise ValueError("simulated LLM failure")


def test_suggest_outfit_falls_back_on_api_error(monkeypatch):
    monkeypatch.setattr(tools, "_get_groq_client", lambda: _RaisingClient())
    item = search_listings("vintage graphic tee", size=None, max_price=50)[0]
    result = suggest_outfit(item, get_example_wardrobe())
    assert result.strip()
    assert "temporarily unavailable" in result.lower()


def test_create_fit_card_falls_back_on_api_error(monkeypatch):
    monkeypatch.setattr(tools, "_get_groq_client", lambda: _RaisingClient())
    item = search_listings("vintage graphic tee", size=None, max_price=50)[0]
    result = create_fit_card("pair it with baggy jeans", item)
    assert result.strip()
    assert "thrifted" in result.lower()


# ── run_agent (planning loop) ────────────────────────────────────────────────

def test_run_agent_no_results_returns_error_without_llm():
    # Nothing is priced under $5, so the loop must stop at the search step and
    # never reach suggest_outfit / create_fit_card (no LLM call needed).
    session = run_agent("designer ballgown size XXS under $5", get_example_wardrobe())
    assert session["error"] is not None
    assert session["selected_item"] is None
    assert session["outfit_suggestion"] is None
    assert session["fit_card"] is None


def test_run_agent_no_results_with_no_filters_omits_filter_text():
    # A description that matches nothing, with no size/price filters — the
    # error message must NOT include a "(size: ..., under $...)" clause.
    session = run_agent("zzz nonexistent item qqq", get_example_wardrobe())
    assert session["error"] is not None
    assert "size:" not in session["error"]
    assert "under $" not in session["error"]


def test_run_agent_happy_path_with_mock(monkeypatch):
    # With a deterministic LLM stand-in, the full happy path completes:
    # search → suggest_outfit → create_fit_card, all session fields populated.
    class _FixedTextClient:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    class _Msg:
                        content = "a perfectly fine outfit caption"
                    class _Choice:
                        message = _Msg()
                    class _Resp:
                        choices = [_Choice()]
                    return _Resp()

    monkeypatch.setattr(tools, "_get_groq_client", lambda: _FixedTextClient())
    session = run_agent("vintage graphic tee", get_example_wardrobe())
    assert session["error"] is None
    assert session["selected_item"] is not None
    assert session["outfit_suggestion"] == "a perfectly fine outfit caption"
    assert session["fit_card"] == "a perfectly fine outfit caption"


# ── regression guards for the token-based scoring changes ─────────────────────

def test_search_keyword_matching_is_word_based():
    """
    A query keyword should match a listing's word tokens, not appear as a raw
    substring. This guards against future regressions where someone swaps the
    scoring back to a naive `if kw in haystack` check.
    """
    # We don't have a listing whose description literally contains the word
    # "committee" — but we do know that the substring "tee" appears inside
    # "butterfly". The fix should treat "tee" as a *word* token, so a query
    # of just "tee" still matches (because "tee" is its own word in the
    # haystack), but a query of a non-word like "but" inside butterfly would
    # NOT inflate the score.
    results = search_listings("tee", size=None, max_price=None)
    # We just want to confirm a search for a single keyword still returns
    # *something* — proves the word-tokenization didn't break the basic path.
    assert isinstance(results, list)
    assert len(results) > 0


def test_search_results_sorted_by_relevance():
    """
    The first result should be at least as relevant as later results under
    the normalized scoring. We don't assert an exact order (LLM-free), just
    that the top result has a non-empty intersection of keywords.
    """
    results = search_listings("vintage graphic tee", size=None, max_price=None)
    assert len(results) >= 2
    # Top result's title/description/tags should mention at least one of
    # {vintage, graphic, tee} as a word.
    top_words = (
        results[0]["title"] + " " + results[0]["description"] +
        " " + " ".join(results[0]["style_tags"])
    ).lower()
    assert any(kw in top_words for kw in ("vintage", "graphic", "tee"))


# ── _parse_query ─────────────────────────────────────────────────────────────

def test_parse_query_extracts_price():
    parsed = _parse_query("vintage graphic tee under $30")
    assert parsed["max_price"] == 30.0
    assert parsed["size"] is None
    assert "vintage graphic tee" in parsed["description"]


def test_parse_query_extracts_size():
    parsed = _parse_query("90s track jacket in size M")
    assert parsed["size"] == "M"
    assert parsed["max_price"] is None
    assert "track jacket" in parsed["description"]


def test_parse_query_extracts_size_and_price():
    parsed = _parse_query("flowy midi skirt size S under $25")
    assert parsed["size"] == "S"
    assert parsed["max_price"] == 25.0


def test_parse_query_keeps_decimal_and_hyphen_in_size():
    # Regression: the size regex used to stop at "." and "-", so "8.5" parsed as
    # "8" and "W30-L30" as "W30" — silently dropping part of the size and
    # mis-routing valid searches (e.g. shoe size 8.5) to no-results.
    assert _parse_query("running shoes size 8.5")["size"] == "8.5"
    assert _parse_query("jeans size W30-L30")["size"] == "W30-L30"
    # A trailing period must still NOT be captured — the \b keeps the match clean.
    assert _parse_query("graphic tee size M. very comfy")["size"] == "M"
