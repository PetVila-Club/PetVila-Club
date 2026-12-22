"""Ajusta a DANFE Simplificada da Focus NFe para ocupar a etiqueta 10x15 da térmica.

O PDF da Focus vem em A4, com a nota no topo da folha. Como a impressora encaixa a página inteira na
etiqueta, a nota encolhe junto com a sobra em branco (Felipe, 22/12/2026). Aqui a sobra é cortada e o conteúdo é
ampliado, sem deformar e sem virar imagem: textos e código de barras continuam vetoriais.
"""

from __future__ import annotations

import io
import logging

import pypdfium2 as pdfium
from PIL import ImageOps
from pypdf import PdfReader, PdfWriter, Transformation
from pypdf.generic import RectangleObject

logger = logging.getLogger(__name__)

MM = 72 / 25.4
LABEL_WIDTH, LABEL_HEIGHT = 100 * MM, 150 * MM
MARGIN = 3 * MM  # respiro da borda e área livre do código de barras
ROTATE_GAIN = 1.2  # só deita a nota se ela ficar pelo menos 20% maior
INK = 40  # quanto um ponto precisa ser mais escuro que o branco (0 a 255) para contar como conteúdo
RENDER_SCALE = 2  # pixels por ponto na medição


def _content_boxes(pdf: bytes) -> list[tuple[float, float, float, float] | None]:
    """(esquerda, base, direita, topo) do que está impresso em cada página, em pontos. None se a página é branca."""
    boxes = []
    with pdfium.PdfDocument(pdf) as doc:
        for page in doc:
            height = page.get_height()
            image = page.render(scale=RENDER_SCALE).to_pil().convert("L")
            box = ImageOps.invert(image).point(lambda value: 255 if value > INK else 0).getbbox()
            boxes.append(box and (box[0] / RENDER_SCALE, height - box[3] / RENDER_SCALE,
                                  box[2] / RENDER_SCALE, height - box[1] / RENDER_SCALE))
    return boxes


def _transformation(box: tuple[float, float, float, float]) -> Transformation:
    left, bottom, right, top = box
    width, height = right - left, top - bottom
    room_w, room_h = LABEL_WIDTH - 2 * MARGIN, LABEL_HEIGHT - 2 * MARGIN
    upright = min(room_w / width, room_h / height)
    lying = min(room_w / height, room_h / width)
    move = Transformation().translate(-(left + right) / 2, -(bottom + top) / 2)
    if lying > upright * ROTATE_GAIN:
        move = move.rotate(90).scale(lying)
    else:
        move = move.scale(upright)
    return move.translate(LABEL_WIDTH / 2, LABEL_HEIGHT / 2)


def fit_to_label(pdf: bytes) -> bytes:
    """PDF em páginas de 100 x 150 mm com a nota ocupando a etiqueta. Se algo falhar, devolve o arquivo original."""
    try:
        source = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf)))
        for page in source.pages:
            page.transfer_rotation_to_content()
            # a medição usa a área visível; com a origem em zero as duas contas falam da mesma página
            visible = page.cropbox
            page.add_transformation(Transformation().translate(-visible.left, -visible.bottom))
            size = RectangleObject((0, 0, visible.width, visible.height))
            page.mediabox = page.cropbox = size
        upright = io.BytesIO()
        source.write(upright)

        output = PdfWriter()
        for page, box in zip(source.pages, _content_boxes(upright.getvalue())):
            if box is None:
                continue
            label = output.add_blank_page(LABEL_WIDTH, LABEL_HEIGHT)
            label.merge_transformed_page(page, _transformation(box))
        if not output.pages:
            return pdf
        result = io.BytesIO()
        output.write(result)
        return result.getvalue()
    except Exception:  # a nota pequena ainda serve; nunca impede a impressão
        logger.exception("Não foi possível ajustar a DANFE simplificada à etiqueta")
        return pdf
