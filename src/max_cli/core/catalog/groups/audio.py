"""Catalog entries for `max audio`. `tests/test_catalog_drift.py` checks them against the CLI."""

from max_cli.common import file_kinds
from max_cli.core.catalog.spec import (
    WITH_WEB,
    Action,
    Danger,
    Group,
    Param,
    ParamKind,
)
from max_cli.core.presets import (
    AUDIO_COMPRESS_BITRATES,
    AUDIO_ORGANIZE_PATTERNS,
    DEFAULT_AUDIO_COMPRESS_QUALITY,
    DEFAULT_AUDIO_ORGANIZE_PATTERN,
    DEFAULT_TRANSCRIPT_FORMAT,
    DENOISE_MODES,
    DENOISE_STRENGTHS,
    TRANSCRIPT_FORMATS,
)

OPS = "max_cli.core.operations.audio"
VIDEO_OPS = "max_cli.core.operations.video"


EACH_HINT = "Or several files, a folder, or a pattern such as *.m4a."


def _target(help: str = "Audio file.") -> Param:
    return Param("target", ParamKind.FILE, help)


def _each_target(kinds: tuple[str, ...], help: str = "Audio file.") -> Param:
    """The file param of an action that runs once per file: callers may
    give several files, a folder or a pattern (catalog.batch)."""
    return Param(
        "target", ParamKind.FILE, f"{help} {EACH_HINT}", each=True, kinds=kinds
    )


def _targets(help: str) -> Param:
    return Param("targets", ParamKind.FILE, help, multiple=True)


def _output(
    help: str = "Write to this new file instead of changing the original.",
) -> Param:
    return Param("output", ParamKind.OUTPUT, help, default=None, cli=("-o", "--output"))


def _text(name: str, help: str, *cli: str) -> Param:
    return Param(name, ParamKind.TEXT, help, default=None, cli=cli)


def _shared_tags() -> tuple[Param, ...]:
    """The tags `set` and `batch` both write, in their CLI order."""
    return (
        _text("title", "Song title.", "--title", "-t"),
        _text("artist", "Artist name.", "--artist", "-a"),
        _text("album", "Album name.", "--album", "-b"),
        _text("albumartist", "Album artist name.", "--album-artist"),
        _text("genre", "Genre.", "--genre", "-g"),
        _text("date", "Release date or year (2024 or 2024-05-01).", "--date", "-d"),
    )


