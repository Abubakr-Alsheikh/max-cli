"""Catalog entries for `max pdf`. `tests/test_catalog_drift.py` checks them against the CLI."""

from max_cli.common import file_kinds
from max_cli.core.catalog.spec import (
    WITH_WEB,
    Action,
    Danger,
    Group,
    Param,
    ParamKind,
    Surface,
)
from max_cli.core.presets import (
    PDF_COMPRESS_DPI,
    PDF_COMPRESS_QUALITY,
    PDF_PASSWORD_LENGTH,
)

OPS = "max_cli.core.operations.pdf"
# The agent never gets `lock`: it would have to see your password.
NOT_FOR_AGENT = WITH_WEB - {Surface.AGENT}


EACH_HINT = "Or several files, a folder, or a pattern such as *.pdf."


def _pdf(help: str = "PDF file.") -> Param:
    return Param("target", ParamKind.FILE, help, kinds=(file_kinds.PDF,))


def _each_pdf(kinds: tuple[str, ...], help: str = "PDF file.") -> Param:
    """The file param of an action that runs once per file: callers may
    give several files, a folder or a pattern (catalog.batch)."""
    return Param(
        "target", ParamKind.FILE, f"{help} {EACH_HINT}", each=True, kinds=kinds
    )


def _output(help: str = "Output file. Default: next to the input.") -> Param:
    return Param("output", ParamKind.OUTPUT, help, default=None, cli=("-o",))


def _inputs(help: str) -> Param:
    return Param(
        "inputs",
        ParamKind.FILE,
        help,
        default=None,
        multiple=True,
        kinds=(file_kinds.PDF,),
    )


def _dpi() -> Param:
    return Param(
        "dpi",
        ParamKind.INT,
        "Page resolution. Lower gives a smaller file.",
        default=PDF_COMPRESS_DPI,
        cli=("-d", "--dpi"),
        minimum=20,
        maximum=600,
    )


def _quality() -> Param:
    return Param(
        "quality",
        ParamKind.INT,
        "JPEG quality, 1 to 100. Lower gives a smaller file.",
        default=PDF_COMPRESS_QUALITY,
        cli=("-q", "--quality"),
        minimum=1,
        maximum=100,
    )


