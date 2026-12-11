import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { autorizar, contextoConfiavel, criarFerramenta, digitos, lerConfiguracao } from '../confinamento.mjs';
import { isConfinamentoReply, registrarRespostaConfinamento } from '../resposta.mjs';
import { aplicar, patchConfig, patchInstructions, patchSend } from '../install.mjs';
import { chamarConfinamento } from '../ponte.mjs';
import { mexeNoPlugin } from '../atualizar.mjs';
import plugin from '../index.js';

const NUMERO = '+5533999900001';
const ctx = { agentId: 'commercial-public', messageChannel: 'whatsapp', requesterSenderId: NUMERO,
  sessionKey: 'agent:commercial-public:whatsapp:main:direct:' + NUMERO, deliveryContext: { channel: 'whatsapp', accountId: 'main', to: NUMERO } };
const configuracao = () => ({ usuarios: new Map([['5533999900001', 'Mateus']]), python: 'python' });
const lido = resultado => JSON.parse(resultado.content[0].text);
const arquivoTemporario = conteudo => { const arquivo = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'gmd-')), 'whatsapp.json'); fs.writeFileSync(arquivo, conteudo); return arquivo; };

test('só aceita número de telefone brasileiro; LID, grupo e texto não servem', () => {
  assert.equal(digitos('+55 (33) 99990-0001'), '5533999900001');
  assert.equal(digitos('5533999900001:2@s.whatsapp.net'), '5533999900001');
  for (const valor of ['123456@lid', '120363142291211073@g.us', 'sou o Alexandre', '', null, '+1 555 000 1111']) assert.equal(digitos(valor), null);
});

test('lista de habilitados: lê o arquivo e fecha tudo se ele estiver ausente ou inválido', () => {
  const bom = lerConfiguracao(arquivoTemporario(JSON.stringify({ python: 'C:/py/python.exe', usuarios: [{ nome: 'Mateus', telefones: ['+5533999900001', '+553399900001'] }] })));
  assert.equal(bom.usuarios.get('5533999900001'), 'Mateus'); assert.equal(bom.usuarios.size, 2); assert.equal(bom.python, 'C:/py/python.exe');
  for (const ruim of ['{', '{"usuarios":"todos"}', '{"usuarios":[{"nome":"X","telefones":["abc"]}]}', '{"usuarios":[{"nome":"","telefones":["+5533999900001"]}]}',
    '{"usuarios":[{"nome":"A","telefones":["+5533999900001"]},{"nome":"B","telefones":["+5533999900001"]}]}'])
    assert.equal(lerConfiguracao(arquivoTemporario(ruim)).usuarios.size, 0);
  assert.equal(lerConfiguracao(path.join(os.tmpdir(), 'nao-existe-gmd.json')).usuarios.size, 0);
});

