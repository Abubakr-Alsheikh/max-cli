# Serve: Max in Your Browser

`max serve` opens Max's image and PDF tools as a page in your browser. Drop files in, pick what to do, set the options and download the results.

```bash
max serve                       # opens the page
max serve --no-open             # only prints the link
max serve --port 9000           # a port you choose
max serve --max-upload 500MB    # refuse files above this size
```

Press Ctrl+C in the terminal to stop it.

**Options:**

- `--port`, `-p` - Port to use (default: 8710, or a free one when another program has it)
- `--no-open` - Print the link without opening the browser
- `--max-upload` - Largest file the page takes (default: `4GB`)

## What it can do

| Files | Actions |
|-------|---------|
| Images | compress, resize, convert, strip |
| PDFs | merge, compress, bundle, split, stamp, lock, rip, form data, form fill, form flatten, optimize, compare |

The options are those of [`max images`](images.md) and [`max pdf`](pdf.md). With several files, most actions run once per file, and you can download the results one by one or as a ZIP. Merge and bundle join the files in the order of the list; the arrow moves a file up. Compare needs exactly two PDFs.

The page doesn't take SVG or TGA files. Use `max images` for those. Video, audio and OCR aren't on the page yet.

## Who can use it

Only this computer: the page isn't on your network, so your phone can't open it yet.

The link in the terminal holds a code that works once, within 10 minutes. The browser that opens it stays in for 12 hours, or until you stop Max. For another browser, press Enter in the terminal to get a new link. Other websites open in your browser can't use the page.

## Where the files go

Max copies each file you add to `~/.max_cli/web/` and works on the copy. Your own files don't change, and nothing leaves your computer.

**Start over** deletes the copies and results. Stopping Max with Ctrl+C deletes everything, so download what you want to keep first. If you close the terminal window instead, the next `max serve` deletes what's left once it's a day old.
