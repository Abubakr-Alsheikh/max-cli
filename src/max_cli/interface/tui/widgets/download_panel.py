"""Download page: paste a link, see what it is, pick a format and quality, download.

- Pasting a link checks it: title, channel, length, views, subtitles, and the
  qualities the video really has, with sizes (MP3 sizes too). A playlist
  lists its items to tick. Several links pasted at once become one download
  each.
- The OPTIONS card beside the preview holds every other `grab download`
  option, taken from the command catalog, in a few rows.
- One "Whole playlist" box decides what a link to a video inside a playlist
  gets: the video, or the playlist with its items to tick. The items box
  ticks the first N or ranges such as 5-20.
- The PART card downloads the whole video or only a stretch of it: From
  and To times (a link's `t=` fills From), checked as you type against the
  video's length, with the part's length and size; the Download button and
  the download's row name the part.
- The TAGS card sets the artist, album, genre and year written into the
  files, numbers a playlist's tracks by their place in it, and can save into
  Album or Artist/Album folders. It shows for audio; for video, tick Tags.
- Check locks its button and shows a spinner with the seconds so far,
  until the site answers.
- Each download gets a row with progress and a Cancel that really stops it.
  History sits in the next tab, a page of rows at a time with a filter.
- The TOOLS card holds the rest of `max grab`: download stats, the YouTube
  fix (`pot-setup`), and shortcuts to the folder, the queue and settings.

See PLANS/active/grab-page-redesign.md.
"""

import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical
from textual.content import Content
from textual.events import Resize
from textual.message import Message
from textual.timer import Timer
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Input,
    Label,
    SelectionList,
    Static,
    TabbedContent,
    TabPane,
)

from max_cli.common.typed_path import typed_path, unquoted
from max_cli.common.utils import format_size
from max_cli.config import settings
from max_cli.core.catalog import get_action
from max_cli.core.engines.download_history import DownloadHistory
from max_cli.interface.tui.messages import OpenPage
from max_cli.interface.tui.text import HEADER_MARK, markup, relative_time
from max_cli.interface.tui.ui_prefs import (
    DOWNLOAD_FOLDER_PREF,
    download_folder,
    load_prefs,
    save_pref,
)
from max_cli.interface.tui.widgets.action_form import ActionForm
from max_cli.interface.tui.widgets.charts import Meter
from max_cli.interface.tui.widgets.clearable_input import ClearableInput
from max_cli.interface.tui.widgets.jobs_drawer import JobsDrawer
from max_cli.interface.tui.workers import show_from_worker

GRAB_ACTION_ID = "grab.download"
# The OPTIONS card shows these catalog options. The Format and Quality buttons
# already cover media type, quality and (for odd heights) resolution.
ADVANCED_FIELDS = (
    "resolution",
    "subtitles",
    "include_metadata",
    "player_client",
)
# The PART card: a download's row while FFmpeg fetches a part, which sends
# no progress, and how often its clock ticks.
PART_NOTE = "FFmpeg sends no progress for a part"
PART_TICK_SECONDS = 1.0
PART_WHOLE_HINT = (
    "The whole video. Pick Only part to download a stretch, such as 1:00 to 5:00."
)
# A YouTube link's start time: t=90, t=90s, t=1m30s, t=1h2m3s.
LINK_TIME = re.compile(r"[?&#](?:t|start)=(\d+h)?(\d+m)?(\d+)?s?(?:&|$)")
# The TAGS card: what goes into the files, and the folders they go in.
TAG_FIELDS = (
    "artist",
    "album",
    "genre",
    "year",
    "sort_into",
    "track_numbers",
    "split_title",
)
# TAGS choices kept for next time. Artist and album belong to one download.
REMEMBERED_TAG_FIELDS = ("sort_into", "track_numbers", "split_title")
TAGS_PREF = "download_tags"
ITEMS_HELP = "10 ticks the first 10; 5-20 or 1-3,7 tick those items"
LINK_PATTERN = re.compile(r"https?://\S+")
AUTO_CHECK_SECONDS = 0.6
# At most this often per download. Every update is a repaint, and on Windows
# Textual can't ask the terminal to show a frame all at once, so a burst of
# repaints shows up as flashing (PLANS/active/dashboard-design-system.md).
PROGRESS_REFRESH_SECONDS = 0.5
# Row changes that change the running count shown on the tabs.
STATE_CHANGES = frozenset({"set_started", "set_done", "set_failed", "set_cancelled"})
SLOT_POLL_SECONDS = 0.2
PREVIEW_LINK_LIMIT = 8
# The spinner while a link is checked: one frame per tick, on one line.
SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
SPINNER_SECONDS = 0.12
# After this long, say why a check can take a while.
SLOW_CHECK_SECONDS = 8
FORMAT_PREF = "download_format"

HISTORY_LIMIT = 500
HISTORY_PAGE_ROWS = 8
# The history columns besides the title, with their widths. The title takes
# what's left of the card's width.
HISTORY_COLUMNS = (("Type", 11), ("Size", 9), ("Site", 16), ("When", 8))
HISTORY_STATE_WIDTH = 2
HISTORY_MIN_TITLE = 20
# Page padding, card border and padding, and the page's scrollbar, in columns.
HISTORY_CHROME_WIDTH = 14
# DataTable pads each cell by one column on both sides.
CELL_PADDING = 2
QUALITY_NAMES = {"ss": "360p", "s": "480p", "m": "720p", "h": "1080p", "x": "best"}

FACT_KEY_WIDTH = 11
SUBTITLES_SHOWN = 4
SEPARATOR = "  ·  "
FORBIDDEN_MARK = "403"
TAGS_HINT = (
    "Empty fields keep what the site says. A playlist gives the album "
    "its name and numbers the tracks."
)


@dataclass
class QualityChoice:
    name: str  # Best, 1080p60, High
    values: dict[str, Any]  # quality / resolution for grab.download
    kbps: Optional[int] = None  # MP3 bitrate, for audio choices
    size_bytes: Optional[int] = None

    @property
    def label(self) -> str:
        """Chip text: 1080p60 · 393 MB, or 192 kbps · 86 MB for audio."""
        parts = [
            f"{self.kbps} kbps" if self.kbps else self.name,
            short_size(self.size_bytes) if self.size_bytes else "",
        ]
        return " · ".join(part for part in parts if part)


VIDEO_CHOICES = [
    QualityChoice("Best", {"quality": "x"}),
    QualityChoice("1080p", {"quality": "h"}),
    QualityChoice("720p", {"quality": "m"}),
    QualityChoice("480p", {"quality": "s"}),
    QualityChoice("360p", {"quality": "ss"}),
]
# The bitrates network_engine.QUALITY_MAP gives yt-dlp's MP3 conversion.
AUDIO_CHOICES = [
    QualityChoice("Best", {"quality": "x"}, kbps=320),
    QualityChoice("High", {"quality": "h"}, kbps=192),
    QualityChoice("Medium", {"quality": "m"}, kbps=128),
    QualityChoice("Small", {"quality": "s"}, kbps=64),
]


def short_size(size_bytes: float) -> str:
    """Rounded size for labels: 296 MB, 1.2 GB, 850 KB."""
    for unit, scale in (("GB", 1024**3), ("MB", 1024**2), ("KB", 1024)):
        if size_bytes >= scale:
            value = size_bytes / scale
            return f"{value:.1f} {unit}" if value < 10 else f"{value:.0f} {unit}"
    return f"{size_bytes:.0f} B"


def short_count(count: int) -> str:
    """1234567 as 1.2M, 34500 as 34K."""
    for unit, scale in (("B", 10**9), ("M", 10**6), ("K", 10**3)):
        if count >= scale:
            value = count / scale
            return f"{value:.1f}{unit}" if value < 10 else f"{value:.0f}{unit}"
    return str(count)


def mp3_size(kbps: int, seconds: float) -> int:
    """An MP3 at a constant bitrate: kilobits per second times the length."""
    return int(kbps * 1000 / 8 * seconds)


def video_choices_for(media: Any) -> list[QualityChoice]:
    """Choices for a checked video: Best, then each height it offers, with sizes."""
    best_size = media.qualities[0].size_bytes if media.qualities else None
    choices = [QualityChoice("Best", {"quality": "x"}, size_bytes=best_size)]
    for option in media.qualities:
        values: dict[str, Any] = (
            {"quality": option.quality_code}
            if option.quality_code
            else {"resolution": option.height}
        )
        choices.append(
            QualityChoice(option.label, values, size_bytes=option.size_bytes)
        )
    return choices


def audio_choices_for(media: Any) -> list[QualityChoice]:
    """The MP3 bitrates, with the size each makes of a checked video."""
    seconds = None if media is None or media.is_playlist else media.duration
    return [
        QualityChoice(
            choice.name,
            choice.values,
            kbps=choice.kbps,
            size_bytes=mp3_size(choice.kbps, seconds)
            if choice.kbps and seconds
            else None,
        )
        for choice in AUDIO_CHOICES
    ]


