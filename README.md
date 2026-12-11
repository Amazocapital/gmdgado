# Controle de Confinamento

Aplicativo para controle de confinamento de gado de corte próprio. Funciona sem internet no celular
(Android e iPhone) e no computador, e sincroniza com a equipe quando há conexão.

- `index.html`: o aplicativo inteiro (CSS, HTML e JavaScript), sem bibliotecas e sem etapa de build.
- `sw.js`, `manifest.webmanifest`, `icons/`, `fonts/`: o que faz dele um aplicativo instalável que abre offline (PWA).
- `server/`: servidor de sincronização (FastAPI + SQLite). Veja `server/README.md`.
- `mcp-server/`: servidor MCP para IAs consultarem e lançarem dados (negócios, cargas, manejo). Veja `mcp-server/README.md`.
- `jarvis-plugin/`: plugin do Jarvis Comercial (WhatsApp) para as pessoas habilitadas pelo dono consultarem e lançarem dados. Veja `jarvis-plugin/README.md`.
- `tools/gerar_icones.py`: refaz os ícones.

## Como rodar

Com sincronização (aplicativo + API na mesma porta), a partir da raiz:

```
python -m uvicorn server.app:app --port 8765
```

e acesse `http://localhost:8765`. Sem o servidor não é possível entrar: o login é obrigatório.

Instalar no celular: Android (Chrome) menu ⋮ > "Instalar aplicativo"; iPhone (Safari) Compartilhar > "Adicionar à Tela de Início".
A instalação e o uso offline exigem HTTPS (ou `localhost`).

## O que já existe

| Tela | Função |
|---|---|
| Resumo | Cabeças, GMD médio, custo da @ produzida, alertas, ocupação das baias |
| Lotes | Cadastro, ficha do lote, pesagens, previsão de abate, troca de baia, venda parcial e final, trato por dia, relatório de fechamento |
| Trato | Previsto x fornecido, lançamento em kg, leitura de cocho (0 a 4), dieta em uso |
| Sanidade | Vacina, vermífugo, tratamento, morte, com custo |
| Estoque | Estoque geral de alimentos, medicamentos e outros itens; entradas, saídas diretas, custo médio, valor parado; compra de gado e outras despesas |
| Negócios e cargas | Compra ou venda combinada (insumo ou gado), cargas com placa, motorista, nota e peso, situação "a caminho" ou "chegou", saldo a receber; o negócio se encerra sozinho quando a última carga completa o combinado (insumo em kg com folga de 3%); pré-contrato para copiar, imprimir/salvar em PDF ou enviar por link para a outra parte assinar pelo celular (`assinar.html`) |
| Silagem | Silos, ensilagens (área, toneladas, custo), abertura e saldo por silo |
| Manejo | Agenda de tarefas (pesagem, vacinação, apartação, embarque), pendências no Resumo |
| Simular | Simulador de compra: preços de boi magro, milho, proteinado, sal e remédio, GMD e venda; mostra a sobra por cabeça e no lote |
| Custos | Custo por lote, @ produzida, margem se vendesse hoje, parâmetros, backup dos dados |
| Conta | Entrar, convite, equipe e níveis de acesso (dono, membro, tratador, consulta), instalar no celular |

## Dados

Tudo fica em um objeto `S`, gravado no `localStorage` do aparelho (chave `confinamento-v1`). O aparelho sempre lê e grava
ali primeiro, por isso funciona sem internet.

## Sincronização

- Login obrigatório: sem conta ativa no aparelho, a única tela é a de entrada (`telaEntrar()`); não há mais modo "só neste aparelho". Ao sair, os dados do confinamento são apagados do aparelho.
- Com conta (tela Conta): login por pessoa; todos os membros veem o mesmo confinamento. O dono recebe um código de convite
  para a equipe. Criar um confinamento novo exige a chave de instalação do servidor (`GMD_SETUP_KEY`).
- Estado da sincronização em `Y` (chave `confinamento-sync`): token, usuário, confinamento, última revisão recebida (`rev`)
  e a fila `out` (`"coleção/id"` -> hora da alteração).
- `save()` compara `S` com a última foto (`SH`) e põe na fila o que mudou; nenhuma tela precisa avisar. `sync()` envia a
  fila e recebe as alterações dos outros em `POST /api/sync`. Roda ao salvar, ao voltar a conexão, ao reabrir o
  aplicativo e a cada 30 segundos.