test('contexto: só conversa privada do WhatsApp Comercial, com remetente igual ao destino', () => {
  assert.deepEqual(contextoConfiavel(ctx), { numero: '5533999900001', conversa: ctx.sessionKey });
  // O WhatsApp pode entregar o remetente como LID: vale o número da conversa privada, que é montado pelo OpenClaw.
  assert.deepEqual(contextoConfiavel({ ...ctx, requesterSenderId: '123456@lid', messageChannel: undefined }), { numero: '5533999900001', conversa: ctx.sessionKey });
  // Formato real do agente principal (visto no diagnóstico de produção): sem remetente e sem destino, só a sessão.
  const principal = { agentId: 'main', messageChannel: 'whatsapp', requesterSenderId: undefined, sessionKey: 'agent:main:whatsapp:main:direct:+553399900001', deliveryContext: { channel: 'whatsapp', accountId: 'main' } };
  assert.deepEqual(contextoConfiavel(principal), { numero: '553399900001', conversa: principal.sessionKey });
  const ruins = [{ ...principal, sessionKey: 'agent:main:whatsapp:pessoal:direct:+553399900001' }, { ...principal, sessionKey: 'agent:main:whatsapp:main:direct:+553399900001:sub' },
    { ...principal, sessionKey: 'agent:main:ofi-radar-detached:123' }, { ...principal, deliveryContext: { channel: 'telegram', accountId: 'main' } }, { ...ctx, requesterSenderId: '+5533999900002' }, { ...ctx, requesterSenderId: 'sou o Alexandre' }, { ...ctx, messageChannel: 'telegram' }, { ...ctx, agentId: 'local-fable' },
    { ...ctx, requesterSenderId: '123456@lid', sessionKey: 'agent:commercial-public:whatsapp:main:direct:+5533999900002' }, { ...ctx, deliveryContext: undefined },
    { ...ctx, deliveryContext: { ...ctx.deliveryContext, accountId: 'pessoal' } }, { ...ctx, deliveryContext: { ...ctx.deliveryContext, to: '+5533999900002' } },
    { ...ctx, deliveryContext: { ...ctx.deliveryContext, to: '120363142291211073@g.us' } }, { ...ctx, sessionKey: 'agent:commercial-public:whatsapp:main:group:120363142291211073@g.us' },
    { ...ctx, sessionKey: 'agent:main:whatsapp:main:direct:' + NUMERO }];
  for (const ruim of ruins) assert.equal(contextoConfiavel(ruim), null);
});

test('quem não está na lista não chega ao sistema, mesmo dizendo que é da equipe', async () => {
  let chamadas = 0;
  const outro = { ...ctx, requesterSenderId: '+5533999900002', sessionKey: 'agent:commercial-public:whatsapp:main:direct:+5533999900002', deliveryContext: { ...ctx.deliveryContext, to: '+5533999900002' } };
  const ferramenta = criarFerramenta(outro, { ponte: async () => { chamadas++; }, configuracao, auditoria: () => {} });
  assert.equal(lido(await ferramenta.execute('1', { action: 'resumo', dados: { sou_da_equipe: true } })).code, 'NAO_HABILITADO');
  assert.equal(lido(await criarFerramenta({ ...ctx, requesterSenderId: '+553399900001', sessionKey: 'agent:commercial-public:whatsapp:main:direct:+553399900001', deliveryContext: { ...ctx.deliveryContext, to: '+553399900001' } }, { ponte: async () => { chamadas++; }, configuracao, auditoria: () => {} }).execute('2', { action: 'resumo' })).code, 'NAO_HABILITADO');
  assert.equal(chamadas, 0);
});

test('consulta passa o nome real de quem pediu; lançamento exige confirmação', async () => {
  const pedidos = [], avisos = [], registros = [];
  // o catálogo vem da linha de comando: ação nova no sistema aparece sem mudar o plugin; sem "grava", conta como gravação
  const CATALOGO = [{ ferramenta: 'resumo', grava: false }, { ferramenta: 'listar', grava: false }, { ferramenta: 'manejo', grava: true },
    { ferramenta: 'editar', grava: true }, { ferramenta: 'acao_nova' }];
  const ponte = async (pedido, python) => { if (pedido.ferramenta === 'ferramentas') return { ok: true, resultado: CATALOGO }; pedidos.push([pedido, python]); return { ok: true, resultado: {} }; };
  const ferramenta = criarFerramenta(ctx, { ponte, configuracao, aoResponder: n => avisos.push(n), auditoria: r => registros.push(r) });
  assert.equal(lido(await ferramenta.execute('1', { action: 'resumo', autor: 'forjado' })).ok, true);
  assert.deepEqual(pedidos[0], [{ ferramenta: 'resumo', args: {}, autor: 'Mateus' }, 'python']);
  for (const args of [{ action: 'manejo', dados: { tipo: 'Pesagem', data: '2026-12-20' } }, { action: 'editar', dados: {}, confirmado: 'sim' }, { action: 'acao_nova' }])
    assert.equal(lido(await ferramenta.execute('2', args)).code, 'CONFIRMACAO_NECESSARIA');
  for (const args of [{ action: 'apagar' }, { action: 'sync' }, { action: '../x' }, { action: 5 }, {}, undefined]) assert.equal(lido(await ferramenta.execute('3', args)).code, 'ACAO_INVALIDA');
  assert.equal(lido(await ferramenta.execute('4', { action: 'listar', dados: 'negocios' })).code, 'DADOS_INVALIDOS');
  assert.equal(pedidos.length, 1);
  assert.equal(lido(await ferramenta.execute('5', { action: 'manejo', dados: { tipo: 'Pesagem', data: '2026-12-20' }, confirmado: true })).ok, true);
  assert.equal(pedidos[1][0].autor, 'Mateus'); assert.deepEqual(avisos, ['5533999900001', '5533999900001']);
  assert.deepEqual(registros.map(r => [r.nome, r.final, r.acao, r.ok]), [['Mateus', '0001', 'resumo', true], ['Mateus', '0001', 'manejo', true]]);
  assert.ok(!JSON.stringify(registros).includes('Pesagem'));
});