def start_from_link(url: str) -> str:
    """The start time a link carries (YouTube's t=1m30s), as "1:30"; "" for none."""
    from max_cli.core.engines.download_section import clock

    found = LINK_TIME.search(url)
    if not found or not any(found.groups()):
        return ""
    hours, minutes, seconds = (
        int((part or "0").rstrip("hm")) for part in found.groups()
    )
    total = hours * 3600 + minutes * 60 + seconds
    return clock(total) if total else ""


@dataclass
class PartCheck:
    """What the PART card says about the typed times."""

    message: Content
    ok: bool  # the times can be downloaded
    label: str = ""  # "1:00-5:00", for the Download button
    fraction: Optional[float] = None  # of the video's length, for sizes


def check_part(
    start: str, end: str, duration: Optional[float], size_bytes: Optional[int]
) -> PartCheck:
    """Check the PART card's times against the video's length (None when
    unknown, as for a playlist) and describe the part: its length and size."""
    from max_cli.core.engines.download_section import DownloadSection, clock

    try:
        section = DownloadSection.parse(start, end)
    except ValueError as exc:
        return PartCheck(Content.styled(str(exc), "$error"), False)
    if section is None:
        return PartCheck(
            Content.styled(
                "Type a From or a To time, such as 1:00 and 5:00.", "$warning"
            ),
            False,
        )
    if not duration:
        return PartCheck(
            Content.assemble(
                (section.label().replace("-", " to "), "bold $primary"),
                (f"{SEPARATOR}of every video", "$text-muted"),
            ),
            True,
            section.label(),
        )
    if section.start >= duration:
        return PartCheck(
            Content.styled(
                f"From is past the end of the video ({clock(duration)}).", "$error"
            ),
            False,
        )
    stop = min(section.end, duration) if section.end is not None else duration
    fraction = (stop - section.start) / duration
    parts: list[tuple[str, str]] = [
        (f"{clock(section.start)} to {clock(stop)}", "bold $primary"),
        (
            f"{SEPARATOR}{clock(stop - section.start)} of {clock(duration)}",
            "$text-muted",
        ),
    ]
    if size_bytes:
        parts.append(
            (f"{SEPARATOR}about {short_size(size_bytes * fraction)}", "$text-muted")
        )
    if section.end is not None and section.end > duration:
        parts.append((f"{SEPARATOR}To is past the end: it stops there", "$warning"))
    return PartCheck(Content.assemble(*parts), True, section.label(), fraction)


def section_label(values: dict[str, Any]) -> str:
    """ "1:00-5:00" when a download's values ask for part of the video, else ""."""
    from max_cli.core.engines.download_section import DownloadSection

    try:
        section = DownloadSection.parse(values.get("start"), values.get("end"))
    except ValueError:
        return ""
    return section.label() if section else ""


def playlist_items(selected: list[int], total: int) -> Optional[str]:
    """yt-dlp's playlist_items for the ticked items: None for all, else "1-3,7"."""
    if len(selected) == total:
        return None
    ranges: list[list[int]] = []
    for index in sorted(selected):
        if ranges and ranges[-1][1] == index - 1:
            ranges[-1][1] = index
        else:
            ranges.append([index, index])
    return ",".join(
        str(start) if start == end else f"{start}-{end}" for start, end in ranges
    )


def items_to_tick(text: str, total: int) -> Optional[set[int]]:
    """The playlist items `text` names: "10" is the first 10, "5-20" and
    "1-3,7" are those items. Items past the end are left out. None when the
    text isn't a list of numbers and ranges."""
    text = text.strip().replace(" ", "")
    if not text:
        return None
    if text.isdigit():
        return set(range(1, min(int(text), total) + 1))
    chosen: set[int] = set()
    for part in text.split(","):
        start, dash, end = part.partition("-")
        if not start.isdigit() or (dash and not end.isdigit()):
            return None
        first, last = int(start), int(end) if dash else int(start)
        chosen.update(range(max(first, 1), min(last, total) + 1))
    return chosen


def _duration(seconds: Optional[float]) -> str:
    if not seconds:
        return ""
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{secs:02}" if hours else f"{minutes}:{secs:02}"


def _joined(*parts: str) -> str:
    return SEPARATOR.join(part for part in parts if part)


def _fact(key: str, value: str, style: str = "") -> Content:
    return Content.assemble(
        (f"{key:<{FACT_KEY_WIDTH}}", "$text-muted"), (value or "-", style)
    )


def _subtitles(media: Any) -> str:
    languages = media.subtitle_languages
    shown = ", ".join(languages[:SUBTITLES_SHOWN])
    if len(languages) > SUBTITLES_SHOWN:
        shown += f" +{len(languages) - SUBTITLES_SHOWN} more"
    return _joined(shown, "auto captions" if media.has_auto_captions else "")


def media_facts(media: Any) -> Content:
    """The preview's details: one labelled line per fact the site gave."""
    lines = [_fact("Channel", media.uploader)]
    if media.is_playlist:
        total = media.total_duration
        lines.append(
            _fact(
                "Items",
                _joined(
                    f"{len(media.entries)} videos",
                    f"{_duration(total)} in all" if total else "",
                ),
                "bold $primary",
            )
        )
    else:
        length = "LIVE now" if media.is_live else _duration(media.duration)
        chapters = f"{media.chapter_count} chapters" if media.chapter_count else ""
        lines.append(
            _fact(
                "Length", _joined(length, chapters), "$error" if media.is_live else ""
            )
        )
    stats = _joined(
        f"{short_count(media.view_count)} views" if media.view_count else "",
        f"{short_count(media.like_count)} likes" if media.like_count else "",
        media.upload_date,
    )
    if stats:
        lines.append(_fact("Stats", stats))
    if media.qualities:
        top = media.qualities[0]
        lines.append(
            _fact(
                "Video",
                _joined(
                    f"up to {top.label}",
                    f"{len(media.qualities)} qualities",
                    short_size(top.size_bytes) if top.size_bytes else "",
                ),
                "$primary",
            )
        )
    audio = _joined(
        media.audio_codec,
        f"{media.audio_bitrate} kbps" if media.audio_bitrate else "",
        short_size(media.audio_size_bytes) if media.audio_size_bytes else "",
    )
    if audio:
        lines.append(_fact("Audio", audio, "$accent-lighten-2"))
    if media.subtitle_languages or media.has_auto_captions:
        lines.append(_fact("Subtitles", _subtitles(media)))
    if media.site:
        lines.append(_fact("Source", media.site))
    return Content("\n").join(lines)


def history_kind(used: dict[str, Any]) -> str:
    """What a past download was: Audio MP3, or Video with its quality."""
    if used.get("audio_only"):
        return "Audio MP3"
    height = used.get("custom_height")
    if height:
        return f"Video {height}p"
    return f"Video {QUALITY_NAMES.get(str(used.get('quality')), '')}".strip()