- Conflito: por registro, vale a alteração mais recente (hora do aparelho). Exclusão também sincroniza.
- Coleção nova: além de `COLS` e do servidor, aumente `ESQ` no `index.html`. O aparelho que atualiza relê tudo do servidor, porque a versão antiga descartava as coleções que não conhecia.
- Entrada de estoque de carga tem id `cg_` + id da carga, e o lote de gado recebido tem `lt_` + id da carga: dois aparelhos que recebem a mesma carga offline chegam ao mesmo registro. Depois de cada sincronização completa, `reconciliar()` refaz essas entradas pelo negócio e pela carga que ficaram valendo.
- Todo registro sincronizado precisa de `id`. `S.sim` (simulador) não sincroniza.
- Com conta, "restaurar backup" e "voltar ao exemplo" ficam desligados, porque apagariam os dados da equipe.
- Ao entrar num confinamento que já tem dados, o que havia no aparelho é guardado em `confinamento-antes-de-entrar`.

| Coleção | Campos |
|---|---|
| `cfg` | `precoVenda` (R$/@), `rend` (% carcaça no abate), `diaria` (R$/cab/dia), `alvoMS` (% do PV), `pesoAlvo` (kg), `diasAlvo` (dias de cocho) |
| `baias` | `id`, `nome`, `cap` |
| `insumos` | `id`, `nome`, `ms` (%), `cat` (Alimento, Medicamento, Outro), `un` (kg, dose, frasco, litro, unidade) |
| `dietas` | `id`, `nome`, `comp` [{`i` insumo, `p` % da matéria natural}] |
| `lotes` | `id`, `nome`, `baia`, `entrada`, `cab`, `pesoEnt`, `precoCompra`, `dieta`, `status`, `saida`, `venda` {`cab`, `peso`, `rend`, `preco`}, `parciais` [{`id`, `data`, `cab`, `peso`, `rend`, `preco`}], `pesosEnt` (pesos de entrada um a um, kg; opcional, `pesoEnt` é a média) |
| `pesagens` | `id`, `lote`, `data`, `peso`, `pesos` (um a um, kg; opcional, `peso` é a média) |
| `tratos` | `id`, `lote`, `data`, `kg`, `dieta` |
| `leituras` | `id` (`lote_data`), `lote`, `data`, `nota` (0 a 4) |
| `sanidade` | `id`, `lote`, `data`, `tipo`, `produto`, `cab`, `custo`, `i` e `q` (item e quantidade baixados do estoque, opcionais) |
| `compras` | `id`, `i` (item), `data`, `q` (quantidade na unidade do item; kg para alimentos), `valor`, `forn`, `origem` (Compra ou Produção própria) |
| `saidas` | `id`, `i` (item), `q`, `data`, `lote` (id do lote, `geral` ou `perda`) |
| `despesas` | `id`, `data`, `desc`, `valor` |
| `negocios` | `id`, `tipo` (Compra, Venda), `obj` (insumo, gado), `status` (aberto, encerrado, cancelado), `data`, `parte`, `doc`, `tel`, `entrega`, `local`, `pag`, `obs`; insumo: `i`, `qt`, `emb` (kg por unidade), `pu` (R$ por unidade); gado: `desc`, `cab`, `peso`, `preco` (R$/@) |
| `cargas` | `id`, `neg` (negócio), `st` (transito, chegou), `data` (chegada ou previsão), `placa`, `mot`, `nf`, `q` (kg, unidade do item ou cabeças; no insumo em kg é o peso de descarga, ou o de saída enquanto não descarregou), `qNf` (peso de saída, só insumo em kg), `frete` e `descarga` (R$ pagos à parte, em qualquer carga), `obs`, `compra` (entrada de estoque criada), `lote` e `peso` (gado) |
| `silos` | `id`, `nome`, `i` (item do estoque), `cap` (t), `abertura` |
| `manejos` | `id`, `tipo`, `data` (marcado para), `lote` (vazio = geral), `desc`, `resp`, `feito` (data), `obs` |

Campos extras: `compras.carga` (entrada criada por uma carga; só se edita pela carga), `compras.silo` e `compras.area` (ensilagem), `lotes.carga`,
`cfg.nome`, `cfg.doc` e `cfg.cidade` (dados do dono para o pré-contrato).
| `sim` | Últimos valores digitados no simulador (veja `simPadrao()`) |

Datas em `AAAA-MM-DD`. Os dados iniciais vêm de `exemplo()` e são fictícios.
Dados salvos por versões anteriores passam por `migrar()` ao carregar e ao restaurar um backup.

