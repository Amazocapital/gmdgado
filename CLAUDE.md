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
- Publicar na VM, criar domínio ou mexer no nginx só com pedido expresso do dono.
