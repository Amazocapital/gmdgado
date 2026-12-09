# Notas para o Claude

- Projeto: protótipo de controle de confinamento de gado de corte. Leia o `README.md` antes de mexer.
- Um único arquivo, `index.html`: CSS, HTML e JavaScript juntos, sem bibliotecas e sem build. Mantenha assim até o usuário pedir o sistema real.
- Interface e textos em português do Brasil. Layout de celular primeiro.
- Dados no `localStorage`, chave `confinamento-v1`. Ao mudar o formato, converta o que já está salvo (veja o bloco logo depois de `exemplo()`); não troque a chave.
- A página roda em sandbox quando publicada: não use `alert`, `confirm`, `prompt` nem downloads. Diálogos passam por `sheet()`.
- Cálculos ficam em `stats()`, `estoque()`, `dietaDe()` e `custoMedio()`. Depois de alterar, confira os números com os dados de exemplo.
- Os valores de exemplo são fictícios e a interface diz isso. Não os apresente como preços reais.
