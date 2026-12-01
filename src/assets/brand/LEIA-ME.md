# Assets oficiais da marca

| Arquivo            | Usado em                                                  |
| ------------------ | --------------------------------------------------------- |
| `logo-petvila.svg` | Header, Footer, páginas internas (cor herdada do `tone`)  |
| `caixas-petvila-foto.png` | Foto oficial das caixas (render de 01/12/2026), recortada. Versões web em `public/img/caixas-petvila-{560,1120}.webp`, usadas no Hero e em O Club via `BoxPhoto.astro` (e na loja, em `frontend/public/img`) |
| `cao-petvila.svg`  | Primeiros da Vila: o cão em traço da caixa (cor herdada do `color`) |
| `vila-panorama.svg` | Manifesto: fileira de casinhas (2 telas de largura) percorrida no scroll; gerada por `scripts/vila-panorama.py` |

O logo atual foi vetorizado do print do brand book. Ao receber o vetor oficial,
substitua o arquivo mantendo um único `<path>` (ou vários) com `fill="currentColor"`
e rode `node scripts/brand-icons.mjs` para regenerar favicon e imagem de compartilhamento.

As artes das caixas foram vetorizadas do print da embalagem (06/10/2026): o cão foi
contornado do traço original; "petvila" e "club." reaproveitam o `logo-petvila.svg`; a frase
foi convertida em curvas na Bricolage Grotesque 800 (aproximação da fonte da caixa). Entram na
página pelo componente `BrandArt.astro`. Ao receber os arquivos da embalagem, troque pelos oficiais.

Fotografias e ilustrações: veja `docs/assets.md`.
