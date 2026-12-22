"""DANFE simplificada ajustada à etiqueta 10x15: corta a sobra em branco e amplia sem deformar."""

import io

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject, RectangleObject

from apps.fiscal.danfe_label import LABEL_HEIGHT, LABEL_WIDTH, MARGIN, _content_boxes, fit_to_label

A4 = (595, 842)


def make_pdf(page_size, *rects, rotate=0, origin=(0, 0)):
    """PDF com um retângulo preto por página (x, y, largura, altura); None é página em branco."""
    writer = PdfWriter()
    for rect in rects:
        page = writer.add_blank_page(*page_size)
        stream = DecodedStreamObject()
        if rect:
            x, y, w, h = rect
            stream.set_data(f"0 g {x + origin[0]} {y + origin[1]} {w} {h} re f".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
        page.mediabox = page.cropbox = RectangleObject((*origin, origin[0] + page_size[0], origin[1] + page_size[1]))
        if rotate:
            page.rotate(rotate)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def printed(pdf):
    page = PdfReader(io.BytesIO(pdf)).pages[0]
    assert (float(page.mediabox.width), float(page.mediabox.height)) == pytest.approx((LABEL_WIDTH, LABEL_HEIGHT), abs=0.1)
    left, bottom, right, top = _content_boxes(pdf)[0]
    assert left >= MARGIN - 1 and bottom >= MARGIN - 1
    assert right <= LABEL_WIDTH - MARGIN + 1 and top <= LABEL_HEIGHT - MARGIN + 1
    return right - left, top - bottom


@pytest.mark.parametrize("kwargs", [{}, {"rotate": 90}, {"rotate": 180}, {"origin": (30, -50)}])
def test_small_note_on_a4_fills_the_label(kwargs):
    # nota de 5 x 7 cm no canto da folha A4
    width, height = printed(fit_to_label(make_pdf(A4, (20, 620, 142, 198), **kwargs)))
    long_side, short_side = max(width, height), min(width, height)
    assert short_side == pytest.approx(LABEL_WIDTH - 2 * MARGIN, abs=2)
    assert long_side / short_side == pytest.approx(198 / 142, abs=0.03)  # sem deformar
    assert height > width


def test_wide_note_is_rotated_and_square_is_not():
    width, height = printed(fit_to_label(make_pdf(A4, (20, 700, 300, 120))))
    assert height > width and height == pytest.approx(LABEL_HEIGHT - 2 * MARGIN, abs=2)
    width, height = printed(fit_to_label(make_pdf(A4, (20, 600, 160, 150))))
    assert width > height


def test_blank_pages_are_dropped_and_bad_file_is_kept():
    result = fit_to_label(make_pdf(A4, (20, 620, 142, 198), None))
    assert len(PdfReader(io.BytesIO(result)).pages) == 1
    blank = make_pdf(A4, None)
    assert fit_to_label(blank) == blank
    assert fit_to_label(b"%PDF-1.4\nquebrado") == b"%PDF-1.4\nquebrado"
