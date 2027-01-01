"""`max images` operations: find the images, name the outputs, run the engine on each.

The CLI, the dashboard and the agent all call these through the catalog
(`core/catalog/groups/images.py`). They never prompt or print. Pass `emitter`
to get batch progress events; pass `engine` to reuse an ImageEngine.

Output naming, the same for every caller:
- a file `photo.jpg` gives `photo_opt.jpg` next to it;
- a folder `photos/` gives `photos_optimized/` next to it, with each image
  under its own name (and in its own subfolder, with `recursive`);
- a pattern `*.png` counts as the files it matches.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, Union

from max_cli.common.exceptions import (
    ProcessingError,
    ResourceNotFoundError,
    ValidationError,
)
from max_cli.common.typed_path import is_hidden, is_pattern
from max_cli.core.operations.result import ActionResult
from max_cli.core.presets import IMAGE_FORMATS, STRIP_IMAGE_METADATA

if TYPE_CHECKING:
    from max_cli.common.events import EventEmitter
    from max_cli.core.engines.image_processor import ImageEngine

FORMAT_ALIASES = {"jpeg": "jpg", "tif": "tiff"}
SINGLE_FILE_SUFFIX = "_opt"
BATCH_FOLDER_SUFFIX = "_optimized"
QUALITY_RANGE = range(1, 101)
# What to work on when no image is named: the current folder.
HERE = (Path("."),)
Targets = Union[Path, Sequence[Path]]


def _engine(engine: Optional["ImageEngine"]) -> "ImageEngine":
    if engine is not None:
        return engine
    from max_cli.core.engines.image_processor import ImageEngine

    return ImageEngine()


def resolve_batch(target: Path, recursive: bool = False) -> tuple[list[Path], Path]:
    """The images to process and the folder their results go to.

    A folder yields its own images, and those in subfolders with `recursive`.
    """
    # Resolve first: Path(".").name is "", which made the folder "_optimized".
    target = target.expanduser().resolve()
    if not target.exists():
        raise ResourceNotFoundError(f"Not found: {target}")
    if target.is_file():
        return [target], target.parent
    from max_cli.core.engines.image_processor import ImageEngine

    images = sorted(
        path
        for path in (target.rglob("*") if recursive else target.iterdir())
        if path.is_file()
        and path.suffix.lower() in ImageEngine.SUPPORTED_EXTENSIONS
        and not (recursive and _not_an_input(path, target))
    )
    return images, target.parent / f"{target.name}{BATCH_FOLDER_SUFFIX}"


def _not_an_input(image: Path, root: Path) -> bool:
    """A hidden file, or a result of an earlier run on a subfolder."""
    folders = image.relative_to(root).parts[:-1]
    return is_hidden(image, root) or any(
        folder.endswith(BATCH_FOLDER_SUFFIX) for folder in folders
    )


@dataclass(frozen=True)
class _Job:
    """One image, and the folder and name (no suffix) of its result."""

    image: Path
    folder: Path
    name: str


def _pattern_images(pattern: Path, recursive: bool) -> list[Path]:
    """The images a pattern matches, without Max's own earlier results."""
    from max_cli.core.engines.image_processor import ImageEngine

    folder = pattern.parent
    found = folder.rglob(pattern.name) if recursive else folder.glob(pattern.name)
    images = sorted(
        path
        for path in found
        if path.is_file()
        and path.suffix.lower() in ImageEngine.SUPPORTED_EXTENSIONS
        and not _not_an_input(path, folder)
    )
    sources = {(path.parent, path.stem) for path in images}
    return [
        path
        for path in images
        if not path.stem.endswith(SINGLE_FILE_SUFFIX)
        or (path.parent, path.stem[: -len(SINGLE_FILE_SUFFIX)]) not in sources
    ]


def _jobs(targets: Targets, recursive: bool) -> list[_Job]:
    """What to run for the files, folders and patterns given. An image named
    twice runs once."""
    jobs: dict[Path, _Job] = {}
    for target in [targets] if isinstance(targets, Path) else targets:
        target = target.expanduser()
        if is_pattern(target):
            for image in _pattern_images(target.absolute(), recursive):
                jobs.setdefault(image, _beside(image))
            continue
        images, out_dir = resolve_batch(target, recursive)
        root = target.resolve()
        for image in images:
            job = (
                _beside(image)
                if image == root
                else _Job(image, out_dir / image.relative_to(root).parent, image.stem)
            )
            jobs.setdefault(image, job)
    return list(jobs.values())