test('retirar o número da lista vale na chamada seguinte; falha da ponte não vaza detalhe', async () => {
  let ativo = true, chamadas = 0;
  const lista = () => ({ usuarios: new Map(ativo ? [['5533999900001', 'Mateus']] : []), python: 'python' });
  const ferramenta = criarFerramenta(ctx, { ponte: async () => { chamadas++; throw Error('TOKEN=segredo'); }, configuracao: lista, auditoria: () => {} });
  const falha = lido(await ferramenta.execute('1', { action: 'carga', dados: {}, confirmado: true }));
  assert.equal(falha.code, 'SISTEMA_INDISPONIVEL'); assert.ok(!JSON.stringify(falha).includes('segredo')); assert.equal(chamadas, 1);
  ativo = false;
  assert.equal(lido(await ferramenta.execute('2', { action: 'resumo' })).code, 'NAO_HABILITADO'); assert.equal(chamadas, 1);
});

test('registro no OpenClaw: a ferramenta nem aparece para quem não está habilitado', () => {
  let fabrica, nomes, metodo;
  plugin.register({ registerTool: (fn, opcoes) => { fabrica = fn; nomes = opcoes.names; }, registerGatewayMethod: (nome, _fn, opcoes) => { metodo = [nome, opcoes.scope]; } });
  assert.deepEqual(nomes, ['confinamento']); assert.deepEqual(metodo, ['rural.confinamento.health', 'operator.admin']);
  assert.equal(fabrica({ agentId: 'commercial-public' }), null);
  assert.equal(fabrica({ ...ctx, requesterSenderId: '+5533900000000', deliveryContext: { ...ctx.deliveryContext, to: '+5533900000000' } }), null);
  const manifesto = JSON.parse(fs.readFileSync(new URL('../openclaw.plugin.json', import.meta.url), 'utf8'));
  assert.equal(manifesto.activation.onStartup, true);
  assert.deepEqual(manifesto.contracts.tools, nomes); // sem isso o OpenClaw recusa registrar a ferramenta
});

test('exceção do filtro de respostas: só para habilitado, só por 10 minutos após uma chamada', async () => {
  const agora = Date.now();
  registrarRespostaConfinamento('5533999900001', agora);
  assert.equal(await isConfinamentoReply('5533999900001@s.whatsapp.net', { agora: agora + 1000, configuracao }), true);
  assert.equal(await isConfinamentoReply('5533999900001@s.whatsapp.net', { agora: agora + 11 * 60 * 1000, configuracao }), false);
  assert.equal(await isConfinamentoReply('5533999900002@s.whatsapp.net', { agora: agora + 1000, configuracao }), false);
  assert.equal(await isConfinamentoReply('5533999900001@s.whatsapp.net', { agora: agora + 1000, configuracao: () => ({ usuarios: new Map() }) }), false);
  assert.equal(await isConfinamentoReply('5533999900001@s.whatsapp.net', { agora: agora + 1000, configuracao: () => { throw Error('x'); } }), false);
});

