// Ferramenta `confinamento` do Jarvis Comercial (OpenClaw): liberada só para os números habilitados pelo dono.
// A identidade vem do contexto do OpenClaw (número real do remetente), nunca do que a pessoa escreve.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export const PASTA = process.env.GMD_IA_DIR || path.join(os.homedir(), '.gmd-ia');
export const ARQUIVO_USUARIOS = path.join(PASTA, 'whatsapp.json');
export const ARQUIVO_AUDITORIA = path.join(PASTA, 'auditoria.jsonl');

// As ações não ficam escritas aqui: vêm do catálogo da linha de comando (action=ferramentas), tirado do próprio
// código do sistema. Ferramenta nova no sistema aparece no WhatsApp sem mexer neste plugin. O catálogo diz quais
// gravam; na dúvida (campo ausente), conta como gravação e exige confirmação.
const CATALOGO_MS = 5 * 60_000;
const catalogos = new WeakMap();
async function catalogo(ponte, python) {
  const guardado = catalogos.get(ponte);
  if (guardado && Date.now() - guardado.quando < CATALOGO_MS) return guardado.mapa;
  const resposta = await ponte({ ferramenta: 'ferramentas', args: {} }, python);
  if (resposta?.ok !== true || !Array.isArray(resposta.resultado)) throw Error('CATALOGO_INDISPONIVEL');
  const mapa = new Map(resposta.resultado.filter(f => typeof f?.ferramenta === 'string').map(f => [f.ferramenta, f.grava !== false]));
  catalogos.set(ponte, { quando: Date.now(), mapa });
  return mapa;
}
const texto = value => ({ content: [{ type: 'text', text: JSON.stringify(value) }] });

// Só número de telefone: "+55 33 9...", "5533...@s.whatsapp.net", "whatsapp:+55...". LID e grupo não servem.
export function digitos(raw) {
  if (typeof raw !== 'string') return null;
  const value = raw.trim().replace(/^whatsapp:/, '');
  const jid = /^(\d+)(?::\d+)?@(s\.whatsapp\.net|c\.us)$/.exec(value);
  const digits = jid ? jid[1] : /^\+?[\d ()-]+$/.test(value) ? value.replace(/\D/g, '') : '';
  return /^55\d{10,11}$/.test(digits) ? digits : null;
}

// Lê a lista a cada chamada: tirar alguém do arquivo vale na hora. Qualquer erro = ninguém habilitado.
export function lerConfiguracao(arquivo = ARQUIVO_USUARIOS) {
  const vazio = { usuarios: new Map(), python: 'python' };
  let dados;
  try { dados = JSON.parse(fs.readFileSync(arquivo, 'utf8').replace(/^﻿/, '')); } catch { return vazio; }
  if (!dados || !Array.isArray(dados.usuarios)) return vazio;
  const usuarios = new Map();
  for (const pessoa of dados.usuarios) {
    const nome = typeof pessoa?.nome === 'string' ? pessoa.nome.trim() : '';
    if (!nome || nome.length > 60 || !Array.isArray(pessoa.telefones)) return vazio;
    for (const telefone of pessoa.telefones) {
      const numero = digitos(telefone);
      if (!numero || (usuarios.has(numero) && usuarios.get(numero) !== nome)) return vazio;
      usuarios.set(numero, nome);
    }
  }
  return { usuarios, python: typeof dados.python === 'string' && dados.python ? dados.python : 'python' };
}

// Conversa privada do WhatsApp Comercial. Vale o número da própria conversa, que está na chave da sessão montada
// pelo OpenClaw: numa conversa privada só aquele número escreve. O remetente, quando vem, pode ser o telefone (tem
// de ser o mesmo) ou o identificador interno do WhatsApp (LID). Grupo e sessões que não são de WhatsApp não entram.
// O agente principal recebe só a chave da sessão (sem remetente e sem destino); o público recebe os três. A chave
// é a base; o que mais vier precisa bater com ela.
export function contextoConfiavel(ctx) {
  const chave = typeof ctx?.sessionKey === 'string' ? /^agent:(main|commercial-public):whatsapp:main:direct:(\+\d+)$/.exec(ctx.sessionKey) : null;
  const numero = chave && digitos(chave[2]), entrega = ctx?.deliveryContext, remetente = ctx?.requesterSenderId;
  const lid = typeof remetente === 'string' && /^\d+(:\d+)?@lid$/.test(remetente.trim());
  if (!numero || chave[1] !== ctx.agentId || (ctx.messageChannel ?? 'whatsapp') !== 'whatsapp' ||
    entrega?.channel !== 'whatsapp' || entrega.accountId !== 'main' ||
    (entrega.to != null && digitos(entrega.to) !== numero) || (remetente != null && !lid && digitos(remetente) !== numero)) return null;
  return { numero, conversa: ctx.sessionKey };
}

