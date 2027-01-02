# Image Commands

Every `max images` command takes files, folders and patterns such as `"*.png"`, several at once. With no path, it works on the current folder. Max never overwrites your originals:

- For a file, or each file a pattern matches, Max writes `<name>_opt.<ext>` next to it. A pattern leaves out results of an earlier run.
- For a folder, Max writes the results to a sibling folder named `<folder>_optimized`. It reads the folder's own images. Add `--recursive` for those in subfolders: the results keep the same subfolders.

Max reads JPG, PNG, WebP, AVIF, GIF, BMP, TIFF, ICO, TGA, PSD and SVG. It draws an SVG at least 1024 pixels on its longest side, with its transparency, masks and filters. HEIC and HEIF photos need one more package: `pip install pillow-heif`, or `uv tool install "max-cli[heic]"` when you installed Max with uv. A result in a format that can't hold transparency (JPG, BMP) gets a white background where the image was transparent.

An animated GIF, PNG, WebP or AVIF keeps its frames and speed when the result is a GIF, WebP or AVIF. Other formats hold one picture: Max keeps the first frame and says so. A GIF made into a PNG becomes a still picture too.

If an image fails (a damaged file, for example), Max reports it and carries on with the rest. A missing path, a folder with no images, or an unknown `--to` format stops the command with exit code 1.

The dashboard's Images page (`5`) has a form for each command. When you pick an image on another page, such as Files, an **Open on the Images page** button takes it there.

All commands process files in parallel. Use `-j` to set the number of workers (default: `MAX_WORKERS` from your config, 4 unless you change it).

## compress

Compress, resize and convert images in one pass.

```bash
max images compress [TARGETS...] [-q QUALITY] [-s SCALE] [-m MAX_PX] [--size SIZE] [--jpeg] [--quantize] [--strip | --keep] [-j WORKERS] [--recursive]
```

**Options:**

- `-q` - Quality, 1-100 (default: `DEFAULT_QUALITY` from your config, 85 unless you change it)
- `-s` - Scale as a percentage
- `-m` - Maximum width or height in pixels
- `--size` - Make each image fit a size, such as `2MB` or `500KB`. Max picks the best quality that fits (never above `-q`), and shrinks the picture only when the lowest quality is still too big. PNG, GIF and other formats without a quality setting become JPEG, or WebP when they have transparency
- `--jpeg` - Force JPEG output
- `--quantize` - Lossy PNG compression (256 colors)
- `--strip` / `--keep` - Remove or keep EXIF metadata (default: `--strip`)
- `-j` - Number of parallel workers (default: 4)
- `--recursive` - With a folder or pattern: look in subfolders too

**Examples:**

```bash
max images compress ./photos
max images compress photo.jpg -q 70
max images compress ./photos -m 1080 --jpeg
max images compress ./photos --size 2MB      # each photo under 2 MB
max images compress a.jpg b.png "scans/*.png"
max images compress ./photos --recursive     # subfolders too
```

## resize

Change image dimensions.

```bash
max images resize [TARGETS...] [-w WIDTH] [-h HEIGHT] [-s SCALE] [-j WORKERS] [--recursive]
```

**Options:**

- `-w` - Width in pixels
- `-h` - Height in pixels
- `-s` - Scale as a percentage
- `-j` - Number of parallel workers (default: 4)
- `--recursive` - With a folder or pattern: look in subfolders too

Here `-h` means height, so use `--help` for the command's help.

**Examples:**

```bash
max images resize logo.png -w 800
max images resize ./photos -s 50
```

## convert

Convert images to another format.

```bash
max images convert [TARGETS...] --to FORMAT [-j WORKERS] [--recursive]
```

**Options:**

- `--to` - Target format: `webp`, `jpg` (or `jpeg`), `png`, `avif`, `gif`, `bmp`, `tiff` or `ico` (required)
- `-j` - Number of parallel workers (default: 4)
- `--recursive` - With a folder or pattern: look in subfolders too

**Example:**

```bash
max images convert ./photos --to webp
max images convert logo.svg --to png      # writes logo_opt.png
max images convert icon.png --to ico
```

## strip

Remove GPS and EXIF data from images.

```bash
max images strip [TARGETS...] [-j WORKERS] [--recursive]
```

**Options:**

- `-j` - Number of parallel workers (default: 4)
- `--recursive` - With a folder or pattern: look in subfolders too

**Example:**

```bash
max images strip ./photos
```