def _beside(image: Path) -> _Job:
    return _Job(image, image.parent, f"{image.stem}{SINGLE_FILE_SUFFIX}")


def _workers(workers: Optional[int]) -> int:
    from max_cli.config import settings

    return max(1, workers if workers is not None else settings.MAX_WORKERS)


def _shown(targets: Targets) -> str:
    listed = [targets] if isinstance(targets, Path) else targets
    return ", ".join(str(target.expanduser().resolve()) for target in listed)


def _run_batch(
    target: Targets,
    label: str,
    workers: Optional[int],
    engine: Optional["ImageEngine"],
    emitter: Optional["EventEmitter"],
    recursive: bool,
    **engine_options: Any,
) -> ActionResult:
    from max_cli.common.concurrent import process_batch_parallel

    jobs = {job.image: job for job in _jobs(target, recursive)}
    images = list(jobs)
    if not images:
        return ActionResult(False, f"No images found in {_shown(target)}")
    out_dirs = sorted({job.folder for job in jobs.values()})
    for folder in out_dirs:
        folder.mkdir(parents=True, exist_ok=True)
    image_engine = _engine(engine)

    # photo.png and photo.jpg both become photo.jpg when the format changes:
    # images sharing a name keep their old type in it (photo_png.jpg).
    names = Counter((job.folder, job.name.lower()) for job in jobs.values())

    def process(image: Path) -> dict[str, Any]:
        job = jobs[image]
        name = job.name
        if names[job.folder, name.lower()] > 1:
            name = f"{name}_{image.suffix.lstrip('.').lower()}"
        return image_engine.process_single_image(
            image, job.folder / f"{name}{image.suffix}", **engine_options
        )

    results = process_batch_parallel(
        images, process, max_workers=_workers(workers), emitter=emitter, action=label
    )
    done = [result for result in results if "error" not in result]
    failed = [result for result in results if "error" in result]
    details = {
        "output_dir": str(out_dirs[0]),
        "processed": [
            {
                "file_name": result["file_name"],
                "original_size": result["original_size"],
                "final_size": result["final_size"],
                "reduction_pct": result["reduction_pct"],
            }
            for result in done
        ],
        "over_size": [
            result["file_name"] for result in done if result.get("fits") is False
        ],
        "stills": [result["file_name"] for result in done if result.get("still")],
        "failed": [
            {"file": Path(result["item"]).name, "error": result["error"]}
            for result in failed
        ],
    }
    if not done:
        return ActionResult(False, f"{label} failed for every image.", details=details)
    message = f"Output saved to: {out_dirs[0]}"
    if len(out_dirs) > 1:
        more = len(out_dirs) - 1
        message += f" and {more} more folder{'s' if more != 1 else ''}"
    if failed:
        message += f" ({len(failed)} of {len(images)} images failed)"
    if details["over_size"]:
        message += f" ({len(details['over_size'])} still over the size)"
    if details["stills"]:
        message += f" ({len(details['stills'])} animated, kept as a still picture)"
    return ActionResult(
        ok=True,
        message=message,
        output_files=[Path(result["out_path"]) for result in done],
        details=details,
    )


def compress(
    target: Targets = HERE,
    quality: Optional[int] = None,
    scale: Optional[int] = None,
    max_dim: Optional[int] = None,
    force_jpeg: bool = False,
    quantize: bool = False,
    strip: bool = STRIP_IMAGE_METADATA,
    workers: Optional[int] = None,
    size: Optional[str] = None,
    recursive: bool = False,
    *,
    engine: Optional["ImageEngine"] = None,
    emitter: Optional["EventEmitter"] = None,
) -> ActionResult:
    """Compress, resize and convert in one pass. quality None uses DEFAULT_QUALITY.

    `size` ("2MB") makes each image fit that size; quality is then the most
    it may use.
    """
    from max_cli.common.utils import parse_size
    from max_cli.config import settings

    quality = quality if quality is not None else settings.DEFAULT_QUALITY
    if quality not in QUALITY_RANGE:
        raise ValidationError("Quality must be between 1 and 100.")
    try:
        max_bytes = parse_size(size) if size else None
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
    return _run_batch(
        target,
        "Optimizing",
        workers,
        engine,
        emitter,
        recursive,
        quality=quality,
        scale=scale,
        max_dim=max_dim,
        force_format="jpg" if force_jpeg else None,
        quantize_png=quantize,
        strip_exif=strip,
        max_bytes=max_bytes,
    )


