# Importador de fotos de produtos

Onde: `/admin/produtos/fotos` (Produtos › Importar fotos). Quem usa: gestor, operação e curadoria.

## Como funciona

1. Arraste várias fotos (até 60 por vez). O navegador lê o código de barras de cada foto, se aparecer, e reduz
   fotos grandes de celular para no máximo 2400 px antes de enviar.
2. Para cada foto o sistema sugere um produto, nesta ordem:
   - **Código de barras na foto** ou **EAN no nome do arquivo** (comparado ao EAN/GTIN do SKU): 100%.
   - **SKU no nome do arquivo** (ex.: `PV-012-frente.jpg`): 95%.
   - **Nome do arquivo parecido com o nome do produto** (ex.: `biscoito-de-frango.jpg`): 50 a 90%.
   - **Rótulo lido pela IA** (quando `ANTHROPIC_API_KEY` está configurada): para fotos sem sugestão segura.
3. Cada foto mostra o produto sugerido, de onde veio a sugestão e a confiança. Verde = pronta para publicar,
   amarelo = conferir, vermelho = sem produto. Dá para trocar o produto (busca por nome, marca, SKU ou EAN).
4. Marque várias (ou "Marcar as prontas para publicar") e escolha como entram na galeria:
   como foto principal, depois das fotos atuais, ou substituindo as atuais. Depois, **Publicar**.
   Cada produto aceita até 5 fotos; o que não couber volta com o aviso na própria foto.

Foto repetida (mesmo arquivo) é ignorada enquanto estiver na lista ou publicada.

## Ligar a leitura do rótulo pela IA

Sem a chave, o importador funciona com nome do arquivo e código de barras, e as fotos com nome de câmera
(IMG_1234) ficam para escolher à mão.

1. Crie uma chave em https://console.anthropic.com (API Keys). O uso é cobrado por foto lida, na conta da API
   (separado da assinatura do Claude).
2. Na VPS, em `/opt/petvila/.env`, adicione `ANTHROPIC_API_KEY=sk-ant-...` e recrie o backend
   (`docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d backend`).
3. Opcional: `PHOTO_VISION_MODEL` troca o modelo (padrão `claude-haiku-5-5`, o mais barato; `claude-opus-5-5` lê melhor rótulos pequenos ou tortos e custa umas 40 vezes mais).

A foto vai reduzida (1280 px) junto com a lista de produtos ativos (nome, marca, variantes e EAN).

## Descrições pelo rótulo

Onde: `/admin/produtos/descricoes` (Produtos › Descrições pelo rótulo). Precisa da `ANTHROPIC_API_KEY`.

1. Publique as fotos da frente e do verso de cada produto pelo Importar fotos (o verso traz ingredientes, níveis de
   garantia, modo de usar e conservação).
2. Na aba, veja os produtos sem descrição, marque vários e clique em **Ler rótulo**. A IA lê até 5 fotos de cada
   produto e sugere marca, resumo, descrição (com ingredientes, modo de usar etc., só o que estiver no rótulo) e
   conservação. O que não deu para ler aparece em "Faltou ler".
3. Revise e edite ao lado do texto atual. Marque vários e **Aplicar**: trocando o texto atual ou só nos campos vazios.
