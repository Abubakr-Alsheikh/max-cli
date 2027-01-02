import html
from pathlib import Path
from typing import Any

from max_cli.common.work_progress import report

# inspect_pdf looks for text on this many pages; none means a scan.
TEXT_CHECK_PAGES = 3
POINTS_PER_INCH = 72
STAMP_FONT_SIZE = 60
STAMP_WIDTH = 0.9  # of the page


def find_pdfs(folder: Path) -> list[Path]:
    """PDFs directly inside `folder`, in natural order ("2" before "10").

    Skips names starting with "." or "_", which are hidden or temp files.
    """
    from max_cli.common.utils import natural_sort_key

    pdfs = [
        path
        for path in folder.iterdir()
        if path.is_file()
        and path.suffix.lower() == ".pdf"
        and not path.name.startswith((".", "_"))
    ]
    return sorted(pdfs, key=lambda path: natural_sort_key(path.name))


class PDFEngine:
    """
    Core logic for PDF manipulation using PyMuPDF and Pillow.
    """

    def merge_pdfs(self, input_paths: list[Path], output_path: Path) -> int:
        """
        Combines multiple PDF files into one.
        Returns the total number of pages in the merged document.
        """
        import pymupdf

        result_pdf = pymupdf.open()
        total_pages = 0

        for path in input_paths:
            if not path.exists():
                raise FileNotFoundError(f"File not found: {path}")

            try:
                with pymupdf.open(path) as src:
                    result_pdf.insert_pdf(src)
                    total_pages += src.page_count
            except Exception as e:
                raise RuntimeError(f"Failed to merge '{path.name}': {e}") from e

        result_pdf.save(output_path, garbage=4, deflate=True)
        result_pdf.close()

        return total_pages

    def compress_pdf(
        self, input_path: Path, output_path: Path, dpi: int = 150, quality: int = 80
    ) -> int:
        """
        Compresses a PDF by rasterizing pages to JPEG and rebuilding the PDF.
        Returns the number of pages processed.
        """
        import io

        import pymupdf
        from PIL import Image

        if not input_path.exists():
            raise FileNotFoundError(f"File not found: {input_path}")

        try:
            doc = pymupdf.open(input_path)
        except Exception as exc:
            raise ValueError(f"Could not open PDF: {input_path.name}") from exc

        # One page at a time: a long PDF's pages don't fit in memory together.
        with doc, pymupdf.open() as compressed:
            for page in doc.pages():
                pix = page.get_pixmap(dpi=dpi, alpha=False)
                picture = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                jpeg = io.BytesIO()
                picture.save(jpeg, "JPEG", quality=quality, optimize=True)
                points = POINTS_PER_INCH / dpi
                new_page = compressed.new_page(
                    width=pix.width * points, height=pix.height * points
                )
                new_page.insert_image(new_page.rect, stream=jpeg.getvalue())
            page_count = len(compressed)
            if not page_count:
                raise ValueError(
                    f"PDF '{input_path.name}' was empty or could not be read."
                )
            compressed.save(output_path, garbage=3, deflate=True)
        return page_count

    def bundle_pdfs(
        self,
        input_paths: list[Path],
        output_path: Path,
        compress: bool = True,
        dpi: int = 150,
        quality: int = 80,
    ) -> dict[str, Any]:
        """Merge PDFs into one file and optionally compress it.

        The merge goes to a hidden temp file next to `output_path`, so a
        failure never leaves a half-written bundle at the target path.
        Returns the output size, the combined input size and the page count.
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)
        temp_merged = output_path.parent / f".tmp_{output_path.stem}_merged.pdf"
        try:
            self.merge_pdfs(input_paths, temp_merged)
            if compress:
                self.compress_pdf(temp_merged, output_path, dpi, quality)
            else:
                temp_merged.replace(output_path)
        finally:
            temp_merged.unlink(missing_ok=True)

        return {
            "output_path": output_path,
            "output_size": output_path.stat().st_size,
            "input_size": sum(path.stat().st_size for path in input_paths),
            "page_count": self.get_page_count(output_path),
        }

    def split_pdf(self, input_path: Path, output_path: Path, page_ranges: str) -> int:
        """
        Extracts specific pages from a PDF.
        page_ranges example: "1-5,8,11-15" (1-based indexing for user, converted to 0-based).
        """
        import pymupdf

        doc = pymupdf.open(input_path)
        new_doc = pymupdf.open()

        pages_to_keep: set[int] = set()
        parts = page_ranges.split(",")

        for part in parts:
            part = part.strip()
            if "-" in part:
                start, end = map(int, part.split("-"))
                pages_to_keep.update(range(start - 1, end))
            else:
                pages_to_keep.add(int(part) - 1)

        sorted_pages = sorted(list(pages_to_keep))

        if any(p >= len(doc) or p < 0 for p in sorted_pages):
            raise ValueError(f"Page range out of bounds. Doc has {len(doc)} pages.")

        for p_idx in sorted_pages:
            new_doc.insert_pdf(doc, from_page=p_idx, to_page=p_idx)

        new_doc.save(output_path)
        count = len(new_doc)
        new_doc.close()
        doc.close()
        return count

    def inspect_pdf(self, input_path: Path) -> dict[str, Any]:
        """What a PDF holds, read without changing it.

        Keys: encrypted, pages, title, author, width_pt, height_pt,
        form_fields, has_text (text on any of the first few pages).
        A locked PDF gives only `encrypted`. Raises RuntimeError for a file
        PyMuPDF can't open.
        """
        import pymupdf

        try:
            doc = pymupdf.open(input_path)
        except (pymupdf.FileDataError, RuntimeError, ValueError) as e:
            raise RuntimeError(f"Couldn't read this PDF: {e}") from e
        with doc:
            if doc.needs_pass:
                return {"encrypted": True}
            first = doc[0] if doc.page_count else None
            metadata = doc.metadata or {}
            return {
                "encrypted": False,
                "pages": doc.page_count,
                "title": (metadata.get("title") or "").strip(),
                "author": (metadata.get("author") or "").strip(),
                "width_pt": first.rect.width if first else None,
                "height_pt": first.rect.height if first else None,
                # is_form_pdf is the field count, or False without a form.
                "form_fields": int(doc.is_form_pdf or 0),
                "has_text": any(
                    page.get_text().strip()
                    for page in doc.pages(0, min(TEXT_CHECK_PAGES, doc.page_count))
                ),
            }

    def get_page_count(self, input_path: Path) -> int:
        """Returns the total number of pages in a PDF."""
        import pymupdf

        with pymupdf.open(input_path) as doc:
            return doc.page_count

    def split_by_range(
        self,
        input_path: Path,
        output_path: Path,
        start: int = 1,
        end: int = -1,
        keep: bool = True,
    ) -> int:
        """
        Extract or remove a range of pages.

        Args:
            input_path: Source PDF
            output_path: Destination PDF
            start: Start page (1-based, inclusive)
            end: End page (1-based, inclusive, -1 for last page)
            keep: If True, keep the range; If False, remove the range

        Returns:
            Number of pages in output
        """
        import pymupdf

        with pymupdf.open(input_path) as doc:
            total_pages = doc.page_count

            if end == -1 or end > total_pages:
                end = total_pages

            if start < 1 or start > end or end > total_pages:
                raise ValueError(
                    f"Invalid range: {start}-{end}. Document has {total_pages} pages."
                )

            start_idx = start - 1
            end_idx = end - 1

            new_doc = pymupdf.open()

            if keep:
                for p_idx in range(start_idx, end_idx + 1):
                    new_doc.insert_pdf(doc, from_page=p_idx, to_page=p_idx)
            else:
                for p_idx in range(total_pages):
                    if p_idx < start_idx or p_idx > end_idx:
                        new_doc.insert_pdf(doc, from_page=p_idx, to_page=p_idx)

            new_doc.save(output_path)
            count = len(new_doc)
            new_doc.close()

        return count

    def split_into_chunks(
        self,
        input_path: Path,
        output_dir: Path,
        chunk_size: int = 10,
    ) -> list[Path]:
        """
        Split a PDF into multiple files of chunk_size pages each.

        Args:
            input_path: Source PDF
            output_dir: Directory for output files
            chunk_size: Number of pages per chunk

        Returns:
            List of output file paths
        """
        import pymupdf

        with pymupdf.open(input_path) as doc:
            total_pages = doc.page_count
            stem = input_path.stem

            output_files = []

            for chunk_num in range(0, total_pages, chunk_size):
                new_doc = pymupdf.open()

                start_idx = chunk_num
                end_idx = min(chunk_num + chunk_size, total_pages)

                for p_idx in range(start_idx, end_idx):
                    new_doc.insert_pdf(doc, from_page=p_idx, to_page=p_idx)

                chunk_start = chunk_num + 1
                chunk_end = end_idx
                output_name = f"{stem}_p{chunk_start}-{chunk_end}.pdf"
                output_path = output_dir / output_name

                new_doc.save(output_path)
                new_doc.close()
                output_files.append(output_path)

        return output_files

    def watermark_pdf(
        self,
        input_path: Path,
        output_path: Path,
        text: str = "DRAFT",
        opacity: float = 0.3,
        rotation: int = 45,
    ) -> None:
        """Lay the text over the centre of every page. It wraps and shrinks to
        fit the page, in any script."""
        import pymupdf

        longest_word = max((len(word) for word in text.split()), default=1)
        with pymupdf.open(input_path) as doc:
            for page in doc.pages():
                width = page.rect.width * STAMP_WIDTH
                font_size = min(STAMP_FONT_SIZE, width / longest_word)
                content = (
                    f'<div style="font-family: sans-serif; font-size: {font_size}px;'
                    ' text-align: center; color: #808080">'
                    f"{html.escape(text)}</div>"
                )
                left = page.rect.x0 + (page.rect.width - width) / 2
                box = pymupdf.Rect(left, page.rect.y0, left + width, page.rect.y1)
                # The text goes to the top of its box: measure it on a spare
                # page, then move the box down to centre it.
                with pymupdf.open() as spare:
                    trial = spare.new_page(
                        width=page.rect.width, height=page.rect.height
                    )
                    room, _ = trial.insert_htmlbox(trial.rect & box, content)
                box.y0 += max(0, room) / 2
                page.insert_htmlbox(box, content, opacity=opacity)
            doc.save(output_path)

    def set_password(self, input_path: Path, output_path: Path, password: str) -> None:
        """
        Encrypts the PDF with a user password.
        """
        import pymupdf

        doc = pymupdf.open(input_path)
        perm = int(
            pymupdf.PDF_PERM_ACCESSIBILITY
            | pymupdf.PDF_PERM_PRINT
            | pymupdf.PDF_PERM_COPY
        )
        doc.save(
            output_path,
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw=password,
            permissions=perm,
        )
        doc.close()

    def extract_assets(
        self, input_path: Path, output_dir: Path, extract_images: bool = True
    ) -> int:
        """
        Rips images out of the PDF and saves them to a folder. An image
        used on several pages (a logo) is saved once, named after the first.
        Returns count of extracted items.
        """
        import pymupdf

        doc = pymupdf.open(input_path)
        count = 0
        saved: set[int] = set()

        if extract_images:
            for page_index in range(len(doc)):
                page = doc[page_index]
                image_list = page.get_images()

                for img_index, img in enumerate(image_list):
                    xref = img[0]
                    if xref in saved:
                        continue
                    saved.add(xref)
                    base_image = doc.extract_image(xref)
                    image_bytes = base_image["image"]
                    ext = base_image["ext"]

                    filename = f"page{page_index + 1}_img{img_index + 1}.{ext}"
                    (output_dir / filename).write_bytes(image_bytes)
                    count += 1

        doc.close()
        return count

    def ocr_pdf(self, input_path: Path, output_path: Path, lang: str = "eng") -> str:
        """
        Extract text from PDF using OCR (requires pytesseract and Tesseract installed).

        Args:
            input_path: Input PDF file
            output_path: Output text file (or None to return text only)
            lang: Language code (e.g., 'eng', 'deu', 'fra', 'eng+deu')

        Returns:
            Extracted text
        """
        import io

        import pymupdf
        from PIL import Image

        try:
            import pytesseract
        except ImportError as exc:
            raise RuntimeError(
                "pytesseract is not installed. Install with: pip install max-cli[ocr]\n"
                "Also requires Tesseract OCR installed on your system."
            ) from exc

        if not input_path.exists():
            raise FileNotFoundError(f"File not found: {input_path}")

        doc = pymupdf.open(input_path)
        full_text = []

        for page_num in range(len(doc)):
            page = doc[page_num]
            pix = page.get_pixmap(dpi=300)
            img_data = pix.tobytes("ppm")
            img = Image.open(io.BytesIO(img_data))

            text = pytesseract.image_to_string(img, lang=lang)
            full_text.append(f"--- Page {page_num + 1} ---\n{text}")
            report((page_num + 1) / len(doc))

        doc.close()

        result_text = "\n\n".join(full_text)

        if output_path:
            output_path.write_text(result_text, encoding="utf-8")

        return result_text

    def extract_form_data(self, input_path: Path) -> dict[str, str]:
        """
        Extract data from PDF form fields.

        Returns:
            Dictionary mapping field names to their values
        """
        import pymupdf

        if not input_path.exists():
            raise FileNotFoundError(f"File not found: {input_path}")

        doc = pymupdf.open(input_path)
        form_data: dict[str, str] = {}

        for page in doc.pages():
            widgets = page.widgets()
            for widget in widgets:
                if widget.field_name and widget.field_value:
                    form_data[widget.field_name] = widget.field_value

        doc.close()
        return form_data

    def fill_form(
        self, input_path: Path, output_path: Path, field_values: dict[str, str]
    ) -> None:
        """
        Fill PDF form fields with provided values.

        Args:
            input_path: Source PDF with form
            output_path: Output PDF file
            field_values: Dictionary mapping field names to values
        """
        import pymupdf

        if not input_path.exists():
            raise FileNotFoundError(f"File not found: {input_path}")

        with pymupdf.open(input_path) as doc:
            missing = set(field_values)
            for page in doc.pages():
                for widget in page.widgets():
                    if widget.field_name in field_values:
                        widget.field_value = field_values[widget.field_name]
                        widget.update()
                        missing.discard(widget.field_name)
            if missing:
                raise ValueError(f"The form has no field {', '.join(sorted(missing))}.")
            doc.save(output_path)

    def flatten_form(self, input_path: Path, output_path: Path) -> None:
        """
        Flatten PDF form (convert fields to regular content).
        """
        import pymupdf

        if not input_path.exists():
            raise FileNotFoundError(f"File not found: {input_path}")

        with pymupdf.open(input_path) as doc:
            doc.bake(annots=False, widgets=True)
            doc.save(output_path)

    def optimize_pdf(
        self,
        input_path: Path,
        output_path: Path,
        remove_unused: bool = True,
        compress_images: bool = True,
        linearize: bool = True,
    ) -> None:
        """
        Optimize PDF by removing unused objects, compressing images, and linearizing.

        Args:
            input_path: Source PDF
            output_path: Output PDF file
            remove_unused: Remove unused objects
            compress_images: Compress images
            linearize: Create web-optimized (linearized) PDF
        """
        import pymupdf

        if not input_path.exists():
            raise FileNotFoundError(f"File not found: {input_path}")

        doc = pymupdf.open(input_path)

        if remove_unused:
            garbage = 4
        else:
            garbage = 0

        deflate = compress_images
        clean = linearize

        doc.save(
            output_path,
            garbage=garbage,
            deflate=deflate,
            clean=clean,
        )
        doc.close()

    def compare_pdfs(self, path1: Path, path2: Path) -> dict[str, Any]:
        """
        Compare two PDFs and generate a diff report.

        Returns:
            Dictionary with comparison results
        """
        import pymupdf

        if not path1.exists():
            raise FileNotFoundError(f"File not found: {path1}")
        if not path2.exists():
            raise FileNotFoundError(f"File not found: {path2}")

        doc1 = pymupdf.open(path1)
        doc2 = pymupdf.open(path2)

        result: dict[str, Any] = {
            "file1": path1.name,
            "file2": path2.name,
            "pages_equal": True,
            "differences": [],
        }

        if len(doc1) != len(doc2):
            result["pages_equal"] = False
            result["differences"].append(
                f"Page count differs: {len(doc1)} vs {len(doc2)}"
            )

        min_pages = min(len(doc1), len(doc2))

        for i in range(min_pages):
            page1 = doc1[i]
            page2 = doc2[i]

            text1 = page1.get_text()
            text2 = page2.get_text()

            if text1 != text2:
                result["pages_equal"] = False
                result["differences"].append(f"Page {i + 1}: Text content differs")

            pix1 = page1.get_pixmap()
            pix2 = page2.get_pixmap()

            if (pix1.width, pix1.height) == (pix2.width, pix2.height):
                # Scans hold no text: only the picture tells them apart.
                if text1 == text2 and pix1.samples != pix2.samples:
                    result["pages_equal"] = False
                    result["differences"].append(f"Page {i + 1}: Looks different")
            else:
                result["pages_equal"] = False
                result["differences"].append(
                    f"Page {i + 1}: Dimensions differ ({pix1.width}x{pix1.height} vs {pix2.width}x{pix2.height})"
                )

        doc1.close()
        doc2.close()

        return result


def _pdf_merge_executor(task: "TaskItem") -> dict[str, Any]:
    from pathlib import Path

    engine = PDFEngine()
    payload = task.payload
    inputs = [Path(p) for p in payload.get("input_paths", [])]
    output = Path(payload["output_path"])

    pages = engine.merge_pdfs(inputs, output)
    return {
        "output_path": str(output),
        "output_files": [str(output)],
        "total_pages": pages,
        "message": f"Merged {len(inputs)} files ({pages} pages)",
    }


def _pdf_compress_executor(task: "TaskItem") -> dict[str, Any]:
    from pathlib import Path

    engine = PDFEngine()
    payload = task.payload
    inp = Path(payload["input_path"])
    output = Path(payload.get("output_path", inp.parent / f"{inp.stem}_compressed.pdf"))
    dpi = payload.get("dpi", 150)
    quality = payload.get("quality", 75)

    pages = engine.compress_pdf(inp, output, dpi, quality)
    return {
        "output_path": str(output),
        "output_files": [str(output)],
        "page_count": pages,
        "message": f"Compressed: {inp.name} ({pages} pages)",
    }


from max_cli.core.engines.task_queue import (  # noqa: E402
    TaskItem,
    TaskType,
    register_executor,
)

register_executor(TaskType.PDF_MERGE, _pdf_merge_executor)
register_executor(TaskType.PDF_COMPRESS, _pdf_compress_executor)