def resize(
    target: Targets = HERE,
    width: Optional[int] = None,
    height: Optional[int] = None,
    scale: Optional[int] = None,
    workers: Optional[int] = None,
    recursive: bool = False,
    *,
    engine: Optional["ImageEngine"] = None,
    emitter: Optional["EventEmitter"] = None,
) -> ActionResult:
    if not any((width, height, scale)):
        raise ValidationError("Specify --width, --height, or --scale.")
    return _run_batch(
        target,
        "Resizing",
        workers,
        engine,
        emitter,
        recursive,
        width=width,
        height=height,
        scale=scale,
    )


def convert(
    target: Targets = HERE,
    to: Optional[str] = None,  # required; None only because target has a default
    workers: Optional[int] = None,
    recursive: bool = False,
    *,
    engine: Optional["ImageEngine"] = None,
    emitter: Optional["EventEmitter"] = None,
) -> ActionResult:
    if not to:
        raise ValidationError(
            f"Choose a format to convert to: {', '.join(IMAGE_FORMATS)}."
        )
    image_format = to.lower().lstrip(".")
    image_format = FORMAT_ALIASES.get(image_format, image_format)
    if image_format not in IMAGE_FORMATS:
        raise ValidationError(
            f"Unknown format '{to}'. Choose one of: {', '.join(IMAGE_FORMATS)}."
        )
    return _run_batch(
        target,
        "Converting",
        workers,
        engine,
        emitter,
        recursive,
        force_format=image_format,
    )


def strip(
    target: Targets = HERE,
    workers: Optional[int] = None,
    recursive: bool = False,
    *,
    engine: Optional["ImageEngine"] = None,
    emitter: Optional["EventEmitter"] = None,
) -> ActionResult:
    """Remove GPS and other EXIF data."""
    return _run_batch(
        target, "Stripping", workers, engine, emitter, recursive, strip_exif=True
    )


# --- describing a file or folder (the dashboard's Images page) ---------------

GPS_NOTE = "Holds a GPS location: strip removes it."
EMPTY_FOLDER_NOTE = (
    "No images here. Max reads the images in this folder, not in its subfolders."
)


@dataclass
class ImageFacts:
    """What an image, or a folder of images, holds, for the Images page."""

    path: Path
    size_bytes: int  # the image, or all the folder's images together
    is_folder: bool = False
    # one image
    width: Optional[int] = None
    height: Optional[int] = None
    format: str = ""  # JPEG, PNG ...
    mode: str = ""  # Pillow's mode: RGB, RGBA, L, P ...
    frames: int = 1
    has_gps: bool = False
    taken: str = ""  # 2024-05-01
    camera: str = ""
    # a folder
    image_count: int = 0
    formats: dict[str, int] = field(default_factory=dict)  # {"JPG": 30, "PNG": 18}
    output_dir: Optional[Path] = None
    note: str = ""


def _exif_date(stamp: str) -> str:
    """EXIF's "2024:05:01 10:22:33" as "2024-05-01"."""
    return stamp.split(" ", 1)[0].replace(":", "-")


def describe(target: Path, *, engine: Optional["ImageEngine"] = None) -> ImageFacts:
    """An image's size in pixels, format, colour mode, date and camera, and
    whether it holds a GPS location. A folder gives its image count, total
    size and formats. Raises ProcessingError for a file that isn't an image."""
    images, out_dir = resolve_batch(Path(target))
    target = Path(target).expanduser().resolve()
    if target.is_dir():
        formats = Counter(image.suffix.lstrip(".").upper() for image in images)
        return ImageFacts(
            path=target,
            size_bytes=sum(image.stat().st_size for image in images),
            is_folder=True,
            image_count=len(images),
            formats=dict(formats.most_common()),
            output_dir=out_dir,
            note="" if images else EMPTY_FOLDER_NOTE,
        )
    try:
        info = _engine(engine).inspect_image(target)
    except RuntimeError as e:
        raise ProcessingError(str(e)) from e
    return ImageFacts(
        path=target,
        size_bytes=target.stat().st_size,
        width=info["width"],
        height=info["height"],
        format=info["format"],
        mode=info["mode"],
        frames=info["frames"],
        has_gps=info["has_gps"],
        taken=_exif_date(info["taken"]) if info["taken"] else "",
        camera=info["camera"],
        note=GPS_NOTE if info["has_gps"] else "",
    )
