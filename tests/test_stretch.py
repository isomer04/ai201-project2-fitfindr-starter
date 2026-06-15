"""
Tests for the stretch features. All tests here are deterministic and run fully
offline — the new tools (compare_price, get_trends) and helpers (_search_with_retry,
profile_store) make no LLM calls, so no GROQ_API_KEY is required.
"""

import pytest

from agent import _search_with_retry
from tools import compare_price, get_trends, _size_tokens
from utils import data_loader, profile_store
from utils.data_loader import load_listings


# ── compare_price ────────────────────────────────────────────────────────────

def _listing(listing_id: str) -> dict:
    """Pull a known listing from the dataset by id."""
    return next(item for item in load_listings() if item["id"] == listing_id)


def test_compare_price_underpriced_item_is_a_good_deal():
    # lst_020 (Henley) is $16 — cheap for a top. Should read as great_deal/fair,
    # never "pricey", and must find real comparables.
    result = compare_price(_listing("lst_020"))
    assert result["verdict"] in {"great_deal", "fair"}
    assert result["n_comparables"] > 0
    assert isinstance(result["median"], float)
    assert isinstance(result["item_price"], (int, float))
    assert "$" in result["message"]


def test_compare_price_expensive_item_reads_pricey():
    # lst_022 (90s leather bomber) is $75 — well above typical outerwear here.
    result = compare_price(_listing("lst_022"))
    assert result["verdict"] == "pricey"
    assert result["median"] < result["item_price"]


def test_compare_price_unknown_when_no_comparables():
    # No listings to compare against → graceful "unknown", no exception.
    result = compare_price(_listing("lst_001"), listings=[])
    assert result["verdict"] == "unknown"
    assert result["median"] is None
    assert result["n_comparables"] == 0


def test_compare_price_never_raises_on_any_listing():
    # Every real listing should produce a well-formed verdict dict.
    for item in load_listings():
        result = compare_price(item)
        assert result["verdict"] in {"great_deal", "fair", "pricey", "unknown"}
        assert set(result) == {
            "verdict", "message", "median", "n_comparables", "item_price",
        }


def test_compare_price_unknown_when_price_invalid():
    # A missing/non-numeric price must not crash the arithmetic or $-formatting —
    # it returns a graceful "unknown" verdict (honoring the never-raises contract).
    item = {"id": "x", "category": "tops", "style_tags": ["vintage"], "price": None}
    result = compare_price(item)
    assert result["verdict"] == "unknown"
    assert result["median"] is None


# ── _search_with_retry (offline, no LLM) ─────────────────────────────────────

def test_retry_no_loosening_when_exact_match_exists():
    # A query that matches as-is should report no adjustments.
    results, adjustments = _search_with_retry("vintage graphic tee", None, None)
    assert len(results) > 0
    assert adjustments == []


def test_retry_drops_size_when_no_exact_match():
    # No graphic tee exists in size XXL, but dropping the size filter finds some.
    results, adjustments = _search_with_retry("vintage graphic tee", "XXL", None)
    assert len(results) > 0
    assert any("size" in note for note in adjustments)


def test_retry_drops_price_when_too_low():
    # Nothing matches "leather bomber" under $5, but it exists once price is dropped.
    results, adjustments = _search_with_retry("leather bomber", None, 5.0)
    assert len(results) > 0
    assert any("price" in note for note in adjustments)


def test_retry_returns_empty_when_truly_impossible():
    # No keywords match at all — even fully loosened, nothing is found.
    results, adjustments = _search_with_retry("designer ballgown", "XXS", 5.0)
    assert results == []
    assert adjustments == []


# ── get_trends (offline, no LLM) ─────────────────────────────────────────────

def test_get_trends_returns_ranked_tags():
    result = get_trends()
    assert result["trends"]                       # non-empty
    ranks = [t["rank"] for t in result["trends"]]
    assert ranks == sorted(ranks)                 # ordered by rank
    assert len(result["trends"]) <= 5
    assert "Trending" in result["message"]


def test_get_trends_examples_respect_size():
    # With size "M", every example title must come from an M-compatible listing.
    result = get_trends("M")
    m_titles = {
        item["title"] for item in load_listings()
        if {"m"} <= _size_tokens(item["size"])
    }
    for entry in result["trends"]:
        for title in entry["available_examples"]:
            assert title in m_titles


def test_get_trends_unavailable_when_feed_empty():
    # An empty feed yields the graceful "unavailable" message, no exception.
    result = get_trends(trends_data={})
    assert result["trends"] == []
    assert "unavailable" in result["message"].lower()


def test_get_trends_handles_size_with_no_inventory():
    # A size nothing is stocked in still lists trends without raising.
    result = get_trends("XXXL")
    assert result["trends"]                       # tags still listed
    assert all(e["available_examples"] == [] for e in result["trends"])


def test_load_trends_returns_empty_on_unreadable_feed(tmp_path, monkeypatch):
    # Regression: a feed file that exists but isn't valid UTF-8 used to raise
    # UnicodeDecodeError (not caught). Any read/parse failure must yield {} so
    # get_trends can degrade gracefully instead of crashing.
    monkeypatch.setattr(data_loader, "_DATA_DIR", str(tmp_path))
    (tmp_path / "trends.json").write_bytes(b"\xff\xfe\x00not utf-8")
    assert data_loader.load_trends() == {}


# ── profile_store (offline, uses a temp file) ───────────────────────────────

@pytest.fixture
def temp_profile(tmp_path, monkeypatch):
    """Point profile_store at a throwaway file so tests never touch real data."""
    path = tmp_path / "style_profile.json"
    monkeypatch.setattr(profile_store, "_PROFILE_PATH", str(path))
    return path


def test_profile_default_when_missing(temp_profile):
    assert not profile_store.has_profile()
    profile = profile_store.load_profile()
    assert profile["wardrobe"]["items"] == []
    assert profile["preferences"]["default_size"] is None


def test_profile_save_and_load_round_trip(temp_profile):
    profile = profile_store.load_profile()
    profile["wardrobe"]["items"] = [{"id": "w_x", "name": "Test jacket"}]
    profile["preferences"]["default_size"] = "M"
    profile["preferences"]["max_budget"] = 40.0
    profile_store.save_profile(profile)

    assert profile_store.has_profile()
    reloaded = profile_store.load_profile()
    assert reloaded["wardrobe"]["items"][0]["name"] == "Test jacket"
    assert reloaded["preferences"]["default_size"] == "M"
    assert reloaded["preferences"]["max_budget"] == 40.0


def test_profile_load_corrupt_file_returns_default(temp_profile):
    temp_profile.write_text("{ this is not valid json", encoding="utf-8")
    profile = profile_store.load_profile()   # must not raise
    assert profile["wardrobe"]["items"] == []


def test_profile_rejects_malformed_preference_types(temp_profile):
    # A hand-edited file with the wrong types (max_budget as a string, size as a
    # number) must not crash app.py's f"${max_budget:g}" formatting — load_profile
    # drops the bad values and keeps the safe defaults.
    temp_profile.write_text(
        '{"preferences": {"max_budget": "40", "default_size": 123}}',
        encoding="utf-8",
    )
    profile = profile_store.load_profile()       # must not raise
    assert profile["preferences"]["max_budget"] is None      # string rejected
    assert profile["preferences"]["default_size"] is None    # non-string rejected


def test_profile_clear_removes_file(temp_profile):
    profile_store.save_profile(profile_store.load_profile())
    assert profile_store.has_profile()
    profile_store.clear_profile()
    assert not profile_store.has_profile()
    profile_store.clear_profile()            # idempotent — no error on missing file
