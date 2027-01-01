"""Catalog entries for `max images`. `tests/test_catalog_drift.py` checks them against the CLI."""

from pathlib import Path

from max_cli.common import file_kinds
from max_cli.core.catalog.spec import (
    WITH_WEB,
    Action,
    Group,
    Param,
    ParamKind,
    Setting,
)
from max_cli.core.presets import IMAGE_FORMATS, STRIP_IMAGE_METADATA

OPS = "max_cli.core.operations.images"
# The largest side and scale the web page takes: more fills the memory.
MAX_SIDE_PX = 20000
MAX_SCALE_PERCENT = 1000


def _target() -> Param:
    return Param(
        "target",
        ParamKind.FILE,
        "Images, folders of images, or patterns such as *.png. A folder's"
        " results go to <folder>_optimized next to it.",
        default=(Path("."),),
        multiple=True,
        separate=True,
        kinds=(file_kinds.IMAGE,),
    )


def _workers() -> Param:
    return Param(
        "workers",
        ParamKind.INT,
        "Images to process at once.",
        default=Setting("MAX_WORKERS"),
        cli=("-j",),
        advanced=True,
    )


def _recursive() -> Param:
    return Param(
        "recursive",
        ParamKind.BOOL,
        "With a folder or pattern: look in subfolders too.",
        default=False,
        cli=("--recursive",),
        advanced=True,
    )


GROUP = Group(
    name="images",
    summary="Compress, resize, convert and clean images.",
    actions=(
        Action(
            group="images",
            surfaces=WITH_WEB,
            name="compress",
            guide=(
                "Use for: making images smaller for email, the web or storage, "
                "including 'each under 2 MB' for an upload form; it can also resize "
                "and convert in the same pass. Not for: changing only the "
                "dimensions (images.resize) or only the format (images.convert). "
                "How: quality 1-100 (80 to 85 looks the same and is much smaller); "
                "size (2MB, 500KB) makes each image fit, lowering quality and then "
                "the dimensions, and turns PNGs into JPEG or WebP; max_dim caps the "
                "longest side; strip removes camera data."
            ),
            summary="Make images smaller: compress, resize and convert in one pass.",
            operation=f"{OPS}:compress",
            params=(
                _target(),
                Param(
                    "quality",
                    ParamKind.INT,
                    "JPEG and WebP quality, 1 to 100. Lower is smaller.",
                    default=Setting("DEFAULT_QUALITY"),
                    cli=("-q",),
                    minimum=1,
                    maximum=100,
                ),
                Param(
                    "scale",
                    ParamKind.INT,
                    "Resize to this percentage, e.g. 50.",
                    default=None,
                    cli=("-s",),
                    minimum=1,
                    maximum=MAX_SCALE_PERCENT,
                ),
                Param(
                    "max_dim",
                    ParamKind.INT,
                    "Shrink so the longest side is at most this many pixels.",
                    default=None,
                    cli=("-m",),
                    minimum=1,
                    maximum=MAX_SIDE_PX,
                ),
                Param(
                    "force_jpeg",
                    ParamKind.BOOL,
                    "Save as JPEG, whatever the input format.",
                    default=False,
                    cli=("--jpeg",),
                    advanced=True,
                ),
                Param(
                    "quantize",
                    ParamKind.BOOL,
                    "Lossy PNG compression (256 colors).",
                    default=False,
                    cli=("--quantize",),
                    advanced=True,
                ),
                Param(
                    "strip",
                    ParamKind.BOOL,
                    "Remove EXIF metadata such as GPS position.",
                    default=STRIP_IMAGE_METADATA,
                    cli=("--strip",),
                    advanced=True,
                ),
                _workers(),
                Param(
                    "size",
                    ParamKind.TEXT,
                    "Make each image fit this size, e.g. 2MB or 500KB. PNGs become"
                    " JPEG, or WebP when transparent.",
                    default=None,
                    cli=("--size",),
                ),
                _recursive(),
            ),
        ),
        Action(
            group="images",
            surfaces=WITH_WEB,
            name="resize",
            guide=(
                "Use for: changing image dimensions, such as for a website or an "
                "avatar. Not for: making files smaller at the same size "
                "(images.compress). How: width or height alone keeps the "
                "proportions; scale 0.5 halves both."
            ),
            summary="Change image dimensions. Give a width, a height or a scale.",
            operation=f"{OPS}:resize",
            params=(
                _target(),
                Param(
                    "width",
                    ParamKind.INT,
                    "Width in pixels. Alone, it keeps the aspect ratio.",
                    default=None,
                    cli=("-w",),
                    minimum=1,
                    maximum=MAX_SIDE_PX,
                ),
                Param(
                    "height",
                    ParamKind.INT,
                    "Height in pixels. Alone, it keeps the aspect ratio.",
                    default=None,
                    cli=("-h",),
                    minimum=1,
                    maximum=MAX_SIDE_PX,
                ),
                Param(
                    "scale",
                    ParamKind.INT,
                    "Resize to this percentage, e.g. 50.",
                    default=None,
                    cli=("-s",),
                    minimum=1,
                    maximum=MAX_SCALE_PERCENT,
                ),
                _workers(),
                _recursive(),
            ),
        ),
        Action(
            group="images",
            surfaces=WITH_WEB,
            name="convert",
            guide=(
                "Use for: changing the image format: png to webp for the web, heic "
                "or webp to jpg to open anywhere, png to ico for an icon. Not for: "
                "making files smaller (images.compress). How: to is the new format."
            ),
            summary="Convert images to another format.",
            operation=f"{OPS}:convert",
            params=(
                _target(),
                Param(
                    "to",
                    ParamKind.CHOICE,
                    "Target format.",
                    choices=IMAGE_FORMATS,
                    cli=("--to",),
                ),
                _workers(),
                _recursive(),
            ),
        ),
        Action(
            group="images",
            surfaces=WITH_WEB,
            name="strip",
            guide=(
                "Use for: removing GPS location, camera and date data before "
                "sharing photos. The picture stays the same."
            ),
            summary="Remove GPS and other EXIF data from images, for privacy.",
            operation=f"{OPS}:strip",
            params=(_target(), _workers(), _recursive()),
        ),
    ),
)
