"""
app.py

Gradio interface for FitFindr.

Run with:
    python app.py

Then open the localhost URL shown in your terminal (usually http://localhost:7860,
but check your terminal — the port may differ).
"""

import gradio as gr

from agent import run_agent, _parse_query
from utils.data_loader import get_example_wardrobe, get_empty_wardrobe
from utils.profile_store import load_profile, save_profile

WARDROBE_CHOICES = [
    "Example wardrobe",
    "Empty wardrobe (new user)",
    "My saved profile",
]


# ── query handler ─────────────────────────────────────────────────────────────

def _format_trends(session: dict) -> str:
    """Render the get_trends result into a short multi-line panel string."""
    trends = session.get("trends")
    if not trends:
        return ""
    lines = [trends["message"]]
    for entry in trends.get("trends", []):
        example = ""
        if entry.get("available_examples"):
            example = f" — e.g. {entry['available_examples'][0]}"
        lines.append(f"#{entry['rank']} {entry['tag']}{example}")
    return "\n".join(lines)


def _select_wardrobe(wardrobe_choice: str) -> dict:
    """Map the wardrobe radio choice to an actual wardrobe dict."""
    if wardrobe_choice == "Empty wardrobe (new user)":
        return get_empty_wardrobe()
    if wardrobe_choice == "My saved profile":
        return load_profile()["wardrobe"]
    return get_example_wardrobe()


def _apply_saved_preferences(user_query: str) -> str:
    """
    Seed a query with the user's saved size/budget preferences when the query
    itself doesn't mention them, so a returning user doesn't have to restate
    them. Returns the (possibly augmented) query string.
    """
    prefs = load_profile().get("preferences", {})
    parsed = _parse_query(user_query)
    extra = ""
    if parsed["size"] is None and prefs.get("default_size"):
        extra += f" size {prefs['default_size']}"
    if parsed["max_price"] is None and prefs.get("max_budget") is not None:
        extra += f" under ${prefs['max_budget']:g}"
    return user_query + extra


def handle_query(user_query: str, wardrobe_choice: str) -> tuple[str, str, str, str, str]:
    """
    Called by Gradio when the user submits a query.

    Args:
        user_query:     The text the user typed into the search box.
        wardrobe_choice: Either "Example wardrobe" or "Empty wardrobe (new user)".

    Returns:
        A tuple of five strings:
            (listing_text, outfit_suggestion, fit_card, price_check, trends)
        Each string maps to one of the five output panels in the UI.
    """
    if not user_query or not user_query.strip():
        return "Please enter a query describing what you're looking for.", "", "", "", ""

    wardrobe = _select_wardrobe(wardrobe_choice)

    # When shopping from a saved profile, fall back to the user's remembered
    # size/budget for anything they didn't specify in this query.
    effective_query = user_query
    if wardrobe_choice == "My saved profile":
        effective_query = _apply_saved_preferences(user_query)

    session = run_agent(effective_query, wardrobe)

    # Trends are computed regardless of whether the search found anything, so
    # they show in their panel even on the no-results path.
    trends_text = _format_trends(session)

    if session["error"]:
        return session["error"], "", "", "", trends_text

    item = session["selected_item"]
    listing_text = (
        f"{item['title']}\n"
        f"${item['price']:.2f} — {item['platform']}, {item['condition']} condition\n"
        f"Size: {item['size']}\n"
        f"Tags: {', '.join(item['style_tags'])}"
    )

    # Surface the retry/fallback notice (if the search had to be loosened).
    if session.get("notice"):
        listing_text = f"{session['notice']}\n\n{listing_text}"

    price_check = ""
    if session.get("price_assessment"):
        price_check = session["price_assessment"]["message"]

    return (
        listing_text,
        session["outfit_suggestion"],
        session["fit_card"],
        price_check,
        trends_text,
    )


def save_current_profile(user_query: str, wardrobe_choice: str) -> str:
    """
    Persist the currently selected wardrobe — plus any size/budget mentioned in
    the current query — as the user's saved profile. Returns a status message.
    A failed save is reported but never raises, so the rest of the app keeps
    working.
    """
    wardrobe = _select_wardrobe(wardrobe_choice)
    profile = load_profile()
    profile["wardrobe"] = wardrobe

    if user_query and user_query.strip():
        parsed = _parse_query(user_query)
        if parsed["size"]:
            profile["preferences"]["default_size"] = parsed["size"]
        if parsed["max_price"] is not None:
            profile["preferences"]["max_budget"] = parsed["max_price"]

    try:
        save_profile(profile)
    except OSError as exc:
        return f"⚠️ Couldn't save your profile ({exc}). Your search still works."

    prefs = profile["preferences"]
    size = prefs.get("default_size") or "—"
    budget = (
        f"${prefs['max_budget']:g}" if prefs.get("max_budget") is not None else "—"
    )
    n = len(wardrobe.get("items", []))
    return (
        f"💾 Saved! {n} wardrobe item(s) remembered · default size: {size} · "
        f'budget: {budget}. Choose "My saved profile" next time.'
    )


# ── interface ─────────────────────────────────────────────────────────────────

EXAMPLE_QUERIES = [
    "vintage graphic tee under $30",
    "90s track jacket in size M",
    "flowy midi skirt under $40",
    "black combat boots size 8",
    "designer ballgown size XXS under $5",   # deliberate no-results test
]

def build_interface():
    with gr.Blocks(title="FitFindr") as demo:
        gr.Markdown("""
# FitFindr 🛍️
Find secondhand pieces and get outfit ideas based on your wardrobe.
Describe what you're looking for — include size and price if you want to filter.
        """)

        with gr.Row():
            query_input = gr.Textbox(
                label="What are you looking for?",
                placeholder="e.g. vintage graphic tee under $30, size M",
                lines=2,
                scale=3,
            )
            wardrobe_choice = gr.Radio(
                choices=WARDROBE_CHOICES,
                value="Example wardrobe",
                label="Wardrobe",
                scale=1,
            )

        with gr.Row():
            submit_btn = gr.Button("Find it", variant="primary", scale=2)
            save_btn = gr.Button("💾 Save as my profile", scale=1)

        profile_status = gr.Textbox(
            label="Profile",
            lines=1,
            interactive=False,
        )

        with gr.Row():
            listing_output = gr.Textbox(
                label="🛍️ Top listing found",
                lines=8,
                interactive=False,
            )
            outfit_output = gr.Textbox(
                label="👗 Outfit idea",
                lines=8,
                interactive=False,
            )
            fitcard_output = gr.Textbox(
                label="✨ Your fit card",
                lines=8,
                interactive=False,
            )

        with gr.Row():
            price_output = gr.Textbox(
                label="💰 Price check",
                lines=2,
                interactive=False,
            )
            trends_output = gr.Textbox(
                label="🔥 Trending in your size",
                lines=6,
                interactive=False,
            )

        gr.Examples(
            examples=[[q, "Example wardrobe"] for q in EXAMPLE_QUERIES],
            inputs=[query_input, wardrobe_choice],
            label="Try these queries",
        )

        submit_btn.click(
            fn=handle_query,
            inputs=[query_input, wardrobe_choice],
            outputs=[listing_output, outfit_output, fitcard_output, price_output, trends_output],
        )
        query_input.submit(
            fn=handle_query,
            inputs=[query_input, wardrobe_choice],
            outputs=[listing_output, outfit_output, fitcard_output, price_output, trends_output],
        )
        save_btn.click(
            fn=save_current_profile,
            inputs=[query_input, wardrobe_choice],
            outputs=[profile_status],
        )

    return demo


if __name__ == "__main__":
    demo = build_interface()
    demo.launch()
