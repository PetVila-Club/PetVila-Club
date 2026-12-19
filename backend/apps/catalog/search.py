"""Busca da loja (cabeçalho): entende categoria, marca, descrição, acento, plural e erro de digitação.

Pedido do Felipe (18/12/2026): a busca é o principal atalho da jornada. "ração" precisa achar as rações,
"alimentação" o departamento Alimentação, "brinquedo de corda" os brinquedos/mordedores de corda. Antes ela só
procurava o texto exato no nome do produto.

O catálogo da loja é pequeno (centenas de produtos), então a busca é feita em Python sobre o queryset já filtrado
da vitrine: sem extensão do Postgres (unaccent/trigram) e com as mesmas regras de visibilidade da loja.
"""

from __future__ import annotations

import difflib
import math
import re
import unicodedata

STOPWORDS = {
    "a", "o", "as", "os", "de", "da", "do", "das", "dos", "e", "em", "na", "no", "nas", "nos", "para", "pra", "pro",
    "com", "sem", "um", "uma", "uns", "umas", "por", "que", "meu", "minha", "seu", "sua", "cao", "caes", "cachorro",
    "cachorros", "dog", "dogs", "pet", "pets",
}

# Mesma coisa escrita de outro jeito: vale como a palavra exata.
SYNONYMS = [
    {"petisco", "snack", "bifinho"},
    {"shampoo", "xampu"},
    {"bola", "bolinha"},
    {"escova", "escovacao", "escovar"},
    {"recheavel", "recheio", "rechear"},
    {"pelucia", "pelucinha"},
]
# Ideias vizinhas: só entram quando a busca não acha nada com as palavras dela ("coleira" sem coleira na loja
# mostra guias e peitorais; "brinquedo de corda" acha o mordedor de corda). Não alargam uma busca que já acha.
RELATED = [
    {"racao", "comida", "alimento", "alimentacao", "alimentar"},
    {"brinquedo", "mordedor", "brincar"},
    {"banho", "shampoo", "xampu", "condicionador"},
    {"dente", "bucal", "dental", "halito", "escovacao"},
    {"coleira", "guia", "peitoral", "passeio"},
    {"comedouro", "pote", "tigela", "bebedouro"},
]


