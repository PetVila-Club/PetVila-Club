"""Estrutura dos três boxes do Club (briefing do Felipe, 01/12/2026; categorias revistas em 13/12/2026).

Valores de partida: tudo aqui fica editável no painel depois (categorias, vagas, quantidades, preços, tetos).
As quantidades são referência de curadoria e nunca são exibidas ao cliente; os tetos de custo são internos.
"""

# slug, nome, ordem, descrição, pode compor mais de um box
# Revisão de 13/12/2026 (Felipe): seis títulos de composição + "Cuidado e bem-estar" para a identidade do Care.
# Ponto de partida: nomes, descrições e boxes de cada categoria são editáveis em Configurações › Categorias.
KIT_CATEGORIES = [
    ("brinquedos", "Brinquedos", 10, "Bolinhas, cordas, pelúcias, interativos e recheáveis.", False),
    ("mordedor-resistente", "Mordedores resistentes", 20,
     "Mordedores que não são naturais: borracha, nylon, látex.", True),
    ("mordedor-natural", "Mordedores naturais", 21,
     "Ossos, chifres, traqueia e outros mastigáveis naturais desidratados.", True),
    ("higiene", "Higiene e limpeza", 30, "Shampoo, sabonete, lenço umedecido, refil de saquinho e afins.", False),
    ("complemento-alimentar", "Complementos alimentares", 31,
     "Alimentos úmidos, molhos e complementos para a refeição.", False),
    ("snack-natural", "Snacks naturais", 40, "Petiscos naturais e desidratados.", False),
    ("cuidado-bem-estar", "Cuidado e bem-estar", 41,
     "Pelos, pele e patas: escovas, condicionador, hidratante e afins.", False),
]

# Categorias de kit anteriores -> nova categoria. "mordedor" é decidido produto a produto (natural ou resistente)
# pela categoria do menu da loja; ver MORDEDOR_LEGACY. Revisar no painel: é um ponto de partida.
LEGACY_CATEGORY_MAP = {
    # antes de 01/12/2026
    "brinquedo": "brinquedos",
    "biobone": "mordedor-natural",
    "refeicao-natural": "complemento-alimentar",
    # três boxes de 01/12/2026
    "brinquedo-recreativo": "brinquedos",
    "brinquedo-interativo": "brinquedos",
    "brinquedo-recheavel": "brinquedos",
    "brinquedo-cognitivo": "brinquedos",
    "enriquecimento-ambiental": "brinquedos",
    "higiene-corporal": "higiene",
    "higiene-bucal": "higiene",
    "higiene-patas": "higiene",
    "higiene-cotidiana": "higiene",
    "alimento-umido": "complemento-alimentar",
    "snack-funcional": "snack-natural",
    "mastigavel-natural": "mordedor-natural",
}
# Mordedores da categoria antiga "mordedor": natural se o produto está em Mordedores › Natural no menu da loja.
MORDEDOR_LEGACY = "mordedor"
NATURAL_STORE_SLUGS = {"mordedor-natural"}

# Saem da composição dos boxes, mas os produtos continuam na loja.
OUT_OF_BOXES = {
    "snack-convencional": "Snacks convencionais (fora dos boxes)",
    "snack-padrao": "Snacks convencionais (fora dos boxes)",
}

TERMS = (
    "Assinatura mensal com cobrança recorrente no cartão de crédito e entrega todo mês. No Mensal não há fidelidade. "
    "No Trimestral, Semestral e Anual o valor mensal é menor e a assinatura tem fidelidade pelo período contratado: "
    "um pedido de cancelamento passa a valer no fim do período e as cobranças seguem até lá, ressalvado o direito de "
    "arrependimento em até 7 dias da contratação. No fim do período, a assinatura renova na mesma modalidade, salvo "
    "cancelamento pedido antes. A troca de box pode ser pedida a qualquer momento e vale a partir do próximo trimestre "
    "da assinatura, sem reiniciar o período contratado."
)
BENEFITS = "Frete grátis nas entregas do box e preço de membro na loja PetVila."

# preços mensais em centavos por modalidade (1 = Mensal, 3 = Trimestral, 6 = Semestral, 12 = Anual)
BOXES = {
    "happy": {
        "name": "Vila Happy", "tagline": "Para brincar.", "purpose": "Brincadeira e diversão", "sort": 1,
        "highlight": False, "max_cost_cents": 5500,
        "description": "Um box para brincar: brinquedos e um mordedor resistente para gastar energia e se divertir. "
                       "Brincadeira nova todo mês, escolhida para o jeito do seu cão.",
        "categories": ["brinquedos", "mordedor-resistente"],
        "slots": [
            ("Brinquedos", ["brinquedos"], 2),
            ("Mordedor resistente", ["mordedor-resistente"], 1),
        ],
        "prices": {1: 16990, 3: 15990, 6: 14990, 12: 13990},
    },
    "essential": {
        "name": "Vila Essential", "tagline": "Para a rotina.", "purpose": "O essencial do mês", "sort": 2,
        "highlight": False, "max_cost_cents": 6500,
        "description": "O essencial para o mês do seu cão: um item de higiene, um complemento alimentar e um "
                       "mordedor, escolhidos para o perfil dele.",
        "categories": ["higiene", "complemento-alimentar", "mordedor-natural", "mordedor-resistente"],
        "slots": [
            ("Higiene", ["higiene"], 1),
            ("Complemento alimentar", ["complemento-alimentar"], 1),
            ("Mordedor", ["mordedor-natural", "mordedor-resistente"], 1),
        ],
        "prices": {1: 19990, 3: 18990, 6: 17990, 12: 16990},
    },
    "care": {
        "name": "Vila Care", "tagline": "Para cuidar.", "purpose": "Pelos, mordedores e snacks naturais", "sort": 3,
        "highlight": True, "max_cost_cents": 7000,
        "description": "Cuidado com o seu cão: um item de cuidado e bem-estar, mordedor natural e snacks naturais, "
                       "escolhidos a partir do perfil dele.",
        "categories": ["cuidado-bem-estar", "mordedor-natural", "snack-natural"],
        "slots": [
            ("Cuidado e bem-estar", ["cuidado-bem-estar"], 1),
            ("Mordedor natural", ["mordedor-natural"], 1),
            ("Snacks naturais", ["snack-natural"], 2),
        ],
        "prices": {1: 22990, 3: 21990, 6: 20990, 12: 19990},
    },
}
COMMITMENT_OPTIONS = [1, 3, 6, 12]