GROUP = Group(
    name="pdf",
    summary="Merge, split, compress, protect and fill PDFs.",
    actions=(
        Action(
            group="pdf",
            surfaces=WITH_WEB,
            name="merge",
            guide=(
                "Use for: joining several PDFs into one, in the order given. Not "
                "for: when the result must also be small (pdf.bundle). How: inputs "
                "lists the files in order; output names the result."
            ),
            summary="Combine PDFs into one file.",
            operation=f"{OPS}:merge",
            params=(
                _inputs("PDF files, or one folder of PDFs. Default: this folder."),
                Param(
                    "output",
                    ParamKind.OUTPUT,
                    "Output file. Default: <folder>_merged.pdf.",
                    default=None,
                    cli=("-o", "--output"),
                ),
            ),
        ),
        Action(
            group="pdf",
            surfaces=WITH_WEB,
            name="compress",
            guide=(
                "Use for: shrinking scanned PDFs (photos of pages), and any PDF "
                "that must fit a size ('under 5 MB for the portal'). Pages become "
                "images, so their text can't be selected afterwards. Not for: PDFs "
                "made from text, such as exports and reports, with no size to hit "
                "(pdf.optimize). How: dpi 150 reads well on screen, 200 or more for "
                "printing; quality 1-100; size (5MB, 900KB) replaces both: it tries "
                "a lossless rewrite first, then lower dpi until the file fits."
            ),
            summary="Shrink a PDF, or every PDF in a folder, by rasterizing pages."
            " Best for scans.",
            operation=f"{OPS}:compress",
            params=(
                _pdf("A PDF, or a folder of PDFs."),
                _dpi(),
                _quality(),
                Param(
                    "size",
                    ParamKind.TEXT,
                    "Make each PDF fit this size, e.g. 5MB. Replaces dpi and quality.",
                    default=None,
                    cli=("--size",),
                ),
            ),
        ),
        Action(
            group="pdf",
            surfaces=WITH_WEB,
            name="bundle",
            guide=(
                "Use for: joining PDFs and making the result small in one step, "
                "such as for an email attachment. Not for: joining only "
                "(pdf.merge)."
            ),
            summary="Merge PDFs and compress the result in one step.",
            operation=f"{OPS}:bundle",
            params=(
                _inputs("PDF files, or one folder of PDFs. Default: this folder."),
                Param(
                    "output",
                    ParamKind.OUTPUT,
                    "Output file or folder. Default: <folder>_bundled.pdf.",
                    default=None,
                    cli=("-o", "--output"),
                ),
                _dpi(),
                _quality(),
                Param(
                    "no_compress",
                    ParamKind.BOOL,
                    "Merge only; skip the compression.",
                    default=False,
                    cli=("--no-compress",),
                ),
            ),
        ),
        Action(
            group="pdf",
            surfaces=WITH_WEB,
            name="split",
            guide=(
                "Use for: taking pages out of a PDF: keep a range (start to end), "
                "remove a range (remove), or split into files of N pages (chunks). "
                "How: pages count from 1; end -1 is the last page; list_pages shows "
                "the page count first."
            ),
            summary="Keep or remove a page range, or split into chunks of N pages.",
            operation=f"{OPS}:split",
            params=(
                _each_pdf((file_kinds.PDF,), "PDF file to split."),
                Param(
                    "start",
                    ParamKind.INT,
                    "First page, counting from 1.",
                    default=1,
                    cli=("-s", "--start"),
                ),
                Param(
                    "end",
                    ParamKind.INT,
                    "Last page; -1 means the last page.",
                    default=-1,
                    cli=("-e", "--end"),
                ),
                _output(),
                Param(
                    "chunks",
                    ParamKind.INT,
                    "Split into files of this many pages. 0 turns it off.",
                    default=0,
                    cli=("-c", "--chunks"),
                    advanced=True,
                ),
                Param(
                    "remove",
                    ParamKind.BOOL,
                    "Remove the range instead of keeping it.",
                    default=False,
                    cli=("--remove",),
                ),
                Param(
                    "list_pages",
                    ParamKind.BOOL,
                    "Only show the page count.",
                    default=False,
                    cli=("--list",),
                    advanced=True,
                ),
            ),
        ),
        Action(
            group="pdf",
            surfaces=WITH_WEB,
            name="stamp",
            guide=(
                "Use for: writing a word such as DRAFT or CONFIDENTIAL across every "
                "page. How: text is the word."
            ),
            summary="Write a watermark such as CONFIDENTIAL across every page.",
            operation=f"{OPS}:stamp",
            params=(
                _pdf("PDF to watermark."),
                Param("text", ParamKind.TEXT, "Text to stamp.", default="DRAFT"),
                _output(),
            ),
        ),
        Action(
            group="pdf",
            name="lock",
            summary="Protect a PDF with a password.",
            operation=f"{OPS}:lock",
            params=(
                _each_pdf((file_kinds.PDF,), "PDF to encrypt."),
                Param(
                    "password",
                    ParamKind.SECRET,
                    "Password needed to open the file.",
                    cli=("--password", "-p"),
                    max_length=PDF_PASSWORD_LENGTH,
                ),
                _output(),
            ),
            surfaces=NOT_FOR_AGENT,
            output_name="{stem}_locked.pdf",
        ),
        Action(
            group="pdf",
            surfaces=WITH_WEB,
            name="rip",
            guide=(
                "Use for: saving every image inside a PDF (photos, logos, figures) "
                "as its own file."
            ),
            summary="Extract every image inside a PDF.",
            operation=f"{OPS}:rip",
            params=(
                _each_pdf((file_kinds.PDF,), "PDF to extract from."),
                Param(
                    "output_dir",
                    ParamKind.FOLDER,
                    "Folder for the images. Default: <name>_assets.",
                    default=None,
                    cli=("-o",),
                ),
            ),
            output_name="{stem}_assets",
        ),
        Action(
            group="pdf",
            surfaces=WITH_WEB,
            name="ocr",
            guide=(
                "Use for: getting the text out of a scanned PDF, which has no text "
                "to copy; writes a .txt file and needs Tesseract. How: lang is the "
                "language code: eng, deu, fra, or several joined with + (eng+deu)."
            ),
            summary="Read the text of a scanned PDF into a .txt file."
            " Needs Tesseract (pip install max-cli[ocr]).",
            operation=f"{OPS}:ocr",
            params=(
                _each_pdf((file_kinds.PDF,), "Scanned PDF."),
                Param(
                    "lang",
                    ParamKind.TEXT,
                    "Tesseract language code: eng, deu, fra, or eng+deu.",
                    default="eng",
                    cli=("--lang", "-l"),
                ),
                _output("Text file. Default: the PDF's name with .txt."),
            ),
            output_name="{stem}.txt",
            queueable=True,
        ),
        Action(
            group="pdf",
            surfaces=WITH_WEB,
            name="form-data",
            guide=(
                "Use for: seeing a PDF form's field names and values, such as "
                "before filling it (pdf.form-fill). Changes nothing."
            ),
            summary="Show the values in a PDF form's fields.",
            operation=f"{OPS}:form_data",
            params=(_pdf("PDF form."),),
            danger=Danger.NONE,
        ),
        Action(
            group="pdf",
            surfaces=WITH_WEB,
            name="form-fill",
            guide=(
                "Use for: filling in a PDF form. How: field takes name=value pairs; "
                "read the field names first with pdf.form-data."
            ),
            summary="Fill a PDF form's fields.",
            operation=f"{OPS}:form_fill",
            params=(
                _pdf("PDF form to fill."),
                Param(
                    "field",
                    ParamKind.TEXT,
                    "Field values as name=value, e.g. name=John.",
                    cli=("-f", "--field"),
                    multiple=True,
                ),
                _output(),
            ),
        ),
        Action(
            group="pdf",
            surfaces=WITH_WEB,
            name="form-flatten",
            guide=(
                "Use for: locking a filled form: its values become plain page "
                "content that can't be edited."
            ),
            summary="Turn a form's fields into plain page content.",
            operation=f"{OPS}:form_flatten",
            params=(_each_pdf((file_kinds.PDF,), "PDF form to flatten."), _output()),
            output_name="{stem}_flattened.pdf",
        ),
        Action(
            group="pdf",
            surfaces=WITH_WEB,
            name="optimize",
            guide=(
                "Use for: making PDFs made from text (reports, exports, ebooks) "
                "smaller and quicker to open online; the text stays selectable. Not "
                "for: scans (pdf.compress)."
            ),
            summary="Remove unused objects, compress images and prepare for the web.",
            operation=f"{OPS}:optimize",
            params=(
                _each_pdf((file_kinds.PDF,), "PDF to optimize."),
                _output(),
                Param(
                    "no_compress",
                    ParamKind.BOOL,
                    "Skip image compression.",
                    default=False,
                    cli=("--no-compress",),
                    advanced=True,
                ),
                Param(
                    "no_linearize",
                    ParamKind.BOOL,
                    "Skip web optimization.",
                    default=False,
                    cli=("--no-linearize",),
                    advanced=True,
                ),
            ),
            output_name="{stem}_optimized.pdf",
        ),
        Action(
            group="pdf",
            surfaces=WITH_WEB,
            name="compare",
            guide=(
                "Use for: finding which pages differ between two versions of a PDF. "
                "Changes nothing."
            ),
            summary="Compare two PDFs page by page.",
            operation=f"{OPS}:compare",
            params=(
                Param("file1", ParamKind.FILE, "First PDF.", kinds=(file_kinds.PDF,)),
                Param("file2", ParamKind.FILE, "Second PDF.", kinds=(file_kinds.PDF,)),
            ),
            danger=Danger.NONE,
        ),
    ),
)
