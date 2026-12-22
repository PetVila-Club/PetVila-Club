# Impressora de etiquetas: a etiqueta sai sozinha depois da NF-e

A etiqueta 10x15 do Melhor Envio sai direto na impressora térmica da expedição, sem janela de impressão. Quem faz a
ponte entre o /admin (no navegador) e a impressora é o **QZ Tray**, um programa gratuito e de código aberto que fica
rodando no computador ligado à impressora (Mac ou Windows).

## Como funciona

1. A expedição é conferida e a NF-e é emitida (à mão ou sozinha na conferência).
2. A Focus avisa que a nota foi **autorizada**.
3. Com **Comprar a etiqueta sozinha** ligado, a loja compra a etiqueta no Melhor Envio com a chave da nota e a
   transportadora que o cliente escolheu no checkout. O valor sai do saldo da carteira do Melhor Envio.
4. Com **Mandar para a impressora** ligado, a etiqueta entra na fila de impressão.
   Com **Imprimir a DANFE simplificada logo depois da etiqueta** ligado (padrão), a DANFE da NF-e entra em seguida e
   sai em uma segunda etiqueta. Vale só para NF-e real emitida pela Focus.
5. O /admin aberto no computador da expedição olha a fila a cada 10 segundos, baixa o arquivo (PDF ou ZPL) e manda
   para a térmica pelo QZ Tray.

Se o computador estiver desligado ou o QZ Tray fechado, a etiqueta espera na fila e sai quando o /admin abrir de
novo. Se a impressão falhar (sem papel, impressora desligada), a etiqueta fica como "Falhou", aparece um alerta e
dá para clicar em **Reimprimir**. Na expedição de cada envio há também o botão **Imprimir na térmica**.

Tudo fica em **/admin › Expedição › Impressora** (gestor e operação). As opções do automático só o gestor muda.

## Instalar (uma vez, no computador da expedição)

1. Ligue a térmica pelo **cabo USB** e instale o driver que vem com ela. Confira que ela aparece nas impressoras do
   computador (no Mac: Ajustes do Sistema › Impressoras e Scanners) com papel 100 x 150 mm.
2. Baixe e instale o QZ Tray em <https://qz.io/download/>. Ele abre sozinho e fica perto do relógio.
3. No /admin › Expedição › Impressora, um gestor clica em **Gerar certificado da PetVila** (só na primeira vez).
4. Clique em **Baixar override.crt** e copie o arquivo para a pasta do QZ Tray:
   - Mac: Finder › Aplicativos › QZ Tray › botão direito › Mostrar conteúdo do pacote › Contents › Resources.
     O Mac pede a senha do computador para colar ali.
   - Windows: `C:\Program Files\QZ Tray`.
5. Feche o QZ Tray (ícone perto do relógio › Exit) e abra de novo.
6. Volte à aba Impressora, clique em **Tentar de novo**, escolha a térmica e marque **Este computador imprime as
   etiquetas da fila**.
7. Clique em **Imprimir teste**. Na primeira vez o QZ Tray pergunta se confia na PetVila: marque
   **Remember this decision** e clique em **Allow**. Depois disso não pergunta mais.
8. Ligue **Comprar a etiqueta sozinha quando a NF-e for autorizada** se quiser o fluxo todo automático.

Deixe uma aba do /admin aberta nesse computador. No canto da tela aparece "Impressora pronta".

## Certificado e segurança

- O QZ Tray só imprime sem perguntar quando o pedido vem assinado por um certificado em que ele confia (o
  override.crt). O servidor assina cada pedido; a chave privada nunca sai do servidor e não aparece no /admin.
- O par é gerado pelo /admin e guardado no banco. Se preferir deixar fora do banco, coloque no `.env` da VPS
  `QZ_TRAY_CERTIFICATE` e `QZ_TRAY_PRIVATE_KEY` (PEM, quebras de linha como `\n`): eles têm prioridade.
- Gerar outro certificado invalida o override.crt antigo: troque o arquivo no computador da expedição.

## Formato

- **PDF** (padrão): funciona com qualquer térmica que tenha driver. A etiqueta é ajustada a 100 x 150 mm.
- **ZPL**: só para térmicas compatíveis com Zebra (linguagem própria da impressora, sai mais nítida e rápida).

O arquivo vem do Melhor Envio (`/me/imprimir/{pdf|zpl}/{id}`). O botão "Abrir etiqueta" continua abrindo o link de
impressão do Melhor Envio no navegador, como alternativa manual.

A **DANFE simplificada** (modelo etiqueta) vem pronta da Focus NFe em PDF (`GET /v2/nfe/{ref}/danfe_etiqueta.pdf`), seja
qual for o formato escolhido para a etiqueta, e o servidor corta
a sobra em branco e amplia a nota para ocupar a etiqueta de 100 x 150 mm (`apps/fiscal/danfe_label.py`). No documento fiscal de cada
expedição há os botões **Baixar DANFE simplificada** e **Imprimir DANFE na térmica**.