Lançamentos de pesagem, trato, sanidade, insumo, saída e despesa podem ser editados (`ACT.editar`) e excluídos (`ACT.excluir`) pela interface.
O backup (tela Custos) copia o objeto `S` como texto; sem conta, permite restaurar em outro aparelho.

## Regras de cálculo

- GMD: (última pesagem - peso de entrada) / dias. Sem pesagem, o peso atual usa 1,4 kg/dia.
- Arrobas de entrada a 50% de rendimento. O rendimento sobe em linha reta até `cfg.rend` ao longo de `cfg.diasAlvo` dias de cocho.
- Lote vendido: peso, rendimento, preço e cabeças vêm de `lote.venda`, e o resultado passa a ser o realizado.
- Previsão de abate: dias para chegar a `cfg.pesoAlvo` no GMD atual.
- Custo da dieta: composição x custo médio das compras de cada insumo.
- Estoque: entradas menos trato (pela composição da dieta), saídas diretas e uso em sanidade. Só o que sai vira custo; o saldo fica com valor pelo custo médio.
- Saída direta para um lote entra no custo dele; saída `geral` ou `perda` é rateada por cabeça-dia junto com as despesas.
- Conferência: valor usado dos insumos + despesas + sanidade manual = soma de alimentação, fornecido direto, rateio e sanidade dos lotes.
- Dias de estoque: estoque / consumo médio dos últimos 7 dias.
- Custo do lote: alimentação + sanidade + custo fixo diário (`cfg.diaria`, para o que não é lançado) + despesas gerais rateadas por cabeça-dia.

- Simulador: `simCalc()`, independente dos lotes e do estoque. Boi magro a peso ÷ 30; insumos por saco e consumo por cabeça/dia.
- Negócio: saldo = combinado menos cargas que chegaram (`negInfo()`). A carga de compra de insumo que chega vira entrada de estoque pelo peso de descarga (`q`) ao preço do negócio, mais frete e descarga (`ligarCarga()`, `extraCarga()`); o peso de saída (`qNf`) só mostra a quebra. A de gado cria o lote com o preço do negócio, e o frete e a descarga dela somam na compra do lote (`stats().fre`). Venda não mexe no estoque: frete e carregamento do embarque ficam registrados no negócio.
- Silagem: o consumo do item sai primeiro do que não está em silo e depois dos silos abertos, pela ordem de abertura (`silosInfo()`).

Todas ficam em `stats(l)`, `estoque()`, `dietaDe()` e `custoMedio()`; as novas em `negInfo()`, `ligarCarga()` e `silosInfo()`.

## Produção

- Endereço: https://ruralcafepainel.com.br/gmd/ (VM `ruralcafe-production-v2`, serviço `gmd-confinamento`, porta interna 8031).
- Código em `/opt/gmd-confinamento/app`, banco em `/var/lib/gmd-confinamento/gmd.sqlite3`, backup diário em `/var/lib/gmd-confinamento/backups` (14 dias).
- Configuração em `/etc/gmd-confinamento.env` (inclui a chave de instalação `GMD_SETUP_KEY`).
- nginx: bloco "GMD" dentro de `/etc/nginx/sites-available/cotacoes-rural`.
- O endereço é provisório, dentro do domínio do painel. O ideal é um endereço próprio (ex.: `gmd.` em um dos domínios): exige criar o registro DNS no registro.br, depois certificado e novo APK.
- Atualizar: `git archive` do commit -> `/tmp/gmd-deploy.tgz` na VM -> script de instalação (troca `app/`, reinicia o serviço).

## Android

Projeto em `android/` (Trusted Web Activity que abre o endereço de produção). APK para instalar direto:
https://ruralcafepainel.com.br/gmd/confinamento.apk. A chave de assinatura fica fora do repositório, na pasta
`.gmd-android` do usuário do Windows (faça backup: sem ela não dá para atualizar o aplicativo). Veja `android/README.md`.
iPhone: instalar pelo Safari (Compartilhar > Adicionar à Tela de Início).

## Pendências

- Endereço próprio (DNS) no lugar do caminho `/gmd/` do painel.
- Lojas: Play Store (o `.aab` já é gerado) e App Store (exige Mac e conta Apple).
- Esconder custos do tratador também no servidor (hoje é só na interface).
- Editar a composição de uma dieta e excluir cadastros (baia, item, dieta, lote).