GROUP = Group(
    name="audio",
    summary="Read, write and clear audio tags, sort music into folders, compress.",
    actions=(
        Action(
            group="audio",
            surfaces=WITH_WEB,
            name="compress",
            guide=(
                "Use for: making audio files smaller, such as for a phone or an "
                "upload; the result is an MP3. Not for: changing the format without "
                "shrinking (video.audio-convert). How: quality s, m, h or x (64 to "
                "192 kbps); mono halves the size, fine for speech."
            ),
            summary="Shrink an audio file by re-encoding it as a smaller MP3.",
            operation=f"{OPS}:compress",
            params=(
                _each_target((file_kinds.AUDIO,), "Audio file to compress."),
                Param(
                    "output",
                    ParamKind.OUTPUT,
                    "Output file. Default: <name>_compressed.mp3 next to it.",
                    default=None,
                    cli=("-o", "--output"),
                ),
                Param(
                    "quality",
                    ParamKind.CHOICE,
                    "Bitrate: s (64k), m (96k), h (128k), x (192k).",
                    default=DEFAULT_AUDIO_COMPRESS_QUALITY,
                    choices=tuple(AUDIO_COMPRESS_BITRATES),
                    cli=("--quality", "-q"),
                ),
                Param(
                    "mono",
                    ParamKind.BOOL,
                    "Mix down to one channel: about half the size again.",
                    default=False,
                    cli=("--mono", "-m"),
                ),
            ),
            output_name="{stem}_compressed.mp3",
            queueable=True,
        ),
        Action(
            group="audio",
            name="transcribe",
            guide=(
                "Use for: turning speech in an audio or video file into text: a "
                "transcript of a meeting, lecture, podcast or voice note, subtitles "
                "for a video, or a translation or summary of what is said. It sends "
                "the sound to Google Gemini and needs GEMINI_API_KEY. Not for: "
                "questions about a picture (look_at_image). How: format txt for a "
                "transcript, srt for subtitles a player loads next to the video; "
                "prompt adds instructions in the user's words, such as 'translate "
                "to Arabic', 'summarise in 5 points' or how to spell names; model "
                "overrides GEMINI_MODEL."
            ),
            summary="Write a transcript or subtitles of speech with Google Gemini.",
            operation=f"{OPS}:transcribe",
            params=(
                _each_target(
                    (file_kinds.AUDIO, file_kinds.VIDEO), "Audio or video file."
                ),
                Param(
                    "format",
                    ParamKind.CHOICE,
                    "txt for a transcript, srt for subtitles.",
                    default=DEFAULT_TRANSCRIPT_FORMAT,
                    choices=TRANSCRIPT_FORMATS,
                    cli=("--format", "-f"),
                ),
                Param(
                    "prompt",
                    ParamKind.TEXT,
                    "Extra instructions, e.g. 'translate to Arabic' or 'summarise it'.",
                    default=None,
                    cli=("--prompt", "-p"),
                ),
                Param(
                    "model",
                    ParamKind.TEXT,
                    "Gemini model. Default: GEMINI_MODEL, else gemini-flash-latest.",
                    default=None,
                    cli=("--model",),
                    advanced=True,
                ),
                Param(
                    "output",
                    ParamKind.OUTPUT,
                    "Output file. Default: the input's name with .txt or .srt.",
                    default=None,
                    cli=("-o", "--output"),
                ),
            ),
            output_name="{stem}.{format}",
            queueable=True,
        ),
        Action(
            group="audio",
            name="denoise",
            guide=(
                "Use for: hiss, hum or room noise in audio files and recordings. "
                "Not for: video files (video.denoise). How: mode auto, hiss, hum or "
                "speech; strength mild, medium or aggressive."
            ),
            summary="Remove background noise: hiss, hum, fans, room sound.",
            operation=f"{VIDEO_OPS}:denoise",
            params=(
                _each_target((file_kinds.AUDIO,), "Audio file with background noise."),
                Param(
                    "mode",
                    ParamKind.CHOICE,
                    "auto (general), hiss, hum (low rumble), speech (best for voice).",
                    default="auto",
                    choices=DENOISE_MODES,
                    cli=("--mode", "-m"),
                ),
                Param(
                    "strength",
                    ParamKind.CHOICE,
                    "How hard to filter. Only used by auto mode.",
                    default="medium",
                    choices=DENOISE_STRENGTHS,
                    cli=("--strength", "-s"),
                ),
                Param(
                    "output",
                    ParamKind.OUTPUT,
                    "Output file. Default: <name>_denoised next to it.",
                    default=None,
                    cli=("-o", "--output"),
                ),
            ),
            output_name="{stem}_denoised{suffix}",
            queueable=True,
        ),
        Action(
            group="audio",
            surfaces=WITH_WEB,
            name="get",
            guide=(
                "Use for: reading a song's tags (title, artist, album, track "
                "number) and its length, such as before changing them. Changes "
                "nothing."
            ),
            summary="Show a file's tags (title, artist, album ...) and its length and bitrate.",
            operation=f"{OPS}:get",
            params=(
                Param(
                    "target",
                    ParamKind.FILE,
                    "Audio file to read.",
                    kinds=(file_kinds.AUDIO,),
                ),
            ),
            danger=Danger.NONE,
        ),
        Action(
            group="audio",
            name="set",
            guide=(
                "Use for: changing tags on one file: its title, artist, album or "
                "track number. Empty fields stay as they are. Not for: many files "
                "at once (audio.batch)."
            ),
            summary="Write tags into an audio file. Tags you leave empty stay as they are.",
            operation=f"{OPS}:set_tags",
            params=(
                _target("Audio file to tag."),
                *_shared_tags(),
                _text("tracknumber", "Track number (3, or 3/12).", "--track", "-n"),
                _text("discnumber", "Disc number.", "--disc"),
                _text("composer", "Composer.", "--composer"),
                _text("comment", "Comment.", "--comment", "-c"),
                _output(),
            ),
            danger=Danger.OVERWRITES,
        ),
        Action(
            group="audio",
            name="clear",
            guide=(
                "Use for: removing every tag from a file, such as before sharing. "
                "Not for: fixing one tag (audio.set)."
            ),
            summary="Remove every tag from an audio file. The sound stays the same.",
            operation=f"{OPS}:clear",
            params=(
                _each_target((file_kinds.AUDIO,), "Audio file to clear."),
                _output(),
            ),
            danger=Danger.OVERWRITES,
        ),
        Action(
            group="audio",
            name="batch",
            guide=(
                "Use for: the same tags on many files at once (an album, artist, "
                "genre or year), and numbering tracks in order. Not for: renaming "
                "files (files.order) or moving them into folders (audio.organize). "
                "How: start=1 numbers the files 1, 2, 3 in file-name order and "
                "keeps their names (if the names aren't in the right order, say so "
                "first); tracknumber writes one number into every file."
            ),
            summary="Write the same tags into many files, e.g. one album. Can number the tracks.",
            operation=f"{OPS}:batch",
            params=(
                _targets("Audio files, a folder of them, or a pattern such as *.mp3."),
                *_shared_tags(),
                _text(
                    "tracknumber",
                    "One track number for every file. To count up, use --start.",
                    "--track",
                    "-n",
                ),
                Param(
                    "start",
                    ParamKind.INT,
                    "Number the tracks in file order, starting here.",
                    default=None,
                    cli=("--start",),
                ),
                _text("discnumber", "Disc number.", "--disc"),
                _text("composer", "Composer.", "--composer"),
                _text("comment", "Comment.", "--comment", "-c"),
            ),
            danger=Danger.OVERWRITES,
        ),
        Action(
            group="audio",
            name="organize",
            guide=(
                "Use for: moving music into folders by its tags (Artist, Album, "
                "Genre, Artist/Album). Not for: changing tags (audio.batch, "
                "audio.set). How: pattern artist, album, genre, artist-album or "
                "contributing-artists; dry_run shows the moves first."
            ),
            summary="Move audio files into folders by their tags (Artist/Album/Title.mp3).",
            operation=f"{OPS}:organize",
            params=(
                _targets("Audio files, a folder of them, or a pattern such as *.mp3."),
                Param(
                    "output",
                    ParamKind.FOLDER,
                    "Folder to sort into. Default: the files' own folder.",
                    default=None,
                    cli=("-o", "--output"),
                ),
                Param(
                    "pattern",
                    ParamKind.CHOICE,
                    "Folders by: artist, album, genre, artist-album, or "
                    "contributing-artists (album artist, else artist).",
                    default=DEFAULT_AUDIO_ORGANIZE_PATTERN,
                    choices=AUDIO_ORGANIZE_PATTERNS,
                    cli=("--pattern", "-p"),
                ),
                Param(
                    "filter_value",
                    ParamKind.TEXT,
                    "Only move files that would land in this folder, e.g. 'Electronic Gems'.",
                    default="",
                    cli=("--filter", "-f"),
                    advanced=True,
                ),
                Param(
                    "dry_run",
                    ParamKind.BOOL,
                    "Show where each file would go without moving anything.",
                    default=False,
                    cli=("--dry-run",),
                ),
            ),
            danger=Danger.MOVES,
        ),
    ),
)
