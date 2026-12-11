# MCP do Controle de Confinamento

`gmd_mcp_server.py` expõe o confinamento como ferramentas para IAs (Claude Code, Codex, Grok, Cursor), por stdio.
Tudo passa pela API de sincronização do aplicativo (`/api/sync`), então o que a IA lança aparece no app de todos,
assinado pelo usuário dono do token.

- `gmd_core.py`: as ferramentas e as regras. Só biblioteca padrão do Python.
- `gmd_mcp_server.py`: publica as ferramentas no protocolo MCP (precisa do pacote `mcp`).
- `gmd_cli.py`: as mesmas ferramentas por linha de comando (pedido JSON na entrada, resposta JSON na saída).
  É o que o Jarvis Comercial usa no WhatsApp; veja `jarvis-plugin/README.md`.

## Ferramentas

| Ferramenta | O que faz |
|---|---|
| `gmd_guia` | Explica o fluxo, as coleções, os campos e as regras. A IA deve ler primeiro. |
| `gmd_resumo` | Lotes ativos, negócios em aberto com saldo, cargas a caminho, manejos pendentes, itens e baias (com ids). |
| `gmd_listar` | Registros de uma coleção, com busca por texto. |
| `gmd_insumo_criar` | Novo item de estoque. |
| `gmd_negocio_insumo` | Compra ou venda combinada de insumo. |
| `gmd_negocio_gado` | Compra ou venda combinada de gado. |
| `gmd_carga` | Caminhão de um negócio, a caminho ou já chegado. Insumo que chega entra no estoque. |
| `gmd_chegada_gado` | Chegada de gado comprado: cria o lote (baia, dieta) e fecha a carga. Aceita os pesos um a um. |
| `gmd_pesagem` | Pesagem de um lote, pelo peso médio ou pela lista dos pesos um a um. |
| `gmd_manejo` | Agenda uma tarefa de manejo. |
| `gmd_editar` | Altera campos de negócios, cargas, manejos, itens, silos e baias. |

Fora de propósito: apagar registros, pagamentos, usuários e senhas. Estoque atual, GMD e custos continuam sendo calculados só no aplicativo.

## Configuração

1. Um usuário só para a IA, para ficar visível no app quem lançou (na VM, como usuário do serviço):
   `python -m server.manage criar-usuario assistente --nome "IA (assistente)" --papel membro`
2. O token dele (aparece uma única vez; no banco fica só o hash):
   `python -m server.manage criar-token assistente --aparelho "MCP"`
3. Grave o token em `~/.gmd-ia/token` (fora do repositório) na máquina onde a IA roda.
4. Registre no cliente MCP. Precisa de Python com o pacote `mcp`:

```json
"gmd": {
  "command": "C:/Users/Usuario/AppData/Local/Programs/Python/Python311/python.exe",
  "args": ["-X", "utf8", "C:/Users/Usuario/PycharmProjects/gmdconfinamentorural/mcp-server/gmd_mcp_server.py"]
}
```

| Variável | Padrão / função |
|---|---|
| `GMD_URL` | `https://ruralcafepainel.com.br/gmd/api/`. Para testar: `http://localhost:8765/api/` |
| `GMD_TOKEN_FILE` | `~/.gmd-ia/token` |
| `GMD_TOKEN` | Token direto, no lugar do arquivo |
| `GMD_SOMENTE_LEITURA` | `1` desliga todas as gravações |

Revogar o acesso da IA: `python -m server.manage redefinir-senha assistente` (revoga todas as sessões dele) ou
remover o membro pela tela Conta. `python -m server.manage listar-tokens` mostra as sessões ativas.

## Ao mudar o aplicativo

Coleção ou campo novo no `index.html` precisa ser refletido em `gmd_core.py`: `COLECOES`, o texto de `GUIA` e, se a
regra de carga e estoque mudar (`ligarCarga()` no app), a função `_entrada_da_carga()`. O WhatsApp (`jarvis-plugin/`) lê o catálogo
das ferramentas do próprio código (`gmd_cli.py`, ação `ferramentas`): ferramenta nova não precisa ser cadastrada lá.
Se ela só consulta, inclua o nome em `LEITURA` no `gmd_cli.py`; senão o Jarvis pede confirmação antes de usá-la.
