import pytest
from PIL import Image

from max_cli.core.engines.pdf_engine import PDFEngine


class TestPDFEngine:
    """Tests for PDF manipulation operations."""

    def test_merge_pdfs(self, tmp_path):
        """Test merging multiple PDFs into one."""
        pdf1 = tmp_path / "doc1.pdf"
        pdf2 = tmp_path / "doc2.pdf"

        img1 = Image.new("RGB", (200, 200), color="red")
        img2 = Image.new("RGB", (200, 200), color="blue")

        img1.save(pdf1, "PDF")
        img2.save(pdf2, "PDF")

        output = tmp_path / "merged.pdf"

        engine = PDFEngine()
        result = engine.merge_pdfs([pdf1, pdf2], output)

        assert output.exists()
        assert result == 2

    def test_merge_pdfs_nonexistent_file(self, tmp_path):
        """Test that merging fails gracefully with missing files."""
        nonexistent = tmp_path / "missing.pdf"
        output = tmp_path / "output.pdf"

        engine = PDFEngine()

        with pytest.raises(FileNotFoundError):
            engine.merge_pdfs([nonexistent], output)

    def test_compress_pdf(self, dummy_pdf, tmp_path):
        """Test PDF compression."""
        output = tmp_path / "compressed.pdf"

        engine = PDFEngine()
        result = engine.compress_pdf(dummy_pdf, output, dpi=72, quality=50)

        assert output.exists()
        assert result == 1

    def test_compress_pdf_nonexistent(self, tmp_path):
        """Test compression with nonexistent file."""
        nonexistent = tmp_path / "missing.pdf"
        output = tmp_path / "output.pdf"

        engine = PDFEngine()

        with pytest.raises(FileNotFoundError):
            engine.compress_pdf(nonexistent, output)

    def test_split_pdf(self, dummy_pdf_multi, tmp_path):
        """Test splitting PDF by page ranges."""
        output = tmp_path / "split.pdf"

        engine = PDFEngine()
        result = engine.split_pdf(dummy_pdf_multi, output, "1-2")

        assert output.exists()
        assert result == 2

    def test_split_pdf_invalid_range(self, dummy_pdf_multi, tmp_path):
        """Test splitting with invalid page range."""
        output = tmp_path / "split.pdf"

        engine = PDFEngine()

        with pytest.raises(ValueError):
            engine.split_pdf(dummy_pdf_multi, output, "10-20")

    def test_get_page_count(self, dummy_pdf_multi):
        """Test getting page count from PDF."""
        engine = PDFEngine()
        count = engine.get_page_count(dummy_pdf_multi)

        assert count == 3

    def test_split_by_range(self, dummy_pdf_multi, tmp_path):
        """Test splitting by range."""
        output = tmp_path / "range.pdf"

        engine = PDFEngine()
        result = engine.split_by_range(dummy_pdf_multi, output, start=1, end=2)

        assert output.exists()
        assert result == 2

    def test_split_by_range_invalid(self, dummy_pdf, tmp_path):
        """Test splitting with invalid range."""
        output = tmp_path / "range.pdf"

        engine = PDFEngine()

        with pytest.raises(ValueError):
            engine.split_by_range(dummy_pdf, output, start=5, end=10)

    def test_split_into_chunks(self, dummy_pdf_multi, tmp_path):
        """Test splitting PDF into chunks."""
        output_dir = tmp_path / "chunks"
        output_dir.mkdir()

        engine = PDFEngine()
        result = engine.split_into_chunks(dummy_pdf_multi, output_dir, chunk_size=2)

        assert len(result) == 2
        assert all(p.exists() for p in result)

    def test_watermark_pdf(self, dummy_pdf, tmp_path):
        """Test adding watermark to PDF."""
        output = tmp_path / "watermarked.pdf"

        engine = PDFEngine()
        engine.watermark_pdf(dummy_pdf, output, text="DRAFT", opacity=0.5)

        assert output.exists()

    def test_set_password(self, dummy_pdf, tmp_path):
        """Test setting password protection on PDF."""
        output = tmp_path / "protected.pdf"

        engine = PDFEngine()
        engine.set_password(dummy_pdf, output, password="test123")

        assert output.exists()

    def test_extract_assets(self, dummy_pdf, tmp_path):
        """Test extracting images from PDF."""
        output_dir = tmp_path / "assets"
        output_dir.mkdir()

        engine = PDFEngine()
        result = engine.extract_assets(dummy_pdf, output_dir)

        assert isinstance(result, int)