def _clip(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


@dataclass
class DownloadJob:
    job_id: int
    url: str
    values: dict[str, Any]
    title: str
    cancel: threading.Event = field(default_factory=threading.Event)
    output_folder: Optional[Path] = None
    finished: bool = False


class DownloadRow(Vertical):
    """One download in four lines: title and a one-line button, a slim
    progress bar, details, and a gap.

    The bar is a charts.Meter: Textual's ProgressBar runs a timer of its own
    and didn't take the theme's colours.
    """

    DEFAULT_CSS = """
    DownloadRow {
        height: auto;
        background: $boost 40%;
        border-left: outer $primary;
        padding: 0 1 0 2;
        margin-bottom: 1;
    }
    DownloadRow.-done {
        border-left: outer $success;
    }
    DownloadRow.-failed {
        border-left: outer $error;
    }
    DownloadRow.-cancelled {
        border-left: outer $border;
    }
    DownloadRow .row-head {
        height: 1;
    }
    DownloadRow .row-title {
        width: 1fr;
        height: 1;
        text-style: bold;
    }
    DownloadRow .row-info {
        height: auto;
        color: $text-muted;
    }
    DownloadRow .row-part {
        width: auto;
        height: 1;
        padding: 0 1;
        color: $accent;
        text-style: bold;
    }
    /* One-line buttons, so a row isn't three lines taller than its text. */
    DownloadRow Button.row-action,
    DownloadRow Button.row-action:hover,
    DownloadRow Button.row-action:focus,
    DownloadRow Button.row-action.-active {
        height: 1;
        min-width: 14;
        border: none;
        background: $boost;
        text-style: bold;
    }
    DownloadRow Button.row-action:hover {
        background: $secondary 20%;
    }
    DownloadRow Button.-cancel {
        color: $error;
    }
    DownloadRow Button.-open {
        color: $success;
    }
    DownloadRow Button.-retry {
        color: $warning;
    }
    """

    def __init__(self, job: DownloadJob) -> None:
        super().__init__(id=f"job-{job.job_id}")
        self.job = job
        self._part = section_label(job.values)  # "1:00-5:00", "" for whole
        self._part_started = 0.0
        self._part_timer: Optional[Timer] = None

    def compose(self) -> ComposeResult:
        with Horizontal(classes="row-head"):
            yield Static(Content(self.job.title), classes="row-title")
            if self._part:
                yield Static(f"PART {self._part}", classes="row-part")
            yield Button(
                "Cancel",
                id=f"cancel-{self.job.job_id}",
                classes="row-action -cancel",
            )
        yield Meter(classes="row-meter")
        yield Static("Waiting for a free slot...", classes="row-info")

    def _info(self, text: "str | Content", layout: bool = True) -> None:
        self.query_one(".row-info", Static).update(text, layout=layout)

    def set_title(self, title: str) -> None:
        self.job.title = title
        self.query_one(".row-title", Static).update(Content(title))

    def set_started(self) -> None:
        if not self._part:
            self._info("Starting...")
            return
        # No progress comes for a part: a clock shows it's still working.
        self._part_started = time.monotonic()
        self._show_part_clock()
        self._part_timer = self.set_interval(PART_TICK_SECONDS, self._show_part_clock)

    def _show_part_clock(self) -> None:
        elapsed = _duration(int(time.monotonic() - self._part_started)) or "0s"
        self._info(
            f"Downloading {self._part} only{SEPARATOR}{elapsed}{SEPARATOR}{PART_NOTE}",
            layout=False,
        )

    def _stop_part_clock(self) -> None:
        if self._part_timer is not None:
            self._part_timer.stop()
            self._part_timer = None

    def set_progress(self, percent: float, speed: float, eta: int) -> None:
        parts = [f"{percent:.0f}%"]
        if speed:
            parts.append(f"{format_size(speed)}/s")
        if eta:
            parts.append(f"{_duration(eta)} left")
        # One repaint for bar and text; the one-line text needs no page layout.
        with self.app.batch_update():
            self.query_one(Meter).set_value(percent)
            self._info(SEPARATOR.join(parts), layout=False)

    def _swap_button(self, label: str, button_id: str, kind: str) -> None:
        head = self.query_one(".row-head", Horizontal)
        for button in head.query(Button):
            button.remove()
        head.mount(Button(label, id=button_id, classes=f"row-action {kind}"))

    def set_done(self, message: str, size_bytes: int) -> None:
        self._stop_part_clock()
        self.job.finished = True
        self.add_class("-done")
        self.query_one(Meter).set_value(100, "$success")
        size = f"{SEPARATOR}{format_size(size_bytes)}" if size_bytes else ""
        self._info(
            markup(
                "[$success]Done.[/$success] $message$size", message=message, size=size
            )
        )
        self._swap_button("Open folder", f"open-{self.job.job_id}", "-open")

    def set_failed(self, error: str) -> None:
        self._stop_part_clock()
        self.job.finished = True
        self.add_class("-failed")
        self.query_one(Meter).display = False
        hint = (
            "\nYouTube blocked it. The YouTube fix in TOOLS below usually helps."
            if FORBIDDEN_MARK in error
            else ""
        )
        self._info(
            markup("[$error]Failed:[/$error] $error$hint", error=error, hint=hint)
        )
        self._swap_button("Retry", f"retry-{self.job.job_id}", "-retry")

    def set_cancelled(self) -> None:
        self._stop_part_clock()
        self.job.finished = True
        self.add_class("-cancelled")
        self.query_one(Meter).display = False
        self._info(
            Content.from_markup(
                "[$warning]Cancelled.[/$warning] Partial files were removed."
            )
        )
        self._swap_button("Retry", f"retry-{self.job.job_id}", "-retry")


class DownloadPanel(Vertical):
    """The Download page."""

    BINDINGS = [
        Binding("ctrl+r", "run_form", "Download"),
        Binding("ctrl+t", "queue_form", "Queue"),
        Binding("ctrl+o", "browse", "Save to"),
        Binding("ctrl+g", "open_folder", "Open folder"),
    ]

    class RunningChanged(Message):
        """How many downloads run now; the sidebar shows it as a badge."""

        def __init__(self, running: int) -> None:
            super().__init__()
            self.running = running

    DEFAULT_CSS = """
    DownloadPanel {
        height: 1fr;
        overflow-y: auto;
        padding: 1 2;
    }
    #dl-header {
        height: 3;
        margin-bottom: 1;
    }
    #dl-title {
        width: 1fr;
        height: 3;
    }
    .segmented {
        width: auto;
        height: 3;
    }
    .segmented Button, .chip {
        min-width: 10;
        margin: 0;
        border: tall $boost;
        background: $boost;
    }
    .segmented Button:hover, .chip:hover {
        border: tall $secondary;
    }
    .segmented Button.-selected, .chip.-selected {
        background: $accent 15%;
        color: $accent;
        text-style: bold;
        border: tall $accent;
    }
    .card {
        height: auto;
        background: $surface;
        border: round $border;
        border-title-color: $primary;
        border-title-style: bold;
        padding: 0 1;
        margin-bottom: 1;
    }
    .card:focus-within {
        border: round $accent;
    }
    #dl-link-row, #dl-folder-row, #dl-actions,
    #dl-playlist-actions, #dl-history-bar,
    #dl-history-actions, #dl-jobs-bar, #dl-fix-row, #dl-tool-buttons {
        height: auto;
    }
    #dl-url, #dl-output {
        width: 1fr;
    }
    #dl-main {
        height: auto;
        grid-size: 2;
        grid-columns: 5fr 4fr;
        grid-gutter: 0 2;
    }
    #dl-left, #dl-right {
        height: auto;
    }
    #dl-preview-title {
        text-style: bold;
        color: $primary;
        margin-top: 1;
    }
    #dl-preview-meta {
        margin: 1 0;
    }
    #dl-duplicate, .field-name, #dl-history-page, #dl-history-empty,
    #dl-jobs-empty {
        color: $text-muted;
    }
    .field-name {
        width: 9;
        padding-top: 1;
    }
    .field-caption {
        color: $text-muted;
        text-style: bold;
        margin-top: 1;
    }
    #dl-format-row {
        width: 1fr;
    }
    #dl-format-row Button {
        width: 1fr;
    }
    #dl-quality {
        grid-size: 2;
        grid-gutter: 0 1;
        grid-rows: 3;
        height: auto;
        width: 1fr;
    }
    /* Top and bottom edges only: side borders cost two columns of text. */
    #dl-quality .chip {
        width: 100%;
        border-left: none;
        border-right: none;
        padding: 0;
    }
    #dl-playlist {
        height: auto;
        max-height: 14;
    }
    #dl-page-options {
        height: auto;
    }
    /* The same look as the compact form's checkboxes above them. */
    #dl-page-options Checkbox {
        width: 1fr;
        border: none;
        padding: 0;
        background: transparent;
    }
    #dl-page-options Checkbox:focus {
        text-style: bold;
        color: $accent;
    }
    #dl-page-options Checkbox > .toggle--button {
        color: $border;
        background: $boost;
    }
    #dl-page-options Checkbox.-on > .toggle--button {
        color: $success;
        background: $boost;
    }
    #dl-pl-items {
        width: 1fr;
    }
    #dl-part-mode {
        width: 1fr;
        margin-top: 1;
    }
    #dl-part-mode Button {
        width: 1fr;
    }
    #dl-part-times {
        height: auto;
    }
    .part-field {
        width: 1fr;
        height: auto;
        margin-right: 1;
    }
    /* Caption (with its margin) and the input's top edge: level with the text. */
    #dl-part-exact {
        width: auto;
        margin-top: 3;
        border: none;
        background: transparent;
    }
    #dl-part-exact > .toggle--button {
        color: $border;
        background: $boost;
    }
    #dl-part-exact.-on > .toggle--button {
        color: $success;
        background: $boost;
    }
    #dl-part-summary {
        margin: 1 0;
    }
    #dl-playlist-summary {
        color: $text-muted;
    }
    #dl-tags-hint {
        color: $text-muted;
        margin: 1 0;
    }
    #dl-advanced ActionForm, #dl-tags ActionForm {
        height: auto;
        padding: 0;
        margin-bottom: 1;
    }
    #dl-actions {
        margin-top: 1;
    }
    #btn-download {
        width: 1fr;
        text-style: bold;
    }
    #dl-status {
        margin-bottom: 1;
    }
    #dl-tabs {
        height: auto;
    }
    #dl-jobs-empty, #dl-history-empty {
        padding: 1 0;
    }
    #dl-jobs {
        height: auto;
    }
    #dl-history-filter {
        width: 1fr;
    }
    #dl-history-page {
        width: auto;
        min-width: 14;
        padding: 1 1 0 1;
        text-align: center;
    }
    #dl-history-actions, #dl-tool-buttons {
        margin: 1 0;
    }
    #dl-stats {
        margin-top: 1;
    }
    #dl-fix-row {
        margin-top: 1;
    }
    #dl-fix-status {
        width: 1fr;
        padding-top: 1;
    }
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._action = get_action(GRAB_ACTION_ID)
        prefs = load_prefs()
        self._format = prefs.get(FORMAT_PREF) or settings.GRAB_DEFAULT_TYPE
        self._video_choices: list[QualityChoice] = list(VIDEO_CHOICES)
        self._audio_choices: list[QualityChoice] = list(AUDIO_CHOICES)
        # The pick per format, by its grab values, so it survives a new list.
        self._chosen: dict[str, dict[str, Any]] = {
            "video": self._default_video_values(),
            "audio": AUDIO_CHOICES[1].values,
        }
        self._media: Any = None  # the checked MediaInfo, if any
        self._checked_text = ""  # the link box text that _media belongs to
        self._check_timer: Optional[Timer] = None
        self._spin_timer: Optional[Timer] = None
        self._spin_frame = 0
        self._checking_text: Optional[str] = None  # the link box text being checked
        self._part = False  # Only part is picked in the PART card
        self._check_started = 0.0
        self._jobs: dict[int, DownloadJob] = {}
        self._last_running = 0
        self._next_job_id = 1
        self._slots = threading.BoundedSemaphore(settings.GRAB_MAX_CONCURRENT)
        self._history: list[dict[str, Any]] = []
        self._history_shown: list[dict[str, Any]] = []
        self._history_page = 0
        self._history_width = 0
        self._fix_checked = False

    # --- layout ---------------------------------------------------------

    def compose(self) -> ComposeResult:
        with Horizontal(id="dl-header"):
            yield Static(self._brand(), id="dl-title")

        with Vertical(id="dl-link-card", classes="card"):
            with Horizontal(id="dl-link-row"):
                yield ClearableInput(
                    placeholder="Paste a YouTube link, or several (Ctrl+V)",
                    id="dl-url",
                )
                yield Button("Check", id="btn-check")
            with Horizontal(id="dl-folder-row"):
                yield Label("Save to", classes="field-name")
                yield ClearableInput(value=str(download_folder()), id="dl-output")
                yield Button("Change...", id="btn-browse-output")
            yield Static("", id="dl-duplicate")

        with Grid(id="dl-main"):
            with Vertical(id="dl-left"):
                with Vertical(id="dl-preview", classes="card"):
                    yield Static(
                        "Paste a link and Max checks it for you.",
                        id="dl-preview-title",
                    )
                    yield Static(
                        "Channel, length, views, sizes and subtitles show here. "
                        "You can also download right away.",
                        id="dl-preview-meta",
                    )
                    yield SelectionList[int](id="dl-playlist")
                    with Horizontal(id="dl-playlist-actions"):
                        yield Button("Select all", id="btn-pl-all")
                        yield Button("Select none", id="btn-pl-none")
                        yield ClearableInput(
                            placeholder="Items: 10 or 5-20",
                            id="dl-pl-items",
                            tooltip=ITEMS_HELP,
                        )
                    yield Static("", id="dl-playlist-summary")
                with Vertical(id="dl-part", classes="card"):
                    with Horizontal(id="dl-part-mode", classes="segmented"):
                        yield Button("Whole video", id="part-whole")
                        yield Button("Only part", id="part-only")
                    with Horizontal(id="dl-part-times"):
                        with Vertical(classes="part-field"):
                            yield Label("FROM", classes="field-caption")
                            yield ClearableInput(
                                placeholder="0:00",
                                id="dl-part-start",
                                restrict=r"[0-9:.]*",
                                tooltip="Where the part starts: 90, 1:30 or 1:02:03.",
                            )
                        with Vertical(classes="part-field"):
                            yield Label("TO", classes="field-caption")
                            yield ClearableInput(
                                placeholder="the end",
                                id="dl-part-end",
                                restrict=r"[0-9:.]*",
                                tooltip="Where the part ends. Empty: the end.",
                            )
                        yield Checkbox(
                            "Exact cuts",
                            id="dl-part-exact",
                            tooltip="Start on the second. Re-encodes the part, so "
                            "it's slower. Off: from the keyframe before, a second "
                            "or two early.",
                        )
                    yield Static(PART_WHOLE_HINT, id="dl-part-summary")
                with Vertical(id="dl-tags", classes="card"):
                    yield Static(TAGS_HINT, id="dl-tags-hint")
                    yield ActionForm(self._action, include=TAG_FIELDS, compact=True)

            with Vertical(id="dl-right"):
                with Vertical(id="dl-output-card", classes="card"):
                    yield Label("FORMAT", classes="field-caption")
                    with Horizontal(id="dl-format-row", classes="segmented"):
                        yield Button("Video", id="fmt-video")
                        yield Button("Audio (MP3)", id="fmt-audio")
                    yield Label("QUALITY", classes="field-caption")
                    yield Grid(id="dl-quality")
                    with Horizontal(id="dl-actions"):
                        yield Button("⬇ Download", id="btn-download", variant="success")
                        yield Button("Queue for later", id="btn-queue")
                    yield Static("", id="dl-status")
                with Vertical(id="dl-advanced", classes="card"):
                    yield ActionForm(
                        self._action, include=ADVANCED_FIELDS, compact=True
                    )
                    with Horizontal(id="dl-page-options"):
                        yield Checkbox(
                            "Whole playlist",
                            value=not settings.GRAB_STRIP_PLAYLIST,
                            id="dl-whole-playlist",
                            tooltip="A link to a video inside a playlist gets "
                            "the whole playlist, with its items to tick. "
                            "Off: only that video.",
                        )
                        yield Checkbox(
                            "Tags",
                            id="dl-tags-toggle",
                            tooltip="Set the artist, album and folders for "
                            "videos too. Audio always shows them.",
                        )

        with Vertical(id="dl-transfers", classes="card"):
            with TabbedContent(id="dl-tabs"):
                with TabPane("Downloads", id="tab-active"):
                    yield Static(
                        "No downloads yet. Paste a link above to start.",
                        id="dl-jobs-empty",
                    )
                    yield Vertical(id="dl-jobs")
                    with Horizontal(id="dl-jobs-bar"):
                        yield Button("Clear finished", id="btn-clear-finished")
                with TabPane("History", id="tab-history"):
                    with Horizontal(id="dl-history-bar"):
                        yield ClearableInput(
                            placeholder="Filter by title or site",
                            id="dl-history-filter",
                        )
                        yield Button("< Prev", id="btn-history-prev")
                        yield Static("", id="dl-history-page")
                        yield Button("Next >", id="btn-history-next")
                    yield DataTable(id="download-history-table", cursor_type="row")
                    yield Static("", id="dl-history-empty")
                    with Horizontal(id="dl-history-actions"):
                        yield Button("Download again", id="btn-history-again")
                        yield Button("Open folder", id="btn-history-open")
                        yield Button("Copy link", id="btn-history-copy")
                        yield Button(
                            "Clear history", id="btn-clear-history", variant="error"
                        )

        with Vertical(id="dl-tools", classes="card"):
            yield Static("", id="dl-stats")
            with Horizontal(id="dl-fix-row"):
                yield Static("", id="dl-fix-status")
                yield Button("Install fix", id="btn-youtube-fix")
            with Horizontal(id="dl-tool-buttons"):
                yield Button("Open download folder", id="btn-open-downloads")
                yield Button("Queue", id="btn-goto-queue")
                yield Button("Download settings", id="btn-goto-config")

    @staticmethod
    def _brand() -> Content:
        at_once = settings.GRAB_MAX_CONCURRENT
        return Content.assemble(
            HEADER_MARK,
            ("DOWNLOAD", "bold $primary"),
            (" // MEDIA GRABBER\n", "bold"),
            (
                f"YouTube and many other sites  ·  up to {at_once} at once"
                "  ·  J shows queued jobs",
                "$text-muted",
            ),
        )

    async def on_mount(self) -> None:
        self.query_one("#dl-link-card").border_title = "LINK"
        self.query_one("#dl-preview").border_title = "PREVIEW"
        self.query_one("#dl-output-card").border_title = "OUTPUT"
        self.query_one("#dl-advanced").border_title = "OPTIONS"
        self.query_one("#dl-part").border_title = "PART"
        self._set_part(False)
        self.query_one("#dl-tags").border_title = "TAGS"
        self._restore_tag_choices()
        self._sync_tags_card()
        self.query_one("#dl-transfers").border_title = "TRANSFERS"
        self.query_one("#dl-tools").border_title = "TOOLS"
        self.query_one("#dl-duplicate").display = False
        self.query_one("#dl-jobs-bar").display = False
        self._show_fix_status(None)
        self._sync_format_buttons()
        self._show_playlist(False)
        await self._render_choices()
        self._load_history()

    def on_show(self) -> None:
        self.query_one("#dl-url", Input).focus()
        if not self._fix_checked:
            self._fix_checked = True
            self.run_worker(self._check_youtube_fix, thread=True, group="youtube-fix")

    def on_resize(self, event: Resize) -> None:
        if event.size.width != self._history_width:
            self._history_width = event.size.width
            self._show_history()

    # --- mode and format --------------------------------------------------

    def _sync_format_buttons(self) -> None:
        self.query_one("#fmt-video").set_class(self._format == "video", "-selected")
        self.query_one("#fmt-audio").set_class(self._format == "audio", "-selected")

    @on(Button.Pressed, "#fmt-video, #fmt-audio")
    async def _on_format(self, event: Button.Pressed) -> None:
        self._format = "audio" if event.button.id == "fmt-audio" else "video"
        save_pref(FORMAT_PREF, self._format)
        self._sync_format_buttons()
        self._sync_tags_card()
        await self._render_choices()

    # --- quality chips ----------------------------------------------------

    def _choices(self) -> list[QualityChoice]:
        return self._audio_choices if self._format == "audio" else self._video_choices

    @staticmethod
    def _default_video_values() -> dict[str, Any]:
        last = DownloadHistory().get_last_settings()
        return {"quality": last.get("quality") or settings.GRAB_QUALITY}

    def _chosen_index(self) -> int:
        choices = self._choices()
        for index, choice in enumerate(choices):
            if choice.values == self._chosen[self._format]:
                return index
        return 0

    async def _render_choices(self) -> None:
        grid = self.query_one("#dl-quality", Grid)
        await grid.remove_children()
        choices = self._choices()
        chosen = self._chosen_index()
        self._chosen[self._format] = choices[chosen].values
        await grid.mount_all(
            Button(
                choice.label,
                id=f"chip-{index}",
                classes="chip -selected" if index == chosen else "chip",
            )
            for index, choice in enumerate(choices)
        )
        self._sync_part()  # the part's size follows the quality

    @on(Button.Pressed, ".chip")
    def _on_chip(self, event: Button.Pressed) -> None:
        index = int((event.button.id or "chip-0").split("-")[1])
        self._chosen[self._format] = self._choices()[index].values
        for chip in self.query(".chip"):
            chip.set_class(chip.id == event.button.id, "-selected")
        self._sync_part()

    def _chosen_choice(self) -> QualityChoice:
        return self._choices()[self._chosen_index()]

    def _set_choices_for(self, media: Any) -> None:
        """New chips for a checked link: its real heights and MP3 sizes."""
        if media is None or media.is_playlist:
            self._video_choices = list(VIDEO_CHOICES)
        else:
            self._video_choices = video_choices_for(media)
        self._audio_choices = audio_choices_for(media)
        self.call_later(self._render_choices)

    # --- link and preview -------------------------------------------------

    def _links(self) -> list[str]:
        text = self.query_one("#dl-url", Input).value
        return LINK_PATTERN.findall(text) or ([text.strip()] if text.strip() else [])

    @on(Input.Changed, "#dl-url")
    def _on_url_changed(self, event: Input.Changed) -> None:
        links = self._links()
        existing = (
            DownloadHistory().is_already_downloaded(links[0])
            if len(links) == 1
            else None
        )
        warning = self.query_one("#dl-duplicate", Static)
        warning.display = existing is not None
        if existing:
            warning.update(
                markup(
                    "[$warning]You downloaded this before:[/$warning] $title",
                    title=existing.get("title") or links[0],
                )
            )
        if self._check_timer is not None:
            self._check_timer.stop()
        if links and LINK_PATTERN.match(links[0]) and event.value != self._checked_text:
            self._check_timer = self.set_timer(AUTO_CHECK_SECONDS, self._check)
        self._sync_download_label()

    @on(Input.Submitted, "#dl-url")
    def _on_url_submitted(self) -> None:
        """Enter checks the link; Enter again on a checked link downloads it."""
        text = self.query_one("#dl-url", Input).value
        if self._media is not None and text == self._checked_text:
            self._on_download()
        else:
            self._check()

    @on(Button.Pressed, "#btn-check")
    def _check(self) -> None:
        if self._check_timer is not None:
            self._check_timer.stop()
        text = self.query_one("#dl-url", Input).value
        links = self._links()
        if not links:
            self._set_status(
                Content.from_markup("[$warning]Paste a link first.[/$warning]")
            )
            return
        self._checked_text = text
        if len(links) > 1:
            self._show_many(links)
            return
        self._start_checking(text)
        url = self._link_to_get(links[0])
        self.run_worker(
            lambda: self._probe(url, text), thread=True, exclusive=True, group="probe"
        )

    def _probe(self, url: str, text: str) -> None:
        from max_cli.core.operations import grab

        try:
            media = grab.probe(url)
        except Exception as e:
            self.app.call_from_thread(self._show_probe_error, str(e), text)
            return
        self.app.call_from_thread(self._show_media, media, text)

    @property
    def is_checking(self) -> bool:
        return self._checking_text is not None

    def _start_checking(self, text: str) -> None:
        """Lock Check and show a spinner until the site answers."""
        self._checking_text = text
        self._check_started = time.monotonic()
        self._spin_frame = 0
        button = self.query_one("#btn-check", Button)
        button.disabled = True
        button.label = "Checking"  # "Checking..." didn't fit the button
        self._set_preview(self._checking_line(), "")
        if self._spin_timer is None:
            self._spin_timer = self.set_interval(SPINNER_SECONDS, self._spin)
        else:
            self._spin_timer.resume()

    def _checking_line(self) -> Content:
        seconds = int(time.monotonic() - self._check_started)
        parts: list[tuple[str, str]] = [
            (
                f"{SPINNER_FRAMES[self._spin_frame % len(SPINNER_FRAMES)]} ",
                "bold $accent",
            ),
            ("Checking the link", "bold $primary"),
            (f"  {seconds}s", "$text-muted"),
        ]
        if seconds >= SLOW_CHECK_SECONDS:
            parts.append(
                ("  ·  YouTube is often slow on the first check", "$text-muted")
            )
        return Content.assemble(*parts)

    def _spin(self) -> None:
        self._spin_frame += 1
        # One line that changes often: no page layout (smoothness rule 3).
        self.query_one("#dl-preview-title", Static).update(
            self._checking_line(), layout=False
        )

    def _stop_checking(self, text: str) -> bool:
        """End the check for `text`. False when a newer check replaced it."""
        if text != self._checking_text:
            return False
        self._checking_text = None
        if self._spin_timer is not None:
            self._spin_timer.pause()
        button = self.query_one("#btn-check", Button)
        button.disabled = False
        button.label = "Check"
        return True

    def _set_preview(self, title: "str | Content", meta: "str | Content") -> None:
        self.query_one("#dl-preview-title", Static).update(title)
        self.query_one("#dl-preview-meta", Static).update(meta)

    def _show_probe_error(self, error: str, text: str) -> None:
        if not self._stop_checking(text):
            return  # a newer check is running
        self._media = None
        self._set_preview(
            Content.from_markup("[$error]Couldn't read this link.[/$error]"),
            Content(error),
        )

    def _show_many(self, links: list[str]) -> None:
        self._media = None
        self._show_playlist(False)
        self._set_choices_for(None)
        shown = "\n".join(links[:PREVIEW_LINK_LIMIT])
        more = "\n..." if len(links) > PREVIEW_LINK_LIMIT else ""
        self._set_preview(f"{len(links)} links", Content(shown + more))

    def _show_media(self, media: Any, text: str) -> None:
        if not self._stop_checking(text):
            return  # a newer check is running
        if self.query_one("#dl-url", Input).value != text:
            return  # the link changed while we were checking
        self._media = media
        if media.is_playlist:
            self._fill_playlist(media)
        else:
            self._show_playlist(False)
        self._set_choices_for(media)
        self._set_preview(Content(media.title), media_facts(media))
        self._show_tags_hint(media)
        self._prepare_part(media, text)

    # --- part of a video ------------------------------------------------

    def _media_seconds(self) -> Optional[float]:
        """The checked video's length; None for a playlist or no check."""
        media = self._media
        if media is None or media.is_playlist or not media.duration:
            return None
        return float(media.duration)

    def _set_part(self, on: bool) -> None:
        self._part = on
        self.query_one("#part-whole").set_class(not on, "-selected")
        self.query_one("#part-only").set_class(on, "-selected")
        self.query_one("#dl-part-times").display = on
        self._sync_part()

    @on(Button.Pressed, "#part-whole, #part-only")
    def _on_part_mode(self, event: Button.Pressed) -> None:
        self._set_part(event.button.id == "part-only")
        if self._part:
            self.query_one("#dl-part-start", Input).focus()

    @on(Input.Changed, "#dl-part-start, #dl-part-end")
    @on(Checkbox.Changed, "#dl-part-exact")
    def _on_part_changed(self) -> None:
        self._sync_part()

    @on(Input.Submitted, "#dl-part-start")
    def _on_part_start_submitted(self) -> None:
        self.query_one("#dl-part-end", Input).focus()

    def _part_check(self) -> PartCheck:
        return check_part(
            self.query_one("#dl-part-start", Input).value,
            self.query_one("#dl-part-end", Input).value,
            self._media_seconds(),
            self._chosen_choice().size_bytes,
        )

    def _sync_part(self) -> None:
        """The PART card's summary line and title, and the Download button."""
        card = self.query_one("#dl-part")
        summary = self.query_one("#dl-part-summary", Static)
        if not self._part:
            link_start = self.query_one("#dl-part-start", Input).value
            summary.update(
                Content.assemble(
                    ("The link starts at ", "$text-muted"),
                    (link_start, "bold $primary"),
                    (": pick Only part to download from there.", "$text-muted"),
                )
                if link_start
                else Content.styled(PART_WHOLE_HINT, "$text-muted")
            )
            card.border_subtitle = ""
        else:
            check = self._part_check()
            message = check.message
            if check.ok and self.query_one("#dl-part-exact", Checkbox).value:
                message = Content.assemble(
                    message, (f"{SEPARATOR}exact cuts, slower", "$text-muted")
                )
            summary.update(message)
            card.border_subtitle = check.label if check.ok else ""
        self._sync_download_label()

    def _prepare_part(self, media: Any, text: str) -> None:
        """After a check: the video's length as To's hint, and From from the
        link's own start time (t=1m30s) when From is empty."""
        seconds = self._media_seconds()
        if seconds:
            from max_cli.core.engines.download_section import clock

            self.query_one("#dl-part-end", Input).placeholder = clock(seconds)
        start = self.query_one("#dl-part-start", Input)
        link_start = start_from_link(text.strip())
        if link_start and not start.value:
            start.value = link_start
        self._sync_part()

    def _part_values(self) -> dict[str, Any]:
        """grab.download's start, end and exact_cuts; none for the whole video."""
        if not self._part:
            return {}
        return {
            "start": self.query_one("#dl-part-start", Input).value.strip() or None,
            "end": self.query_one("#dl-part-end", Input).value.strip() or None,
            "exact_cuts": self.query_one("#dl-part-exact", Checkbox).value,
        }

    # --- playlist ---------------------------------------------------------

    def _whole_playlist(self) -> bool:
        return self.query_one("#dl-whole-playlist", Checkbox).value

    def _link_to_get(self, url: str) -> str:
        """`url`, or only its video when it names a video inside a playlist
        and Whole playlist is off."""
        from max_cli.core.engines.network_engine import strip_playlist_params

        return url if self._whole_playlist() else strip_playlist_params(url)

    @on(Checkbox.Changed, "#dl-whole-playlist")
    def _on_whole_playlist(self) -> None:
        """Check again: the preview shows the video or the playlist."""
        links = self._links()
        if self._media is not None and len(links) == 1:
            from max_cli.core.engines.network_engine import strip_playlist_params

            if strip_playlist_params(links[0]) != links[0]:
                self._check()

    def _show_playlist(self, visible: bool) -> None:
        self.query_one("#dl-playlist").display = visible
        self.query_one("#dl-playlist-actions").display = visible
        self.query_one("#dl-playlist-summary").display = visible
        if not visible:
            self.query_one("#dl-pl-items", Input).value = ""

    def _fill_playlist(self, media: Any) -> None:
        playlist = self.query_one("#dl-playlist", SelectionList)
        playlist.clear_options()
        playlist.add_options(
            (
                Content(
                    f"{entry.index:>3}.  {entry.title}  {_duration(entry.duration)}"
                ),
                entry.index,
                True,
            )
            for entry in media.entries
        )
        self._show_playlist(True)
        self._show_playlist_summary()

    @on(Button.Pressed, "#btn-pl-all")
    def _on_select_all(self) -> None:
        self.query_one("#dl-playlist", SelectionList).select_all()

    @on(Button.Pressed, "#btn-pl-none")
    def _on_select_none(self) -> None:
        self.query_one("#dl-playlist", SelectionList).deselect_all()

    @on(Input.Submitted, "#dl-pl-items")
    def _on_items(self) -> None:
        if self._media is None or not self._media.is_playlist:
            return
        box = self.query_one("#dl-pl-items", Input)
        chosen = items_to_tick(box.value, len(self._media.entries))
        if chosen is None:
            self._set_status(Content.styled(f"Items: {ITEMS_HELP}.", "$warning"))
            return
        playlist = self.query_one("#dl-playlist", SelectionList)
        playlist.deselect_all()
        for index in sorted(chosen):
            playlist.select(index)
        self._set_status("")

    @on(SelectionList.SelectedChanged, "#dl-playlist")
    def _on_playlist_changed(self) -> None:
        self._sync_download_label()
        self._show_playlist_summary()

    def _show_playlist_summary(self) -> None:
        """How many items are ticked, and how long they last together."""
        if self._media is None or not self._media.is_playlist:
            return
        ticked = set(self.query_one("#dl-playlist", SelectionList).selected)
        seconds = sum(
            entry.duration or 0
            for entry in self._media.entries
            if entry.index in ticked
        )
        length = _duration(seconds)
        self.query_one("#dl-playlist-summary", Static).update(
            f"{len(ticked)} of {len(self._media.entries)} ticked"
            + (f"{SEPARATOR}{length}" if length else "")
        )

    # --- download ---------------------------------------------------------

    def _selected_items(self) -> Optional[list[int]]:
        if self._media is None or not self._media.is_playlist:
            return None
        return list(self.query_one("#dl-playlist", SelectionList).selected)

    def _sync_download_label(self) -> None:
        choice = self._chosen_choice()
        if self._format == "audio":
            what = f"MP3 {choice.kbps} kbps" if choice.kbps else "MP3"
        else:
            what = choice.name
        size_bytes = choice.size_bytes
        part = ""
        if self._part:
            check = self._part_check()
            if check.ok:
                part = f" · {check.label}"
                size_bytes = (
                    int(size_bytes * check.fraction)
                    if size_bytes and check.fraction is not None
                    else None
                )
        size = short_size(size_bytes) if size_bytes else ""
        # A part names itself instead of the quality, which its chip shows:
        # the button has room for one short line.
        label = (f"⬇ {part.lstrip(' ·')}" if part else f"⬇ Download {what}") + (
            f" · {size}" if size else ""
        )
        selected = self._selected_items()
        if selected is not None:
            total = len(self._media.entries)
            label = f"⬇ Download {len(selected)} of {total} items · {what}{part}"
        elif len(self._links()) > 1:
            label = f"⬇ Download {len(self._links())} links · {what}{part}"
        self.query_one("#btn-download", Button).label = label

    def _values_for(self, url: str) -> dict[str, Any]:
        whole = self._whole_playlist()
        values: dict[str, Any] = {
            "url": url,
            "media_type": self._format,
            "no_playlist": not whole,
            "strip_playlist": not whole,
        }
        output = self._typed_folder()
        if output:
            values["output"] = output
        values.update(self._chosen_choice().values)
        values.update(self._part_values())
        selected = self._selected_items()
        if selected is not None:
            items = playlist_items(selected, len(self._media.entries))
            if items:
                values["playlist_items"] = items
        forms = [self.query_one("#dl-advanced ActionForm", ActionForm)]
        if self.query_one("#dl-tags").display:
            forms.append(self._tags_form())
        for form in forms:
            for name, value in form.values().items():
                if value not in (None, ""):
                    values[name] = value
        return values

    # --- tags -------------------------------------------------------------

    def _sync_tags_card(self) -> None:
        """Tags show for audio. For video, the Tags box shows them."""
        toggle = self.query_one("#dl-tags-toggle", Checkbox)
        toggle.display = self._format == "video"
        self.query_one("#dl-tags").display = self._format == "audio" or toggle.value

    @on(Checkbox.Changed, "#dl-tags-toggle")
    def _on_tags_toggle(self) -> None:
        self._sync_tags_card()

    def _tags_form(self) -> ActionForm:
        return self.query_one("#dl-tags ActionForm", ActionForm)

    def _restore_tag_choices(self) -> None:
        saved = load_prefs().get(TAGS_PREF)
        if not isinstance(saved, dict):
            return
        form = self._tags_form()
        for name in REMEMBERED_TAG_FIELDS:
            if name in saved:
                form.set_value(name, saved[name])

    def _remember_tag_choices(self) -> None:
        chosen = self._tags_form().values()
        save_pref(TAGS_PREF, {name: chosen[name] for name in REMEMBERED_TAG_FIELDS})

    def _show_tags_hint(self, media: Any) -> None:
        """Say what a checked playlist gives the files when the fields are empty."""
        hint = self.query_one("#dl-tags-hint", Static)
        if media is None or not media.is_playlist:
            hint.update(TAGS_HINT)
            return
        hint.update(
            Content.assemble(
                ("Empty album: ", "$text-muted"),
                (media.title, "bold $primary"),
                (f"{SEPARATOR}tracks numbered 1-{len(media.entries)}", "$text-muted"),
            )
        )

    def _set_status(self, text: "str | Content") -> None:
        self.query_one("#dl-status", Static).update(text)

    def _validated(self) -> Optional[list[dict[str, Any]]]:
        from max_cli.common.exceptions import MaxError
        from max_cli.core.catalog.runner import coerce_args

        links = self._links()
        if not links:
            self._set_status(
                Content.from_markup("[$warning]Paste a link first.[/$warning]")
            )
            return None
        if self._selected_items() == []:
            self._set_status(
                Content.from_markup(
                    "[$warning]Tick at least one playlist item.[/$warning]"
                )
            )
            return None
        if self._part:
            check = self._part_check()
            if not check.ok:
                self._set_status(Content.assemble(("Part: ", "$error"), check.message))
                self.query_one("#dl-part-start", Input).focus()
                return None
        all_values = [self._values_for(url) for url in links]
        try:
            for values in all_values:
                coerce_args(self._action, values)
        except MaxError as e:
            self._set_status(markup("[$error]$error[/$error]", error=e))
            return None
        return all_values

    # press() does nothing while the button is off.
    def action_run_form(self) -> None:
        self.query_one("#btn-download", Button).press()

    def action_queue_form(self) -> None:
        self.query_one("#btn-queue", Button).press()

    def action_browse(self) -> None:
        self._on_browse()

    def action_open_folder(self) -> None:
        self._on_open_downloads()

    @on(Button.Pressed, "#btn-download")
    def _on_download(self) -> None:
        all_values = self._validated()
        if all_values is None:
            return
        folder = self._typed_folder()
        if folder:
            save_pref(DOWNLOAD_FOLDER_PREF, folder)
        self._remember_tag_choices()
        for values in all_values:
            self._start_job(values)
        self.query_one("#dl-tabs", TabbedContent).active = "tab-active"
        self._set_status("")
        self._reset_link()

    @on(Button.Pressed, "#btn-queue")
    def _on_queue(self) -> None:
        from max_cli.common.exceptions import MaxError
        from max_cli.core.catalog.runner import enqueue_action

        all_values = self._validated()
        if all_values is None:
            return
        self._remember_tag_choices()
        for values in all_values:
            try:
                enqueue_action(
                    self._action, values, title=self._title_for(values["url"])
                )
            except MaxError as e:
                self._set_status(
                    Content.from_markup("[$error]$why[/$error]", why=str(e))
                )
                self.notify(str(e), severity="error")
                return
        self._set_status(
            Content.from_markup(
                f"[$success]Added {len(all_values)} to the queue.[/$success] "
                "They start one after another; J shows them."
            )
        )
        self.post_message(JobsDrawer.Show())
        self._reset_link()

    def _reset_link(self) -> None:
        if self._checking_text is not None:
            self._stop_checking(self._checking_text)
        self._media = None
        self._checked_text = ""
        self.query_one("#dl-url", Input).value = ""
        self._show_playlist(False)
        self._show_tags_hint(None)
        self._set_preview("Paste another link, or several.", "")
        self.query_one("#dl-part-start", Input).value = ""
        self.query_one("#dl-part-end", Input).value = ""
        self.query_one("#dl-part-end", Input).placeholder = "the end"
        self._set_part(False)

    def _title_for(self, url: str) -> str:
        from max_cli.core.operations import grab

        return grab._cached_title(url) or url

    def _start_job(self, values: dict[str, Any]) -> DownloadJob:
        job = DownloadJob(
            job_id=self._next_job_id,
            url=values["url"],
            values=values,
            title=self._title_for(values["url"]),
        )
        self._next_job_id += 1
        self._jobs[job.job_id] = job
        self.query_one("#dl-jobs-empty").display = False
        self.query_one("#dl-jobs", Vertical).mount(DownloadRow(job))
        self._sync_tab_counts()
        self.run_worker(lambda: self._run_job(job), thread=True, group="downloads")
        return job

    def _row(self, job: DownloadJob) -> DownloadRow:
        return self.query_one(f"#job-{job.job_id}", DownloadRow)

    def _row_call(self, job: DownloadJob, method: str, *args: Any) -> None:
        """Update a job's row. Workers call this through call_from_thread."""
        getattr(self._row(job), method)(*args)
        if method in STATE_CHANGES:
            self._sync_tab_counts()

    def _run_job(self, job: DownloadJob) -> None:
        """Runs in a thread worker: wait for a slot, download, report back."""
        from max_cli.common.exceptions import OperationCancelled
        from max_cli.core.catalog.activity import record
        from max_cli.core.catalog.runner import run_action

        while not self._slots.acquire(timeout=SLOT_POLL_SECONDS):
            if job.cancel.is_set():
                self.app.call_from_thread(self._row_call, job, "set_cancelled")
                return
        try:
            if job.cancel.is_set():
                self.app.call_from_thread(self._row_call, job, "set_cancelled")
                return
            self.app.call_from_thread(self._row_call, job, "set_started")
            last_update = 0.0

            def on_progress(status: dict[str, Any]) -> None:
                nonlocal last_update
                title = (status.get("info_dict") or {}).get("title")
                if title and title != job.title:
                    self.app.call_from_thread(self._row_call, job, "set_title", title)
                if status.get("status") != "downloading":
                    return
                now = time.monotonic()
                if now - last_update < PROGRESS_REFRESH_SECONDS:
                    return
                last_update = now
                total = (
                    status.get("total_bytes") or status.get("total_bytes_estimate") or 0
                )
                done = status.get("downloaded_bytes", 0)
                self.app.call_from_thread(
                    self._row_call,
                    job,
                    "set_progress",
                    done / total * 100 if total else 0.0,
                    float(status.get("speed") or 0),
                    int(status.get("eta") or 0),
                )

            started = time.monotonic()
            try:
                result = run_action(
                    self._action,
                    job.values,
                    should_cancel=job.cancel.is_set,
                    progress_hook=on_progress,
                )
            except OperationCancelled:
                self.app.call_from_thread(self._row_call, job, "set_cancelled")
            except Exception as e:
                record(
                    self._action,
                    job.values,
                    error=str(e),
                    seconds=time.monotonic() - started,
                )
                self.app.call_from_thread(self._row_call, job, "set_failed", str(e))
            else:
                record(
                    self._action,
                    job.values,
                    result,
                    seconds=time.monotonic() - started,
                )
                if result.output_files:
                    job.output_folder = result.output_files[0].parent
                self.app.call_from_thread(
                    self._row_call,
                    job,
                    "set_done",
                    result.message,
                    int(result.details.get("size_bytes") or 0),
                )
        finally:
            self._slots.release()
            self.app.call_from_thread(self._load_history)

    def _sync_tab_counts(self) -> None:
        running = sum(not job.finished for job in self._jobs.values())
        finished = len(self._jobs) - running
        tabs = self.query_one("#dl-tabs", TabbedContent)
        labels = {
            "tab-active": f"Downloads ({running} running)" if running else "Downloads",
            "tab-history": f"History ({len(self._history)})",
        }
        if running != self._last_running:
            self._last_running = running
            self.post_message(self.RunningChanged(running))
        self.query_one("#dl-jobs-bar").display = finished > 0
        for tab_id, text in labels.items():
            tab = tabs.get_tab(tab_id)
            # Setting a label, even to the same text, restarts the tab
            # underline animation: a repaint every frame for 0.3 s.
            if str(tab.label) != text:
                tab.label = text

    @on(Button.Pressed)
    def _on_row_button(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        kind, _, number = button_id.partition("-")
        if kind not in ("cancel", "retry", "open") or not number.isdigit():
            return
        job = self._jobs.get(int(number))
        if job is None:
            return
        event.stop()
        if kind == "cancel":
            job.cancel.set()
            event.button.disabled = True
            event.button.label = "Cancelling..."
        elif kind == "retry":
            self._row(job).remove()
            del self._jobs[job.job_id]
            self._start_job(dict(job.values))
        elif kind == "open":
            self._open_folder(job.output_folder or job.values.get("output"))

    @on(Button.Pressed, "#btn-clear-finished")
    def _on_clear_finished(self) -> None:
        for job in [job for job in self._jobs.values() if job.finished]:
            self._row(job).remove()
            del self._jobs[job.job_id]
        self.query_one("#dl-jobs-empty").display = not self._jobs
        self._sync_tab_counts()

    @staticmethod
    def _open_folder(folder: Any) -> None:
        from max_cli.common.utils import open_in_file_manager

        open_in_file_manager(typed_path(str(folder)) if folder else download_folder())

    # --- folder -----------------------------------------------------------

    def _typed_folder(self) -> str:
        """The Save to folder, without the quotes a pasted path can have."""
        return unquoted(self.query_one("#dl-output", Input).value)

    @on(Button.Pressed, "#btn-browse-output")
    def _on_browse(self) -> None:
        from max_cli.interface.tui.widgets.path_picker import PathPicker, PickMode

        folder_input = self.query_one("#dl-output", Input)
        typed = self._typed_folder()
        start = typed_path(typed) if typed else None

        def _picked(path: Optional[Path]) -> None:
            if path is not None:
                folder_input.value = str(path)

        self.app.push_screen(PathPicker(start, PickMode.FOLDER), _picked)

    # --- history ----------------------------------------------------------

    def _load_history(self) -> None:
        self._history = DownloadHistory().get_recent(limit=HISTORY_LIMIT)
        self._show_history()
        self._show_stats()
        self._sync_tab_counts()

    def _filtered_history(self) -> list[dict[str, Any]]:
        needle = self.query_one("#dl-history-filter", Input).value.strip().casefold()
        if not needle:
            return self._history
        return [
            entry
            for entry in self._history
            if needle in (entry.get("title") or "").casefold()
            or needle in (entry.get("domain") or "").casefold()
            or needle in (entry.get("url") or "").casefold()
        ]

    def _history_title_width(self) -> int:
        fixed = HISTORY_STATE_WIDTH + sum(width for _, width in HISTORY_COLUMNS)
        padding = CELL_PADDING * (len(HISTORY_COLUMNS) + 2)
        available = self.size.width - HISTORY_CHROME_WIDTH - fixed - padding
        return max(HISTORY_MIN_TITLE, available)

    def _show_history(self) -> None:
        """Show one page of history. It runs on load, filter, page and resize,
        never on a timer, so a full refill is fine."""
        entries = self._filtered_history()
        pages = max(1, -(-len(entries) // HISTORY_PAGE_ROWS))
        self._history_page = min(self._history_page, pages - 1)
        start = self._history_page * HISTORY_PAGE_ROWS
        self._history_shown = entries[start : start + HISTORY_PAGE_ROWS]
        title_width = self._history_title_width()
        table = self.query_one("#download-history-table", DataTable)
        empty = self.query_one("#dl-history-empty", Static)
        with self.app.batch_update():
            table.clear(columns=True)
            table.add_column("", width=HISTORY_STATE_WIDTH)
            table.add_column("Title", width=title_width)
            for name, width in HISTORY_COLUMNS:
                table.add_column(name, width=width)
            for entry in self._history_shown:
                ok = entry.get("status") == "completed"
                files = entry.get("output_files") or []
                title = entry.get("title") or (Path(files[0]).name if files else "")
                size = entry.get("file_size") or 0
                table.add_row(
                    Content.styled("✓", "$success")
                    if ok
                    else Content.styled("✗", "$error"),
                    Content(_clip(title, title_width)),
                    history_kind(entry.get("settings") or {}),
                    short_size(size) if size else "-",
                    _clip(
                        (entry.get("domain") or "").removeprefix("www."),
                        HISTORY_COLUMNS[2][1],
                    ),
                    relative_time(entry.get("timestamp", "")),
                )
            table.display = bool(self._history_shown)
            empty.display = not self._history_shown
            if not self._history:
                empty.update("No downloads yet. Finished downloads show up here.")
            elif not entries:
                empty.update("Nothing matches the filter.")
            self.query_one("#dl-history-page", Static).update(
                f"{self._history_page + 1} of {pages}"
            )
            self.query_one("#btn-history-prev", Button).disabled = (
                self._history_page == 0
            )
            self.query_one("#btn-history-next", Button).disabled = (
                self._history_page >= pages - 1
            )
            for button_id in (
                "#btn-history-again",
                "#btn-history-open",
                "#btn-history-copy",
            ):
                self.query_one(button_id, Button).disabled = not self._history_shown

    @on(Input.Changed, "#dl-history-filter")
    def _on_history_filter(self) -> None:
        self._history_page = 0
        self._show_history()

    @on(Button.Pressed, "#btn-history-prev, #btn-history-next")
    def _on_history_page(self, event: Button.Pressed) -> None:
        step = 1 if event.button.id == "btn-history-next" else -1
        self._history_page = max(0, self._history_page + step)
        self._show_history()

    def _selected_history(self) -> Optional[dict[str, Any]]:
        table = self.query_one("#download-history-table", DataTable)
        if not self._history_shown or table.cursor_row < 0:
            return None
        return self._history_shown[min(table.cursor_row, len(self._history_shown) - 1)]

    @on(Button.Pressed, "#btn-history-again")
    @on(DataTable.RowSelected, "#download-history-table")
    def _on_history_again(self) -> None:
        entry = self._selected_history()
        if entry is None:
            return
        self.check_link(entry.get("url", ""))

    def check_link(self, url: str) -> None:
        """Put a link in the box and check it, ready to download again."""
        self.query_one("#dl-url", Input).value = url
        self._check()
        self.query_one("#dl-url", Input).focus()

    @on(Button.Pressed, "#btn-history-open")
    def _on_history_open(self) -> None:
        entry = self._selected_history()
        if entry is None:
            return
        files = entry.get("output_files") or []
        self._open_folder(Path(files[0]).parent if files else entry.get("output_path"))

    @on(Button.Pressed, "#btn-history-copy")
    def _on_history_copy(self) -> None:
        entry = self._selected_history()
        if entry is None:
            return
        self.app.copy_to_clipboard(entry.get("url", ""))
        self.notify("Link copied.")

    @on(Button.Pressed, "#btn-clear-history")
    def _on_clear_history(self) -> None:
        from max_cli.interface.tui.widgets.dialogs import ConfirmDialog

        def _answered(confirmed: Optional[bool]) -> None:
            if not confirmed:
                return
            count = DownloadHistory().clear_history()
            self._load_history()
            self._set_status(f"Cleared {count} history entries.")

        self.app.push_screen(
            ConfirmDialog(
                "Clear the download history? Your files stay where they are."
            ),
            _answered,
        )

    # --- tools ------------------------------------------------------------

    def _show_stats(self) -> None:
        stats = DownloadHistory().get_stats()
        if not stats["total"]:
            text = Content.styled(
                "No downloads yet. Your totals show here.", "$text-muted"
            )
        else:
            text = Content.assemble(
                ("STATS  ", "bold $accent"),
                (f"{stats['total']} downloads", "bold $primary"),
                (SEPARATOR, "$text-muted"),
                (f"{stats['completed']} done", "$success"),
                (SEPARATOR, "$text-muted"),
                (f"{stats['failed']} failed", "$error" if stats["failed"] else ""),
                (SEPARATOR, "$text-muted"),
                (f"{format_size(stats['total_size'])} saved", ""),
                (SEPARATOR, "$text-muted"),
                (
                    f"{stats['unique_domains']} site"
                    + ("" if stats["unique_domains"] == 1 else "s"),
                    "",
                ),
            )
        self.query_one("#dl-stats", Static).update(text)

    def _check_youtube_fix(self) -> None:
        """Runs in a thread: asking yt-dlp about its plugins imports it."""
        from max_cli.core.operations import grab

        try:
            status = grab.youtube_fix_status()
        except (ImportError, AttributeError) as e:
            # The provider registry is a private yt-dlp module; a new yt-dlp
            # can move it. Say so rather than guess.
            show_from_worker(self, self._show_fix_error, str(e))
            return
        show_from_worker(self, self._show_fix_status, status)

    def _show_fix_error(self, error: str) -> None:
        self.query_one("#dl-fix-status", Static).update(
            markup(
                "[bold $accent]YOUTUBE FIX[/bold $accent]  "
                "[$warning]Couldn't check:[/$warning] $error",
                error=error,
            )
        )

    def _show_fix_status(self, status: Any) -> None:
        """`status` is a grab.YoutubeFixStatus, or None while checking."""
        head = ("YOUTUBE FIX  ", "bold $accent")
        button = self.query_one("#btn-youtube-fix", Button)
        if status is None:
            text = Content.assemble(head, ("Checking...", "$text-muted"))
            button.display = False
        elif status.installed:
            text = Content.assemble(
                head,
                ("✓ installed", "bold $success"),
                ("  YouTube's HTTP 403 blocks are handled.", "$text-muted"),
            )
            button.display = False
        elif not status.deno_found:
            text = Content.assemble(
                head,
                ("! needs Deno", "bold $warning"),
                (
                    "  If YouTube fails with HTTP 403: winget install DenoLand.Deno,"
                    " restart max, then install the fix here.",
                    "$text-muted",
                ),
            )
            button.display = False
        else:
            text = Content.assemble(
                head,
                ("! not installed", "bold $warning"),
                (
                    "  Install it if YouTube downloads fail with HTTP 403.",
                    "$text-muted",
                ),
            )
            button.display = True
            button.disabled = False
            button.label = "Install fix"
        self.query_one("#dl-fix-status", Static).update(text)

    @on(Button.Pressed, "#btn-youtube-fix")
    def _on_youtube_fix(self) -> None:
        from max_cli.interface.tui.widgets.dialogs import ConfirmDialog

        def _answered(confirmed: Optional[bool]) -> None:
            if not confirmed:
                return
            button = self.query_one("#btn-youtube-fix", Button)
            button.disabled = True
            button.label = "Installing..."
            self.run_worker(self._install_youtube_fix, thread=True, group="youtube-fix")

        self.app.push_screen(
            ConfirmDialog(
                "Install the YouTube fix? Max runs pip, git and Deno to set up "
                "the bgutil token provider. It takes a few minutes."
            ),
            _answered,
        )

    def _install_youtube_fix(self) -> None:
        from max_cli.common.exceptions import MaxError
        from max_cli.core.operations import grab

        try:
            result = grab.install_youtube_fix()
        except MaxError as e:
            self.app.call_from_thread(self.notify, str(e), severity="error")
        else:
            self.app.call_from_thread(self.notify, result.message)
        self._check_youtube_fix()

    @on(Button.Pressed, "#btn-open-downloads")
    def _on_open_downloads(self) -> None:
        self._open_folder(self._typed_folder())

    @on(Button.Pressed, "#btn-goto-queue, #btn-goto-config")
    def _on_goto(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-goto-queue":
            self.post_message(OpenPage("activity", tab="queue"))
        else:
            self.post_message(OpenPage("settings"))
