"""The dashboard's colour theme (PLANS/active/dashboard-design-system.md, R2).

One registered Textual theme instead of `$variable` overrides in the app
CSS. Overrides there only reached the app's own CSS; every widget's
DEFAULT_CSS and every `Content` style still saw Textual's default theme,
so the same `$accent` had one colour in one place and another elsewhere.

The look: blue on deep navy, with orange for what is focused, selected or
the highlight. `tests/interface/tui/test_theme.py` checks that text keeps a
4.5:1 contrast and that the kinds in Home's charts stay apart.
"""

from textual.theme import Theme

THEME_NAME = "max-cyber"

MAX_CYBER = Theme(
    name=THEME_NAME,
    primary="#60a5fa",  # light blue: titles, values, primary actions
    secondary="#3b82f6",  # blue: edges and fills under the mouse, not text
    accent="#f97316",  # orange: focus, selection, today, highlights
    warning="#facc15",  # yellow, so it never reads as the orange
    error="#ff5c72",
    success="#34d399",
    foreground="#e2e8f0",
    background="#020617",
    surface="#0f172a",  # cards
    panel="#020617",  # page background
    boost="#1e293b",  # hover, tracks, unselected chips
    dark=True,
    variables={
        # Textual drops a theme's `boost` when it also sets `panel`: $boost
        # came out transparent. Named here, it keeps its colour.
        "boost": "#1e293b",
        "block-hover-background": "#1e293b",
        # A switch's track and the mark in an empty checkbox; on this page
        # colour Textual's own shade is black on black.
        "panel-darken-2": "#1e293b",
        "border": "#334155",
        "border-blurred": "#1e293b",
        "text-muted": "#94a3b8",
        "footer-key-foreground": "#f97316",
        "block-cursor-background": "#f97316",
        "block-cursor-foreground": "#020617",
        "input-selection-background": "#f97316 35%",
        "scrollbar": "#334155",
        "scrollbar-hover": "#f97316",
        "scrollbar-active": "#ea580c",
        "scrollbar-background": "#020617",
        "scrollbar-background-hover": "#020617",
        "scrollbar-corner-color": "#020617",
        # Shades that home_stats.TYPE_LOOK uses for kinds of work. Textual's
        # own shades of blue, orange and yellow sat too close to the base.
        "primary-lighten-2": "#dbeafe",
        "accent-lighten-2": "#fed7aa",
        "warning-lighten-2": "#bef264",
        "foreground-darken-3": "#a0abbc",
    },
)
