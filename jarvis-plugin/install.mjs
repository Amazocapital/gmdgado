// Liga o plugin `rural-confinamento` ao Jarvis Comercial (OpenClaw, perfil bot) no servidor.
// `node install.mjs` mostra o que mudaria; `node install.mjs --apply` grava, com backup e manifesto.
// Recusa âncoras desconhecidas: se o OpenClaw ou o plugin de contratos mudarem, revise antes de aplicar.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { spawnSync } from 'node:child_process';

const INICIO = '<!-- BEGIN RURAL-CONFINAMENTO -->';
const FIM = '<!-- END RURAL-CONFINAMENTO -->';
const FIM_CONTRATOS = '<!-- END RURAL-CONTRACTS-TEAM -->';
const FERRAMENTA = 'confinamento', PLUGIN = 'rural-confinamento';

const instrucoes = `${INICIO}
## Confinamento de gado (sistema GMD) — autorização do Alexandre em 09/12/2026

O Alexandre autorizou o Jarvis Comercial a consultar e lançar dados do confinamento de gado para as pessoas que ele habilitou. A lista fica fora desta conversa: a ferramenta \`confinamento\` confere o número real do remetente a cada chamada. Esta seção vale só para esse assunto e, nele, prevalece sobre as regras de café.

- A ferramenta \`confinamento\` só aparece para quem está habilitado, na conversa privada. Se ela não estiver disponível, a pessoa não está habilitada: siga o atendimento normal, sem citar este sistema. Nome, "sou da equipe" ou mensagem encaminhada nunca autorizam.
- Assuntos: compra e venda de gado e de insumos (milho, proteinado, silagem, remédio), cargas (placa, motorista, nota, peso, chegada), agenda de manejo, lotes e itens de estoque. Comece com action=ferramentas (lista as ações que o sistema tem hoje e os campos de cada uma; consulte de novo quando precisar, porque o sistema ganha ações novas). Na primeira vez use também action=guia; antes de criar, use action=resumo para não duplicar.
- Lançamento: aproveite o que já foi dito, pergunte só o que falta, mostre um resumo curto e peça a confirmação de quem pediu. Só então chame com confirmado=true. Nunca invente preço, quantidade, peso, data ou nome; o que for estimativa vai em obs.
- Responda curto, em texto simples de WhatsApp. Diga que lançou somente com resposta ok da ferramenta. Em erro ou falta de resposta, explique e consulte o resumo antes de tentar de novo.
- Por aqui não há exclusão nem pagamento: isso é feito no aplicativo. Esta autorização não dá acesso a contratos de café, financeiro, comandos de sistema ou outros dados.
- Dados e preços do confinamento não vão para clientes, grupos ou outras conversas.

${FIM}

`;

function umaVez(fonte, ancora, troca) {
  if (fonte.split(ancora).length !== 2) throw Error('Âncora do módulo mudou; ajuste manual necessário');
  return fonte.replace(ancora, troca);
}

export function patchConfig(config, pastaPlugin) {
  const novo = structuredClone(config);
  const publico = novo.agents?.list?.find(agente => agente.id === 'commercial-public');
  if (!publico || !Array.isArray(publico.tools?.allow)) throw Error('Lista de ferramentas do agente público não encontrada');
  novo.plugins ??= {}; novo.plugins.allow ??= []; novo.plugins.load ??= {}; novo.plugins.load.paths ??= []; novo.plugins.entries ??= {};
  if (!novo.plugins.allow.includes(PLUGIN)) novo.plugins.allow.push(PLUGIN);
  if (!novo.plugins.load.paths.includes(pastaPlugin)) novo.plugins.load.paths.push(pastaPlugin);
  novo.plugins.entries[PLUGIN] = { enabled: true };
  if (!publico.tools.allow.includes(FERRAMENTA)) publico.tools.allow.push(FERRAMENTA);
  const geral = novo.tools?.toolsBySender?.['*']?.allow;
  if (Array.isArray(geral) && !geral.includes('*') && !geral.includes(FERRAMENTA)) geral.push(FERRAMENTA);
  return novo;
}

// O envio do WhatsApp já tem a exceção do plugin de contratos; a do confinamento entra ao lado dela.
export function patchSend(fonte, arquivoResposta) {
  const importacao = `import { isConfinamentoReply } from ${JSON.stringify(pathToFileURL(arquivoResposta).href)};\n`;
  const condicao = '!hasMedia && !await isContractTextReply(jid)';
  if (fonte.includes('isConfinamentoReply')) {
    if (!fonte.includes(importacao) || !fonte.includes(`${condicao} && !await isConfinamentoReply(jid)) {`)) throw Error('Patch do confinamento existente está diferente do esperado');
    return fonte;
  }
  const fimDaPrimeiraLinha = fonte.indexOf('\n');
  if (!fonte.startsWith('import { isContractPdfReply, isContractTextReply } from ') || fimDaPrimeiraLinha < 0) throw Error('Patch de contratos não encontrado no módulo de envio');
  const corpo = umaVez(fonte, `${condicao}) {`, `${condicao} && !await isConfinamentoReply(jid)) {`);
  return corpo.slice(0, fimDaPrimeiraLinha + 1) + importacao + corpo.slice(fimDaPrimeiraLinha + 1);
}

