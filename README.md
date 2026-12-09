# Controle de Confinamento

Protótipo de aplicativo para controle de confinamento de gado de corte próprio.
Uma única página (`index.html`), sem dependências e sem etapa de build.

## Como rodar

Abra `index.html` no navegador, ou sirva a pasta:

```
python3 -m http.server 8000
```

e acesse `http://localhost:8000`.

## O que já existe

| Tela | Função |
|---|---|
| Resumo | Cabeças, GMD médio, custo da @ produzida, alertas, ocupação das baias |
| Lotes | Cadastro, ficha do lote, pesagens, encerramento |
| Trato | Previsto x fornecido, lançamento em kg, leitura de cocho (0 a 4), dieta em uso |
| Sanidade | Vacina, vermífugo, tratamento, morte, com custo |
| Compras | Compra de insumos, gado e outras despesas; estoque e custo médio |
| Custos | Custo por lote, @ produzida, margem se vendesse hoje, parâmetros |

## Dados

Tudo fica em um objeto `S`, gravado no `localStorage` do navegador (chave `confinamento-v1`).
Não há servidor: cada aparelho tem os seus próprios lançamentos.

| Coleção | Campos |
|---|---|
| `cfg` | `precoVenda` (R$/@), `rend` (% carcaça), `diaria` (R$/cab/dia), `alvoMS` (% do PV) |
| `baias` | `id`, `nome`, `cap` |
| `insumos` | `id`, `nome`, `ms` (%) |
| `dietas` | `id`, `nome`, `comp` [{`i` insumo, `p` % da matéria natural}] |
| `lotes` | `id`, `nome`, `baia`, `entrada`, `cab`, `pesoEnt`, `precoCompra`, `dieta`, `status`, `saida` |
| `pesagens` | `id`, `lote`, `data`, `peso` |
| `tratos` | `id`, `lote`, `data`, `kg`, `dieta` |
| `leituras` | `lote`, `data`, `nota` (0 a 4) |
| `sanidade` | `id`, `lote`, `data`, `tipo`, `produto`, `cab`, `custo` |
| `compras` | `id`, `i` (insumo), `data`, `t` (toneladas), `valor`, `forn` |
| `despesas` | `id`, `data`, `desc`, `valor` |

Datas em `AAAA-MM-DD`. Os dados iniciais vêm de `exemplo()` e são fictícios.

## Regras de cálculo

- GMD: (última pesagem - peso de entrada) / dias. Sem pesagem, o peso atual usa 1,4 kg/dia.
- Arrobas de entrada a 50% de rendimento; arrobas atuais pelo rendimento de `cfg.rend`.
- Custo da dieta: composição x custo médio das compras de cada insumo.
- Estoque: compras menos o consumo dos tratos, conforme a composição da dieta.
- Dias de estoque: estoque / consumo médio dos últimos 7 dias.
- Custo do lote: alimentação + sanidade + diária operacional + despesas gerais rateadas por cabeça-dia.

Todas ficam em `stats(l)`, `estoque()`, `dietaDe()` e `custoMedio()`.

## Pendências

- Decidir entre diária operacional fixa e lançamento de todas as despesas (hoje somam).
- Entrada de produção própria de silagem, separada de compra.
- Sistema real: banco de dados, login, uso sem internet com sincronização, consulta para sócios.
- Rendimento de entrada x saída distorce o custo da @ em lotes recém-chegados.
