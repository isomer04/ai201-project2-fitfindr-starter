"""
profile_store.py

Tiny on-disk persistence for a single user's style profile, so their wardrobe
and preferences survive across FitFindr sessions. This is a single local profile
— there's no per-user auth, since FitFindr runs as a local demo app.

Profile shape:
    {
        "wardrobe": {"items": [ ...wardrobe item dicts... ]},
        "preferences": {
            "default_size": str | None,
            "max_budget": float | None,
            "favorite_styles": [str],
        },
    }
"""

import copy
import json
import os

# Stored next to the other data files. Tests monkeypatch this attribute to point
# at a temp file so they never touch the real profile.
_PROFILE_PATH = os.path.join(
    os.path.dirname(__file__), "..", "data", "style_profile.json"
)

DEFAULT_PROFILE = {
    "wardrobe": {"items": []},
    "preferences": {
        "default_size": None,
        "max_budget": None,
        "favorite_styles": [],
    },
}


def _default_profile() -> dict:
    """Return a fresh, independently-mutable copy of the default profile."""
    return copy.deepcopy(DEFAULT_PROFILE)


def load_profile() -> dict:
    """
    Load the saved profile from disk.

    Returns a fresh default profile (empty wardrobe, empty preferences) if no
    profile has been saved yet or the file is unreadable/corrupt — never raises.
    The returned dict is always shape-normalized so callers can rely on the keys.
    """
    try:
        with open(_PROFILE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return _default_profile()

    # Be defensive about shape so a hand-edited or partial file can't crash the
    # app — start from a clean default and overlay only valid pieces.
    profile = _default_profile()
    if isinstance(data, dict):
        wardrobe = data.get("wardrobe")
        if isinstance(wardrobe, dict) and isinstance(wardrobe.get("items"), list):
            profile["wardrobe"] = wardrobe
        prefs = data.get("preferences")
        if isinstance(prefs, dict):
            if isinstance(prefs.get("default_size"), str):
                profile["preferences"]["default_size"] = prefs["default_size"]
            budget = prefs.get("max_budget")
            if isinstance(budget, (int, float)) and not isinstance(budget, bool):
                profile["preferences"]["max_budget"] = budget
            if isinstance(prefs.get("favorite_styles"), list):
                profile["preferences"]["favorite_styles"] = prefs["favorite_styles"]
    return profile


def save_profile(profile: dict) -> None:
    """Persist `profile` to disk as UTF-8 JSON (pretty-printed)."""
    with open(_PROFILE_PATH, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)


def has_profile() -> bool:
    """True if a saved profile file exists on disk."""
    return os.path.exists(_PROFILE_PATH)


def clear_profile() -> None:
    """Delete the saved profile file if it exists (no-op otherwise)."""
    try:
        os.remove(_PROFILE_PATH)
    except FileNotFoundError:
        pass
