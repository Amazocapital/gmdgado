# Notas para o Claude

- Projeto: controle de confinamento de gado de corte, offline primeiro, com sincronização. Leia o `README.md` antes de mexer.
- Front-end em um único arquivo, `index.html`: CSS, HTML e JavaScript juntos, sem bibliotecas e sem build. Mantenha assim.
- Interface e textos em português do Brasil. Layout de celular primeiro (barra inferior com 5 abas; coluna lateral a partir de 900 px). Respeite as áreas seguras do iPhone (`--st`, `--sb`).
- Dados no `localStorage`, chave `confinamento-v1`. Ao mudar o formato, converta o que já está salvo em `migrar()`; não troque a chave.
- Sincronização: toda coleção nova precisa entrar em `COLS` (no `index.html`) e na lista de coleções do servidor, e todo registro precisa de `id`. Ao acrescentar coleção, aumente `ESQ` (releitura completa nos aparelhos que atualizam). Não grave em `S` sem chamar `save()`.
- Ao mudar `sw.js` ou a lista de arquivos estáticos, troque `VERSAO` em `sw.js`.
- Não use `alert`, `confirm`, `prompt` nem downloads. Diálogos passam por `sheet()`; avisos curtos por `toast()`.
- Cálculos ficam em `stats()`, `estoque()`, `dietaDe()` e `custoMedio()`. Depois de alterar, confira os números com os dados de exemplo.
- Os valores de exemplo são fictícios e a interface diz isso. Não os apresente como preços reais.
- Servidor em `server/` (FastAPI + SQLite, Python 3.10 na VM). Testes: `python -m pytest server/tests -q`.
- MCP para IAs em `mcp-server/` (ferramentas `gmd_*`, veja o README de lá). Coleção, campo ou regra de carga e estoque que mudar no app precisa ser refletida nele. Para lançar dados em produção, use o MCP, não o banco direto.
- Jarvis Comercial (WhatsApp) em `jarvis-plugin/`: usa `mcp-server/gmd_cli.py` e só atende os números da lista que fica no servidor do Jarvis. Incluir ou tirar alguém dessa lista só com pedido expresso do dono. Testes: `node --test jarvis-plugin/tests/plugin.test.mjs`. O servidor do Jarvis se atualiza sozinho a cada 30 minutos pelo ramo `sistema-offline-sync` do GitHub (`jarvis-plugin/atualizar.mjs`): `git push` nesse ramo já publica no WhatsApp, então só envie o que passou nos testes. Ferramenta nova do MCP aparece lá sem mexer no plugin (catálogo `ferramentas` do `gmd_cli.py`).
- Publicar na VM, criar domínio ou mexer no nginx só com pedido expresso do dono.
