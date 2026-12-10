# Confinamento pelo WhatsApp (Jarvis Comercial)

Plugin do OpenClaw (`rural-confinamento`) para o Jarvis Comercial, que roda no servidor Windows do Jarvis (perfil
`bot`, estado em `C:/Users/rural/.openclaw-bot`). Dá ao agente a ferramenta `confinamento`: consultar e lançar
negócios, cargas, manejo e itens, **só para os números que o dono habilitou**.

## Como funciona

- `confinamento.mjs`: a ferramenta. A identidade é o número real do remetente, vindo do OpenClaw; nome, texto ou
  mensagem encaminhada não autorizam. Só vale em conversa privada (grupo não). Quem não está na lista nem enxerga
  a ferramenta. Lançamento exige `confirmado=true`, depois de a pessoa confirmar o resumo.
- `ponte.mjs`: chama `mcp-server/gmd_cli.py` (mesmas regras do MCP) com o pedido pela entrada padrão.
- `resposta.mjs`: o agente público troca respostas com preço fora da tabela de café. Depois de uma chamada
  autorizada da ferramenta, a resposta àquele número passa sem esse filtro por 10 minutos.
- `install.mjs`: liga tudo no OpenClaw, com backup em `.openclaw-bot/backups/rural-confinamento-*`.

O que é criado leva na observação "[Lançado pelo Jarvis a pedido de Fulano]", porque no aplicativo todos os
lançamentos do Jarvis aparecem com o mesmo usuário. Cada chamada fica em `~/.gmd-ia/auditoria.jsonl` (quem, qual
ação, deu certo ou não; sem os dados).

## Pessoas habilitadas

Arquivo `C:/Users/rural/.gmd-ia/whatsapp.json`, fora do repositório, relido a cada chamada (não precisa reiniciar):

```json
{
  "python": "C:/Python314/python.exe",
  "usuarios": [
    { "nome": "Fulano", "telefones": ["+5533999990000", "+553399990000"] }
  ]
}
```

Liste as duas formas do número (com e sem o nono dígito): o plugin não adivinha. Tirar a pessoa do arquivo corta o
acesso na hora. Arquivo ausente ou inválido = ninguém habilitado. Incluir ou tirar alguém só com pedido do dono.

O token do confinamento fica em `C:/Users/rural/.gmd-ia/token` (usuário `jarvis` do aplicativo, papel membro).
Novo token: na VM, `python -m server.manage criar-token jarvis --aparelho "Jarvis WhatsApp"`.

## Instalar ou atualizar

1. Levar o repositório para `C:/Users/rural/gmdconfinamentorural` (Git).
2. `node --test jarvis-plugin/tests/plugin.test.mjs`
3. `node jarvis-plugin/install.mjs` mostra o que mudaria; `--apply` grava.
4. `openclaw --profile bot config validate`, reiniciar a tarefa "OpenClaw Gateway (bot)" e conferir
   `openclaw --profile bot gateway call rural.confinamento.health --params '{"checkApi":true}' --json`.

O instalador depende do plugin de contratos já instalado (a exceção do filtro entra ao lado da dele) e recusa
versões desconhecidas do módulo de envio do WhatsApp. Atualização do OpenClaw pode desfazer o ajuste no módulo:
rode o instalador de novo e revise se ele recusar. Para desfazer, restaure os arquivos do backup pelo
`manifest.json`, conferindo se outra pessoa mexeu neles depois.

## Limites

Não apaga registros, não faz pagamento, não mexe em usuários e não recebe gado comprado (cria lote; é no
aplicativo). Não dá acesso a nenhum outro sistema do Jarvis.
