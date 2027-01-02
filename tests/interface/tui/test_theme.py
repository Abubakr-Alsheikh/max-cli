"""The theme's colours: readable text, and kinds of work that stay apart."""

from itertools import combinations
from math import dist

import pytest
from textual.color import Color, rgb_to_lab

from max_cli.interface.tui.home_stats import TYPE_LOOK
from max_cli.interface.tui.theme import MAX_CYBER
from max_cli.interface.tui.widgets.page_icons import page_colour
from max_cli.interface.tui.widgets.sidebar import SECTIONS

VARIABLES = MAX_CYBER.to_color_system().generate()
MIN_TEXT_CONTRAST = 4.5  # WCAG AA for normal text
# How far apart two colours sit in CIELAB. Two shades of one hue that are
# hard to tell apart in a thin bar measure below about 20.
MIN_KIND_DISTANCE = 20

TEXT = ("foreground", "text-muted", "primary", "accent", "warning", "error", "success")
# (text, fill, percent): text on a card tinted by a fill, as the CSS draws it.
TINTED = [
    ("accent", "accent", 15),  # a selected chip
    ("foreground", "accent", 15),  # the open page in the sidebar
    ("primary", "secondary", 25),  # a PICK UP AGAIN chip under the mouse
    ("primary", "secondary", 30),  # "Open on the PDF page" under the mouse
    ("error", "secondary", 20),  # Cancel on a row, under the mouse
    ("warning", "secondary", 20),  # Retry on a row, under the mouse
]


def colour(name: str) -> Color:
    return Color.parse(VARIABLES[name.lstrip("$")])


def luminance(value: Color) -> float:
    channels = [part / 255 for part in value.rgb]
    red, green, blue = (
        part / 12.92 if part <= 0.03928 else ((part + 0.055) / 1.055) ** 2.4
        for part in channels
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(text: Color, background: Color) -> float:
    lighter, darker = sorted((luminance(text), luminance(background)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def distance(first: Color, second: Color) -> float:
    return dist(rgb_to_lab(first), rgb_to_lab(second))


def tinted_card(fill: str, percent: int) -> Color:
    return colour("surface").blend(colour(fill), percent / 100)


@pytest.mark.parametrize("background", ["panel", "surface", "boost"])
@pytest.mark.parametrize("text", TEXT)
def test_text_is_readable(text, background):
    assert contrast(colour(text), colour(background)) >= MIN_TEXT_CONTRAST


@pytest.mark.parametrize(("text", "fill", "percent"), TINTED)
def test_text_on_a_tinted_card_is_readable(text, fill, percent):
    assert contrast(colour(text), tinted_card(fill, percent)) >= MIN_TEXT_CONTRAST


@pytest.mark.parametrize("page", [section[0] for section in SECTIONS])
def test_a_page_code_is_readable_when_its_page_is_open(page):
    code = colour(page_colour(page))
    assert contrast(code, tinted_card("accent", 15)) >= MIN_TEXT_CONTRAST


def test_kinds_and_states_are_told_apart_by_colour():
    styles = {kind: look.style for kind, look in TYPE_LOOK.items()}
    styles["failed"] = "$error"
    close = [
        (first, second)
        for first, second in combinations(styles, 2)
        if distance(colour(styles[first]), colour(styles[second])) < MIN_KIND_DISTANCE
    ]
    assert close == []
