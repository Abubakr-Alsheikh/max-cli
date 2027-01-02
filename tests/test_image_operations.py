"""core/operations/images.py: batching, output naming and errors, for every caller."""

from pathlib import Path

import pytest
from PIL import Image

from max_cli.common.events import EventEmitter
from max_cli.common.exceptions import ResourceNotFoundError, ValidationError
from max_cli.core.operations import images


def _image(path: Path, size: tuple[int, int] = (100, 80), fmt: str = "JPEG") -> Path:
    Image.new("RGB", size, color="red").save(path, fmt)
    return path


@pytest.fixture
def photos(tmp_path) -> Path:
    folder = tmp_path / "photos"
    folder.mkdir()
    _image(folder / "a.jpg")
    _image(folder / "b.png", fmt="PNG")
    (folder / "notes.txt").write_text("not an image", encoding="utf-8")
    (folder / "nested").mkdir()
    _image(folder / "nested" / "c.jpg")
    return folder


class TestNaming:
    def test_one_file_saves_next_to_it_with_opt(self, tmp_path):
        photo = _image(tmp_path / "cat.jpg")

        result = images.compress(photo, workers=1)

        assert result.ok, result.message
        assert result.output_files == [tmp_path / "cat_opt.jpg"]
        assert result.details["output_dir"] == str(tmp_path)

    def test_folder_saves_its_own_images_into_an_optimized_folder(self, photos):
        result = images.compress(photos, workers=2)

        out_dir = photos.parent / "photos_optimized"
        assert result.ok, result.message
        assert sorted(result.output_files) == [out_dir / "a.jpg", out_dir / "b.png"]

    def test_folder_with_one_image_keeps_its_name(self, tmp_path):
        folder = tmp_path / "single"
        folder.mkdir()
        _image(folder / "only.jpg")

        result = images.compress(folder, workers=1)

        assert result.output_files == [tmp_path / "single_optimized" / "only.jpg"]

    def test_current_folder_gets_a_real_name(self, photos, monkeypatch):
        """`max images compress` with no path wrote into ./_optimized."""
        monkeypatch.chdir(photos)

        _images, out_dir = images.resolve_batch(Path("."))

        assert out_dir == photos.parent / "photos_optimized"


class TestErrors:
    def test_missing_path(self, tmp_path):
        with pytest.raises(ResourceNotFoundError):
            images.compress(tmp_path / "gone.jpg")

    def test_folder_without_images(self, tmp_path):
        result = images.strip(tmp_path)

        assert not result.ok
        assert "No images found" in result.message
        assert not (tmp_path.parent / f"{tmp_path.name}_optimized").exists()

    def test_resize_needs_a_size(self, tmp_path):
        with pytest.raises(ValidationError, match="--width"):
            images.resize(_image(tmp_path / "a.jpg"))

    @pytest.mark.parametrize("quality", [0, 101])
    def test_quality_range(self, tmp_path, quality):
        with pytest.raises(ValidationError, match="between 1 and 100"):
            images.compress(_image(tmp_path / "a.jpg"), quality=quality)

    @pytest.mark.parametrize("to", [None, "", "psd"])
    def test_convert_needs_a_known_format(self, tmp_path, to):
        with pytest.raises(ValidationError):
            images.convert(_image(tmp_path / "a.jpg"), to=to)

    def test_one_bad_image_does_not_stop_the_rest(self, photos):
        (photos / "broken.jpg").write_bytes(b"not really a jpeg")

        result = images.strip(photos, workers=2)

        assert result.ok
        assert len(result.output_files) == 2
        assert [failure["file"] for failure in result.details["failed"]] == [
            "broken.jpg"
        ]
        assert "1 of 3 images failed" in result.message


class TestWork:
    def test_convert_accepts_jpeg_as_jpg(self, tmp_path):
        result = images.convert(_image(tmp_path / "a.png", fmt="PNG"), to="JPEG")

        assert result.output_files == [tmp_path / "a_opt.jpg"]
        with Image.open(result.output_files[0]) as converted:
            assert converted.format == "JPEG"

    def test_resize_by_width_keeps_the_aspect_ratio(self, tmp_path):
        result = images.resize(_image(tmp_path / "a.jpg", size=(200, 100)), width=50)

        with Image.open(result.output_files[0]) as resized:
            assert resized.size == (50, 25)

    def test_progress_events_carry_the_total(self, photos):
        emitter = EventEmitter()
        seen = []
        emitter.subscribe(seen.append)

        images.strip(photos, workers=1, emitter=emitter)

        totals = [event.total for event in seen if event.type == "batch_progress"]
        assert totals and set(totals) == {2}


def test_dashboard_form_values_run_the_operation(tmp_path):
    """The Tools page sends strings; empty fields fall back to the defaults."""
    from max_cli.core.catalog import get_action
    from max_cli.core.catalog.runner import coerce_args, run_action

    photo = _image(tmp_path / "a.jpg")
    action = get_action("images.compress")
    args = coerce_args(action, {"target": str(photo), "quality": "70", "scale": ""})

    assert args["quality"] == 70 and args["scale"] is None
    result = run_action(action, args)
    assert result.ok and result.output_files == [tmp_path / "a_opt.jpg"]


def test_convert_takes_an_svg_and_the_new_formats(tmp_path):
    from max_cli.core.operations import images

    logo = tmp_path / "logo.svg"
    logo.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8">'
        '<rect width="8" height="8" fill="blue"/></svg>',
        encoding="utf-8",
    )

    result = images.convert(logo, to="png")
    gif = images.convert(logo, to="GIF")

    assert result.ok, result.message
    assert result.output_files == [tmp_path / "logo_opt.png"]
    assert gif.output_files == [tmp_path / "logo_opt.gif"]