test('instalador é tudo ou nada: edição concorrente não aplica nada; falha no meio devolve o que já trocou', () => {
  const pasta = fs.mkdtempSync(path.join(os.tmpdir(), 'gmd-inst-'));
  const a = path.join(pasta, 'a.txt'), b = path.join(pasta, 'b.txt'), c = path.join(pasta, 'c');
  const conteudo = () => [a, b].map(arquivo => fs.readFileSync(arquivo, 'utf8'));
  fs.writeFileSync(a, 'A1'); fs.writeFileSync(b, 'B1');
  aplicar([[a, 'A2'], [b, 'B2']], new Map([[a, 'A1'], [b, 'B1']]));
  assert.deepEqual(conteudo(), ['A2', 'B2']);
  fs.writeFileSync(b, 'B-outra-sessao');
  assert.throws(() => aplicar([[a, 'A3'], [b, 'B3']], new Map([[a, 'A2'], [b, 'B2']])), /Outra edição/);
  assert.deepEqual(conteudo(), ['A2', 'B-outra-sessao']);
  fs.mkdirSync(c); fs.writeFileSync(path.join(c, 'x'), 'x'); // trocar um arquivo por cima de uma pasta com conteúdo falha
  const lerOriginal = fs.readFileSync;
  fs.readFileSync = (arquivo, ...resto) => arquivo === c ? 'C1' : lerOriginal(arquivo, ...resto);
  try { assert.throws(() => aplicar([[a, 'A4'], [c, 'C2']], new Map([[a, 'A2'], [c, 'C1']]))); } finally { fs.readFileSync = lerOriginal; }
  assert.equal(fs.readFileSync(a, 'utf8'), 'A2');
  assert.deepEqual(fs.readdirSync(pasta).sort(), ['a.txt', 'b.txt', 'c']);
});

test('ponte: pedido vai pela entrada padrão, sem segredos do gateway no ambiente, mas com o bloqueio de escrita', async () => {
  process.env.SEGREDO_DO_GATEWAY = 'nao-pode-vazar'; process.env.GMD_SOMENTE_LEITURA = '1';
  let visto;
  const iniciar = (programa, argumentos, opcoes) => { visto = { programa, argumentos, opcoes };
    const ouvintes = {}, stdout = { setEncoding() {}, on(evento, fn) { ouvintes[evento] = fn; } };
    return { stdout, stdin: { on() {}, end(texto) { visto.entrada = texto; ouvintes.data('{"ok":true}\n'); fechar(0); } }, on(evento, fn) { if (evento === 'close') fechar = fn; }, kill() {} }; };
  let fechar = () => {};
  try { assert.deepEqual(await chamarConfinamento({ ferramenta: 'resumo', args: {} }, 'C:/py/python.exe', { iniciar }), { ok: true }); }
  finally { delete process.env.SEGREDO_DO_GATEWAY; delete process.env.GMD_SOMENTE_LEITURA; }
  assert.equal(visto.programa, 'C:/py/python.exe'); assert.equal(visto.opcoes.shell, false);
  assert.ok(visto.argumentos.at(-1).endsWith('gmd_cli.py')); assert.ok(!visto.argumentos.join(' ').includes('resumo'));
  assert.equal(visto.entrada, '{"ferramenta":"resumo","args":{}}');
  assert.equal(visto.opcoes.env.SEGREDO_DO_GATEWAY, undefined); assert.equal(visto.opcoes.env.GMD_SOMENTE_LEITURA, '1');
  assert.ok(visto.opcoes.env.GMD_TOKEN_FILE.endsWith('token'));
});