def _strip(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return text.lower()


def stem(word: str) -> str:
    """Plural/singular simples do português: rações→racao, mordedores→mordedor, brinquedos→brinquedo."""
    if len(word) <= 3:
        return word
    for suffix, repl in (("oes", "ao"), ("aes", "ao"), ("ais", "al"), ("eis", "el"), ("ns", "m")):
        if word.endswith(suffix):
            return word[: -len(suffix)] + repl
    if word.endswith("es") and word[-3] in "rzs":
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokens(text: str, *, keep_stopwords: bool = False) -> list[str]:
    words = re.findall(r"[a-z0-9]+", _strip(text))
    return [stem(w) for w in words if keep_stopwords or w not in STOPWORDS]


def _index(groups) -> dict[str, set[str]]:
    index: dict[str, set[str]] = {}
    for group in groups:
        stems = {stem(w) for w in group}
        for w in stems:
            index.setdefault(w, set()).update(stems - {w})
    return index


_SYN_INDEX = _index(SYNONYMS)
_REL_INDEX = _index(RELATED)


def _token_match(q: str, words: set[str], *, related: bool = False) -> float:
    """Quanto a palavra da busca casa com as palavras do produto: 1 exata, 0,95 sinônimo, 0,9 início, 0,85 erro leve.

    Com `related`, ideias vizinhas também contam (0,7).
    """
    if q in words:
        return 1.0
    if _SYN_INDEX.get(q, set()) & words:
        return 0.95
    if len(q) >= 3 and any(w.startswith(q) for w in words):
        return 0.9  # digitando: "rac" já acha "racao"
    if len(q) >= 5 and any(len(w) >= 5 and difflib.SequenceMatcher(None, q, w).ratio() >= 0.84 for w in words):
        return 0.85  # erro de digitação: "brinqedo", "cordaa"
    if related and _REL_INDEX.get(q, set()) & words:
        return 0.7
    return 0.0


def _product_fields(product) -> list[tuple[set[str], float]]:
    """Campos do produto com o peso de cada um: nome vale mais que categoria, que vale mais que descrição."""
    cats = product.store_categories() if product.category_id else []
    cat_names = [n for c in cats for n in (c.name, c.parent.name if c.parent_id else "")]
    skus = list(product.skus.all())
    return [
        (set(tokens(product.name)), 3.0),
        (set(tokens(" ".join(filter(None, cat_names)))), 2.0),
        (set(tokens(product.brand)), 2.0),
        (set(tokens(" ".join([product.short_description or ""] + [s.variant_name for s in skus]
                             + [t.name for s in skus for t in s.contains.all()]))), 1.2),
        (set(tokens(product.description or "")), 0.6),
        ({_strip(s.code) for s in skus}, 3.0),
    ]


def rank_products(products, query: str) -> list:
    """Produtos que casam com a busca, do mais ao menos relevante.

    Se algum produto casa com todas as palavras, só esses aparecem. Se nenhum casa com todas (ex.: "brinquedo de
    corda" sem nada que diga "brinquedo"), aparecem os que casam com alguma, com a palavra mais rara pesando mais.
    """
    q_tokens = list(dict.fromkeys(tokens(query)))
    if not q_tokens:
        q_tokens = list(dict.fromkeys(tokens(query, keep_stopwords=True)))
    if not q_tokens:
        return list(products)

    fields_by_product = [(p, _product_fields(p)) for p in products]
    n = max(len(fields_by_product), 1)

    def scores(related: bool):
        rows = []
        for product, fields in fields_by_product:
            rows.append((product, [max((_token_match(q, words, related=related) * weight for words, weight in fields),
                                       default=0.0) for q in q_tokens]))
        return rows

    # 1) casa com todas as palavras; 2) idem aceitando ideias vizinhas; 3) casa com alguma palavra, e a mais rara
    # (corda) pesa mais que a comum (brinquedo).
    for related in (False, True):
        rows = scores(related)
        full = [(p, sum(pt)) for p, pt in rows if all(s > 0 for s in pt)]
        if full:
            break
    if full:
        scored = full
    else:
        idf = [math.log(1 + n / (1 + sum(1 for _, pt in rows if pt[i] > 0))) for i in range(len(q_tokens))]
        scored = [(p, sum(s * idf[i] for i, s in enumerate(pt))) for p, pt in rows if any(s > 0 for s in pt)]
    scored.sort(key=lambda r: -r[1])
    return [p for p, _ in scored]


def match_categories(categories, query: str) -> tuple[object | None, list]:
    """Categorias da loja que a busca nomeia.

    Devolve (categoria para abrir direto, categorias relacionadas). Abre direto quando a busca é o nome de uma
    categoria ("alimentação", "ração seca", "mordedores de corda", "brinquedo de corda" → Mordedor de corda).
    Relacionadas: categorias cujo nome contém as palavras da busca ("ração" → Ração seca e Ração úmida).
    """
    q_tokens = set(tokens(query))
    if not q_tokens:
        return None, []
    exact, near, related = [], [], []
    for cat in categories:
        own = set(tokens(cat.name))
        if not own:
            continue
        parent = set(tokens(cat.parent.name)) if cat.parent_id else set()

        def same(a: set[str], b: set[str], index) -> bool:
            return len(a) == len(b) and all(({x} | index.get(x, set())) & b for x in a)

        if same(q_tokens, own, _SYN_INDEX) or same(q_tokens, own | parent, _SYN_INDEX) \
                or (q_tokens - parent and same(q_tokens - parent, own, _SYN_INDEX)):
            exact.append(cat)
        elif same(q_tokens, own, _REL_INDEX):
            near.append(cat)  # "brinquedo de corda" ~ "Mordedor de corda"; "comida" ~ "Alimentação"
        else:
            score = sum(_token_match(q, own | parent) for q in q_tokens) / len(q_tokens)
            if score >= 0.85:
                related.append((cat, score))
    related = [c for c, _ in sorted(related, key=lambda r: -r[1])]
    # Ideia vizinha só abre direto quando a busca não nomeia nenhuma categoria com as próprias palavras.
    if not exact and not related:
        exact = near
    else:
        related += near
    best = exact[0] if len(exact) == 1 else None
    return best, [c for c in exact if c is not best] + related