def _pdf(path, draw):
    import pymupdf

    with pymupdf.open() as doc:
        draw(doc.new_page())
        doc.save(path)
    return path


def _text_field(page):
    import pymupdf

    widget = pymupdf.Widget()
    widget.field_name, widget.field_value = "name", "Ann"
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.rect = pymupdf.Rect(50, 50, 250, 80)
    page.add_widget(widget)


def test_flatten_turns_fields_into_content(tmp_path):
    import pymupdf

    form = _pdf(tmp_path / "form.pdf", _text_field)
    PDFEngine().flatten_form(form, tmp_path / "flat.pdf")
    with pymupdf.open(tmp_path / "flat.pdf") as doc:
        assert not list(doc[0].widgets())
        assert "Ann" in doc[0].get_text()


def test_fill_names_a_field_the_form_lacks(tmp_path):
    form = _pdf(tmp_path / "form.pdf", _text_field)
    with pytest.raises(ValueError, match="no field nmae"):
        PDFEngine().fill_form(form, tmp_path / "out.pdf", {"nmae": "Bob"})
    assert not (tmp_path / "out.pdf").exists()


def test_compare_sees_two_different_scans(tmp_path):
    red, blue = (
        _pdf(
            tmp_path / f"{name}.pdf",
            lambda page, fill=fill: page.draw_rect(page.rect, fill=fill),
        )
        for name, fill in (("red", (1, 0, 0)), ("blue", (0, 0, 1)))
    )
    result = PDFEngine().compare_pdfs(red, blue)
    assert not result["pages_equal"]
    assert result["differences"] == ["Page 1: Looks different"]
    assert PDFEngine().compare_pdfs(red, red)["differences"] == []


@pytest.mark.parametrize(
    "text",
    ["DRAFT", "CONFIDENTIAL", "X" * 40, "DO NOT COPY THIS PAGE", "\u0633\u0631\u064a"],
)
def test_a_stamp_fits_the_page(tmp_path, text):
    import pymupdf

    page_pdf = _pdf(tmp_path / "a.pdf", lambda page: None)
    PDFEngine().watermark_pdf(page_pdf, tmp_path / "b.pdf", text=text)
    with pymupdf.open(tmp_path / "b.pdf") as doc:
        pix = doc[0].get_pixmap()
        rows = [
            y
            for y in range(pix.height)
            if pix.samples[y * pix.stride : (y + 1) * pix.stride].strip(b"\xff")
        ]
        marks = [
            x
            for y in rows
            for x in range(pix.width)
            if pix.pixel(x, y) != (255, 255, 255)
        ]
    assert abs((rows[0] + rows[-1]) / 2 - pix.height / 2) < 25
    assert min(marks) > 20 and max(marks) < pix.width - 20
    assert abs((min(marks) + max(marks)) / 2 - pix.width / 2) < 10


def test_an_image_on_every_page_is_ripped_once(tmp_path, dummy_image):
    """A logo in the header came out once per page."""
    import pymupdf

    source = tmp_path / "report.pdf"
    with pymupdf.open() as doc:
        logo = 0
        for _ in range(3):
            page = doc.new_page()
            logo = page.insert_image((0, 0, 50, 50), filename=dummy_image, xref=logo)
        doc.save(source)
    folder = tmp_path / "images"
    folder.mkdir()

    assert PDFEngine().extract_assets(source, folder) == 1
    assert [path.stem for path in folder.iterdir()] == ["page1_img1"]