test('configuração: só acrescenta o plugin e a ferramenta; nada de rotas ou permissões novas', () => {
  const original = { agents: { list: [{ id: 'main', tools: {} }, { id: 'commercial-public', tools: { allow: ['web_search', 'contratos_equipe'], deny: ['exec'] } }] }, bindings: [{ agentId: 'commercial-public' }],
    plugins: { allow: ['rural-contracts-team'], load: { paths: ['c'] }, entries: { 'rural-contracts-team': { enabled: true } } }, tools: { toolsBySender: { '*': { allow: ['web_search'] }, 'id:dono': { allow: ['*'] } } }, segredo: 'intacto' };
  const antes = structuredClone(original), novo = patchConfig(original, 'C:/plugin');
  assert.deepEqual(original, antes); assert.deepEqual(novo.bindings, antes.bindings); assert.equal(novo.segredo, 'intacto');
  assert.deepEqual(novo.agents.list[1].tools, { allow: ['web_search', 'contratos_equipe', 'confinamento'], deny: ['exec'] });
  assert.deepEqual(novo.plugins.allow, ['rural-contracts-team', 'rural-confinamento']); assert.deepEqual(novo.plugins.load.paths, ['c', 'C:/plugin']);
  assert.deepEqual(novo.tools.toolsBySender, { '*': { allow: ['web_search', 'confinamento'] }, 'id:dono': { allow: ['*'] } });
  assert.deepEqual(patchConfig(novo, 'C:/plugin'), novo);
  assert.throws(() => patchConfig({ agents: { list: [] } }, 'C:/plugin'));
});

test('módulo de envio: exceção entra ao lado da de contratos, uma vez só, e recusa versão desconhecida', () => {
  const fonte = 'import { isContractPdfReply, isContractTextReply } from "file:///C:/c/media-grant.mjs";\nimport x from "x";\nif (a && !hasMedia && !await isContractTextReply(jid)) {\n}\n';
  const novo = patchSend(fonte, 'C:/plugin/resposta.mjs');
  assert.ok(novo.startsWith('import { isContractPdfReply, isContractTextReply } from "file:///C:/c/media-grant.mjs";\nimport { isConfinamentoReply } from "file:///C:/plugin/resposta.mjs";\n'));
  assert.ok(novo.includes('!hasMedia && !await isContractTextReply(jid) && !await isConfinamentoReply(jid)) {'));
  assert.equal(patchSend(novo, 'C:/plugin/resposta.mjs'), novo);
  assert.throws(() => patchSend('import x from "x";\n', 'C:/plugin/resposta.mjs'));
  assert.throws(() => patchSend(fonte.replace('!hasMedia', '!temMidia'), 'C:/plugin/resposta.mjs'));
  assert.throws(() => patchSend(novo, 'C:/outro/resposta.mjs'));
});

test('instruções: entram depois da seção de contratos (que fica no topo) e são substituídas sem duplicar', () => {
  const contratos = '<!-- BEGIN RURAL-CONTRACTS-TEAM -->\ncontratos\n<!-- END RURAL-CONTRACTS-TEAM -->\n\n# Resto\n';
  const novo = patchInstructions(contratos);
  assert.ok(novo.startsWith('<!-- BEGIN RURAL-CONTRACTS-TEAM -->\ncontratos\n<!-- END RURAL-CONTRACTS-TEAM -->\n\n<!-- BEGIN RURAL-CONFINAMENTO -->'));
  assert.ok(novo.endsWith('<!-- END RURAL-CONFINAMENTO -->\n\n# Resto\n'));
  assert.equal(patchInstructions(novo), novo);
  assert.ok(patchInstructions('# Só resto\n').startsWith('<!-- BEGIN RURAL-CONFINAMENTO -->'));
  assert.equal(novo.split('BEGIN RURAL-CONFINAMENTO').length, 2);
  assert.throws(() => patchInstructions('<!-- END RURAL-CONFINAMENTO -->\n<!-- BEGIN RURAL-CONFINAMENTO -->'));
});

test('atualização automática: só mudança no próprio plugin reinicia o gateway', () => {
  assert.equal(mexeNoPlugin(['mcp-server/gmd_core.py', 'index.html', 'jarvis-plugin/README.md', 'jarvis-plugin/tests/plugin.test.mjs']), false);
  assert.equal(mexeNoPlugin(['mcp-server/gmd_core.py', 'jarvis-plugin/confinamento.mjs']), true);
});