def _animation(path: Path, colours=("red", "lime", "blue"), **save) -> Path:
    frames = [Image.new("RGB", (60, 40), colour) for colour in colours]
    frames[0].save(
        path, save_all=True, append_images=frames[1:], duration=[200, 300, 400], **save
    )
    return path


class TestAnimations:
    """Every image action used to keep only an animation's first frame."""

    @pytest.mark.parametrize(
        "run, suffix",
        [
            (lambda gif: images.compress(gif), ".gif"),
            (lambda gif: images.resize(gif, width=30), ".gif"),
            (lambda gif: images.convert(gif, to="webp"), ".webp"),
            (lambda gif: images.strip(gif), ".gif"),
            (lambda gif: images.compress(gif, size="100KB"), ".webp"),
        ],
    )
    def test_an_animation_keeps_its_frames_and_speed(self, tmp_path, run, suffix):
        result = run(_animation(tmp_path / "wave.gif", loop=0))

        assert result.ok, result.message
        (output,) = result.output_files
        assert output.suffix == suffix
        with Image.open(output) as moved:
            assert moved.n_frames == 3
            assert moved.info["loop"] == 0
            times, colours = [], []
            for number in range(3):
                moved.seek(number)
                moved.load()
                times.append(moved.info["duration"])
                colours.append(moved.convert("RGB").getpixel((5, 5)))
        assert times == [200, 300, 400]
        assert [max(range(3), key=colour.__getitem__) for colour in colours] == [
            0,
            1,
            2,
        ]
        assert result.details["stills"] == []

    def test_holes_stay_holes(self, tmp_path):
        """Without clearing between frames, each shows through the next."""
        frames = []
        for left in (0, 20, 40):
            frame = Image.new("RGBA", (60, 40), (0, 0, 0, 0))
            frame.paste((255, 0, 0, 255), (left, 0, left + 20, 40))
            frames.append(frame)
        gif = tmp_path / "dot.gif"
        frames[0].save(gif, save_all=True, append_images=frames[1:], disposal=2)

        result = images.resize(gif, width=30)

        with Image.open(result.output_files[0]) as moved:
            moved.seek(2)
            last = moved.convert("RGBA")
        assert last.getpixel((2, 10))[3] == 0
        assert last.getpixel((25, 10))[3] == 255

    @pytest.mark.parametrize("to", ["jpg", "png"])
    def test_a_still_format_says_what_it_dropped(self, tmp_path, to):
        result = images.convert(_animation(tmp_path / "wave.gif"), to=to)

        assert result.ok
        assert result.details["stills"] == ["wave.gif"]
        assert "1 animated" in result.message

    def test_a_gif_never_grows_when_compressed(self, tmp_path):
        gif = _animation(tmp_path / "wave.gif")

        result = images.compress(gif)

        assert result.output_files[0].stat().st_size <= gif.stat().st_size

    def test_too_long_an_animation_is_refused(self, tmp_path, monkeypatch):
        from max_cli.core.engines import image_processor

        monkeypatch.setattr(image_processor, "MAX_PIXELS", 60 * 40 * 2)

        result = images.compress(_animation(tmp_path / "wave.gif"))

        assert not result.ok
        assert "in 3 frames is too large" in result.details["failed"][0]["error"]


class TestSeveralTargets:
    def test_files_folders_and_patterns_in_one_run(self, photos, tmp_path):
        cat = _image(tmp_path / "cat.jpg")
        _image(tmp_path / "dog.png", fmt="PNG")

        result = images.compress([cat, tmp_path / "*.png", photos], workers=1)

        made = photos.parent / "photos_optimized"
        assert set(result.output_files) == {
            tmp_path / "cat_opt.jpg",
            tmp_path / "dog_opt.png",
            made / "a.jpg",
            made / "b.png",
        }
        assert result.message.endswith("and 1 more folder")

    def test_an_image_named_twice_runs_once(self, tmp_path):
        cat = _image(tmp_path / "cat.jpg")
        result = images.compress([cat, tmp_path / "*.jpg"], workers=1)
        assert result.output_files == [tmp_path / "cat_opt.jpg"]

    def test_a_pattern_leaves_out_earlier_results(self, tmp_path):
        _image(tmp_path / "cat.jpg")
        _image(tmp_path / "photo_opt.jpg")  # no photo.jpg: the user's own name
        images.compress(tmp_path / "cat.jpg", workers=1)

        result = images.compress(tmp_path / "*.jpg", workers=1)

        assert sorted(path.name for path in result.output_files) == [
            "cat_opt.jpg",
            "photo_opt_opt.jpg",
        ]

    def test_subfolders_keep_their_places(self, photos):
        made = photos.parent / "photos_optimized"
        _image(photos / "nested" / "a.jpg")

        result = images.strip(photos, recursive=True, workers=1)

        assert set(result.output_files) == {
            made / "a.jpg",
            made / "b.png",
            made / "nested" / "a.jpg",
            made / "nested" / "c.jpg",
        }

    def test_files_that_would_share_a_name_keep_their_type_in_it(self, tmp_path):
        both = [_image(tmp_path / "x.jpg"), _image(tmp_path / "x.png", fmt="PNG")]

        result = images.convert(both, to="webp", workers=1)

        assert sorted(path.name for path in result.output_files) == [
            "x_opt_jpg.webp",
            "x_opt_png.webp",
        ]

    def test_brackets_in_a_name_are_a_name(self, tmp_path):
        photo = _image(tmp_path / "trip [1].jpg")
        result = images.compress([photo], workers=1)
        assert result.output_files == [tmp_path / "trip [1]_opt.jpg"]