// Para descobrir por que uma conversa de WhatsApp não foi reconhecida: só o formato do contexto, com números mascarados.
export function registrarDiagnostico(ctx, arquivo = path.join(PASTA, 'diagnostico.jsonl')) {
  try {
    if (typeof ctx?.sessionKey !== 'string' || !ctx.sessionKey.includes(':whatsapp:')) return;
    if (fs.existsSync(arquivo) && fs.statSync(arquivo).size > 100_000) return;
    const mascara = valor => typeof valor === 'string' ? valor.replace(/\d{5,}/g, n => `${n.slice(0, 4)}…${n.slice(-2)}(${n.length})`) : valor === undefined ? '(ausente)' : typeof valor;
    fs.appendFileSync(arquivo, JSON.stringify({ quando: new Date().toISOString(), agentId: ctx.agentId, messageChannel: mascara(ctx.messageChannel),
      remetente: mascara(ctx.requesterSenderId), sessao: mascara(ctx.sessionKey), entrega: ctx.deliveryContext ? { channel: ctx.deliveryContext.channel, accountId: ctx.deliveryContext.accountId, to: mascara(ctx.deliveryContext.to) } : '(ausente)',
      campos: Object.keys(ctx).sort() }) + '\n', 'utf8');
  } catch { /* diagnóstico não derruba o atendimento */ }
}

export function autorizar(ctx, configuracao = lerConfiguracao()) {
  const contexto = contextoConfiavel(ctx);
  if (!contexto) return { ok: false, code: 'CONVERSA_PRIVADA_NECESSARIA', message: 'Use esta função na conversa privada do WhatsApp Comercial.' };
  const nome = configuracao.usuarios.get(contexto.numero);
  if (!nome) return { ok: false, code: 'NAO_HABILITADO', message: 'Este número não está habilitado para o confinamento.' };
  return { ok: true, nome, ...contexto };
}

export function registrarAuditoria(entrada, arquivo = ARQUIVO_AUDITORIA) {
  try { fs.appendFileSync(arquivo, JSON.stringify({ quando: new Date().toISOString(), ...entrada }) + '\n', 'utf8'); } catch { /* auditoria não derruba o atendimento */ }
}

export function criarFerramenta(ctx, { ponte, configuracao = lerConfiguracao, aoResponder, auditoria = registrarAuditoria } = {}) {
  return {
    name: 'confinamento', label: 'Confinamento de gado (GMD)',
    description: 'Controle do confinamento de gado (sistema GMD), só para as pessoas habilitadas pelo Alexandre; confere o número real do remetente a cada chamada. ' +
      'Comece com action=ferramentas: devolve todas as ações que o sistema tem hoje, com os campos de cada uma, se grava ou só consulta, e a explicação. ' +
      'Consulte de novo quando precisar, porque o sistema ganha ações novas. Na primeira vez leia também action=guia; antes de criar, action=resumo para não duplicar. ' +
      'Os campos da ação vão em `dados`. Datas AAAA-MM-DD. ' +
      'Ação que grava: mostre o resumo do que será gravado e peça a confirmação de quem pediu; só então chame com confirmado=true. ' +
      'Nunca invente preço, quantidade, peso, data ou nome: pergunte o que faltar; estimativa vai em obs. ' +
      'Números lidos de foto ou caderno (pesos, por exemplo): repita a lista para quem pediu conferir antes de lançar. Não apaga registros e não faz pagamento.',
    parameters: { type: 'object', additionalProperties: false, required: ['action'], properties: {
      action: { type: 'string', description: 'Nome da ação, como aparece em action=ferramentas (ex.: ferramentas, guia, resumo, listar).' },
      dados: { type: 'object', description: 'Campos da ação. Só o que foi informado ou confirmado por quem pediu.' },
      confirmado: { type: 'boolean', description: 'true somente depois de quem pediu confirmar o resumo do lançamento.' },
    } },
    async execute(_id, args) {
      const acesso = autorizar(ctx, configuracao());
      if (!acesso.ok) return texto(acesso);
      const acao = args?.action;
      if (typeof acao !== 'string' || !/^[a-z_]{1,40}$/.test(acao)) return texto({ ok: false, code: 'ACAO_INVALIDA' });
      let escrita = false;
      if (acao !== 'ferramentas') {
        let mapa;
        try { mapa = await catalogo(ponte, configuracao().python); } catch {
          return texto({ ok: false, code: 'SISTEMA_INDISPONIVEL', message: 'O sistema do confinamento não respondeu agora. Tente de novo em instantes.' });
        }
        if (!mapa.has(acao)) return texto({ ok: false, code: 'ACAO_INVALIDA', message: 'Ação desconhecida. Veja as ações em action=ferramentas.' });
        escrita = mapa.get(acao);
      }
      if (args.dados !== undefined && (typeof args.dados !== 'object' || args.dados === null || Array.isArray(args.dados)))
        return texto({ ok: false, code: 'DADOS_INVALIDOS', message: 'dados precisa ser um objeto com os campos da ação.' });
      if (escrita && args.confirmado !== true)
        return texto({ ok: false, code: 'CONFIRMACAO_NECESSARIA', message: 'Mostre o resumo do lançamento e obtenha a confirmação de quem pediu antes de gravar.' });
      const final = acesso.numero.slice(-4);
      let resposta;
      try {
        resposta = await ponte({ ferramenta: acao, args: args.dados || {}, autor: acesso.nome }, configuracao().python);
      } catch {
        auditoria({ nome: acesso.nome, final, acao, ok: false, falha: 'ponte' });
        return texto({ ok: false, code: 'SISTEMA_INDISPONIVEL', message: escrita
          ? 'O lançamento ficou sem resposta confirmada. Consulte o resumo antes de tentar de novo, para não duplicar.'
          : 'O sistema do confinamento não respondeu agora. Tente de novo em instantes.' });
      }
      auditoria({ nome: acesso.nome, final, acao, ok: resposta?.ok === true });
      aoResponder?.(acesso.numero);
      return texto(resposta);
    },
  };
}
