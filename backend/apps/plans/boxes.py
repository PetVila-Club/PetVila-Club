"""Estrutura dos três boxes do Club (briefing do Felipe, 01/12/2026).

Valores de partida: tudo aqui fica editável no painel depois (categorias, vagas, quantidades, preços, tetos).
As quantidades são referência de curadoria e nunca são exibidas ao cliente; os tetos de custo são internos.
"""

# slug, nome, ordem
KIT_CATEGORIES = [
    # Vila Happy
    ("brinquedo-recreativo", "Brinquedos recreativos", 10),
    ("brinquedo-interativo", "Brinquedos interativos", 11),
    ("brinquedo-recheavel", "Brinquedos recheáveis", 12),
    ("brinquedo-cognitivo", "Brinquedos de estímulo cognitivo", 13),
    ("enriquecimento-ambiental", "Enriquecimento ambiental", 14),
    # Vila Essential
    ("higiene-corporal", "Higiene corporal", 20),
    ("higiene-bucal", "Higiene bucal", 21),
    ("higiene-patas", "Higiene das patas", 22),
    ("higiene-cotidiana", "Higiene cotidiana", 23),
    ("alimento-umido", "Alimentos úmidos", 24),
    ("snack-convencional", "Snacks convencionais", 25),
    # Vila Care
    ("mordedor", "Mordedores", 30),
    ("snack-natural", "Snacks naturais", 31),
    ("snack-funcional", "Snacks funcionais", 32),
    ("complemento-alimentar", "Complementos alimentares", 33),
    ("mastigavel-natural", "Mastigáveis naturais", 34),
]

# Categorias de kit anteriores -> nova categoria. Revisar no painel: é um ponto de partida.
LEGACY_CATEGORY_MAP = {
    "brinquedo": "brinquedo-recreativo",
    "biobone": "mordedor",
    "snack-padrao": "snack-convencional",
    "refeicao-natural": "alimento-umido",
    "higiene": "higiene-cotidiana",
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
        "name": "Vila Happy", "tagline": "Para brincar.", "purpose": "Diversão e enriquecimento ambiental", "sort": 1,
        "highlight": False, "max_cost_cents": 5500,
        "description": "Uma seleção para o entretenimento e o estímulo físico, sensorial e cognitivo do seu cão. "
                       "Brincadeira nova todo mês, escolhida para o jeito dele.",
        "categories": ["brinquedo-recreativo", "brinquedo-interativo", "brinquedo-recheavel", "brinquedo-cognitivo",
                       "enriquecimento-ambiental"],
        "slots": [
            ("Brinquedo interativo", ["brinquedo-interativo", "brinquedo-recheavel"], 1),
            ("Brinquedo recreativo", ["brinquedo-recreativo"], 1),
            ("Brinquedo de estímulo sensorial ou cognitivo", ["brinquedo-cognitivo", "enriquecimento-ambiental"], 1),
        ],
        "prices": {1: 16990, 3: 15990, 6: 14990, 12: 13990},
    },
    "essential": {
        "name": "Vila Essential", "tagline": "Para a rotina.", "purpose": "Higiene, alimentação e rotina", "sort": 2,
        "highlight": False, "max_cost_cents": 6500,
        "description": "Os essenciais de cuidado do dia a dia, escolhidos para deixar a rotina com o seu cão mais "
                       "prática e completa.",
        "categories": ["higiene-corporal", "higiene-bucal", "higiene-patas", "higiene-cotidiana", "alimento-umido",
                       "snack-convencional"],
        "slots": [
            ("Higiene", ["higiene-corporal", "higiene-bucal", "higiene-patas", "higiene-cotidiana"], 2),
            ("Snack convencional", ["snack-convencional"], 2),
            ("Alimento úmido", ["alimento-umido"], 1),
        ],
        "prices": {1: 19990, 3: 18990, 6: 17990, 12: 16990},
    },
    "care": {
        "name": "Vila Care", "tagline": "Para cuidar.", "purpose": "Cuidado, nutrição e bem-estar", "sort": 3,
        "highlight": True, "max_cost_cents": 7000,
        "description": "Uma curadoria especial para o bem-estar do seu cão: mastigação, snacks naturais e "
                       "complementação alimentar, escolhidos a partir do perfil dele.",
        "categories": ["mordedor", "snack-natural", "snack-funcional", "complemento-alimentar", "mastigavel-natural"],
        "slots": [
            ("Mordedor", ["mordedor", "mastigavel-natural"], 1),
            ("Snack natural", ["snack-natural"], 2),
            ("Complemento alimentar", ["complemento-alimentar"], 1),
            ("Snack natural funcional", ["snack-funcional"], 1),
        ],
        "prices": {1: 22990, 3: 21990, 6: 20990, 12: 19990},
    },
}
COMMITMENT_OPTIONS = [1, 3, 6, 12]