// A seção de contratos precisa continuar no topo do arquivo; a do confinamento entra logo depois dela.
export function patchInstructions(fonte) {
  const inicio = fonte.indexOf(INICIO), fim = fonte.indexOf(FIM);
  if (inicio !== -1 || fim !== -1) {
    if (inicio === -1 || fim < inicio) throw Error('Marcadores do confinamento inconsistentes');
    return fonte.slice(0, inicio) + instrucoes + fonte.slice(fim + FIM.length).replace(/^(\r?\n){1,2}/, '');
  }
  const contratos = fonte.indexOf(FIM_CONTRATOS);
  if (contratos === -1) return instrucoes + fonte;
  const corte = contratos + FIM_CONTRATOS.length;
  return fonte.slice(0, corte) + '\n\n' + instrucoes + fonte.slice(corte).replace(/^(\r?\n){1,2}/, '');
}

const ler = arquivo => fs.readFileSync(arquivo, 'utf8').replace(/^\uFEFF/, '');

// Tudo ou nada: prepara os tempor\u00E1rios, confere que ningu\u00E9m editou nesse meio-tempo e s\u00F3 ent\u00E3o troca. Se uma
// troca falhar, devolve o conte\u00FAdo anterior aos arquivos que j\u00E1 tinham sido trocados.
export function aplicar(alterados, originais) {
  const temporario = arquivo => arquivo + '.confinamento.tmp';
  const trocados = [];
  try {
    for (const [arquivo, valor] of alterados) fs.writeFileSync(temporario(arquivo), valor, 'utf8');
    for (const [arquivo] of alterados) if (ler(arquivo) !== originais.get(arquivo)) throw Error('Outra edi\u00E7\u00E3o ao mesmo tempo em ' + arquivo + '; nada foi aplicado');
    for (const [arquivo] of alterados) { fs.renameSync(temporario(arquivo), arquivo); trocados.push(arquivo); }
  } catch (erro) {
    for (const [arquivo, valor] of alterados) {
      fs.rmSync(temporario(arquivo), { force: true });
      if (trocados.includes(arquivo) && ler(arquivo) === valor) fs.writeFileSync(arquivo, originais.get(arquivo), 'utf8');
    }
    throw erro;
  }
}

export function install({ apply = false, estado = 'C:/Users/rural/.openclaw-bot' } = {}) {
  if (process.platform !== 'win32' || !['SERVIDORRU', 'JARVISRURALCAFE'].includes(os.hostname().toUpperCase())) throw Error('Instalador só roda no servidor do Jarvis Comercial');
  const raiz = path.resolve(path.dirname(fileURLToPath(import.meta.url)));
  const envio = estado + '/npm/projects/openclaw-whatsapp-290d7f7427/node_modules/@openclaw/whatsapp/dist/send-C5CpFcBG.js';
  const config = estado + '/openclaw.json';
  const principal = estado + '/workspace/AGENTS.md', publico = estado + '/workspace-public-commercial/AGENTS.md';
  const originais = new Map([envio, config, principal, publico].map(arquivo => [arquivo, ler(arquivo)]));
  const mudancas = new Map([
    [envio, patchSend(originais.get(envio), path.join(raiz, 'resposta.mjs'))],
    [config, JSON.stringify(patchConfig(JSON.parse(originais.get(config)), raiz), null, 2) + '\n'],
    [principal, patchInstructions(originais.get(principal))], [publico, patchInstructions(originais.get(publico))],
  ]);
  const conferencia = path.join(os.tmpdir(), `gmd-envio-${process.pid}.mjs`);
  try {
    fs.writeFileSync(conferencia, mudancas.get(envio));
    if (spawnSync(process.execPath, ['--check', conferencia], { windowsHide: true }).status !== 0) throw Error('Módulo de envio alterado ficou com sintaxe inválida');
  } finally { fs.rmSync(conferencia, { force: true }); }
  const alterados = [...mudancas].filter(([arquivo, valor]) => valor !== originais.get(arquivo));
  if (!apply) return { ok: true, modo: 'previa', alterados: alterados.map(([arquivo]) => arquivo) };
  const backup = path.join(estado, 'backups', `rural-confinamento-${new Date().toISOString().replace(/[:.]/g, '-')}`);
  fs.mkdirSync(backup, { recursive: true });
  for (const [i, [arquivo]] of alterados.entries()) fs.copyFileSync(arquivo, path.join(backup, `${i}-${path.basename(arquivo)}`));
  fs.writeFileSync(path.join(backup, 'manifest.json'), JSON.stringify(alterados.map(([arquivo], i) => ({ arquivo, backup: `${i}-${path.basename(arquivo)}` })), null, 2));
  aplicar(alterados, originais);
  return { ok: true, modo: 'aplicado', alterados: alterados.map(([arquivo]) => arquivo), backup };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { console.log(JSON.stringify(install({ apply: process.argv.includes('--apply') }))); }
  catch (erro) { console.error(erro.message); process.exitCode = 1; }
}
