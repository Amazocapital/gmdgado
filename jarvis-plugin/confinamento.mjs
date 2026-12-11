// Ferramenta `confinamento` do Jarvis Comercial (OpenClaw): liberada só para os números habilitados pelo dono.
// A identidade vem do contexto do OpenClaw (número real do remetente), nunca do que a pessoa escreve.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export const PASTA = process.env.GMD_IA_DIR || path.join(os.homedir(), '.gmd-ia');
export const ARQUIVO_USUARIOS = path.join(PASTA, 'whatsapp.json');
export const ARQUIVO_AUDITORIA = path.join(PASTA, 'auditoria.jsonl');

const LEITURA = ['guia', 'resumo', 'listar'];
const ESCRITA = ['insumo_criar', 'negocio_insumo', 'negocio_gado', 'carga', 'chegada_gado', 'pesagem', 'manejo', 'editar'];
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
      'Consultas: guia (leia na primeira vez), resumo (lotes, negócios em aberto com saldo, cargas a caminho, manejos pendentes, itens e ids), listar {colecao, busca?, limite?}. ' +
      'Lançamentos, em `dados`: negocio_insumo {operacao: Compra|Venda, item, parte, quantidade, kg_por_unidade: 1000|60|40|30|25|1, preco_por_unidade, data?, entrega?, doc?, tel?, local?, pagamento?, obs?}; ' +
      'negocio_gado {operacao, categoria, parte, cabecas, peso_medio_kg, preco_arroba, data?, entrega?, doc?, tel?, local?, pagamento?, obs?}; ' +
      'carga {negocio_id, situacao: transito|chegou, data, quantidade, placa?, motorista?, nota_fiscal?, frete?, descarga?, peso_saida?, obs?} (insumo em kg: quantidade = peso de descarga, que é o que vale, ou o de saída se ainda não descarregou; peso_saida = peso na origem; frete e descarga são custos em R$, em qualquer carga); manejo {tipo, data, descricao?, lote_id?, responsavel?, obs?}; ' +
      'chegada_gado {negocio_id, data, baia_id, dieta_id, pesos? (lista dos pesos um a um em kg, ou o texto copiado do caderno), cabecas?, peso_medio_kg?, nome_lote?, carga_id?, placa?, motorista?, nota_fiscal?, frete?, descarga?, obs?} (gado comprado que chegou: cria o lote; com pesos, o peso médio é a média da lista); ' +
      'pesagem {lote_id, data, pesos? ou peso_medio_kg?}; ' +
      'insumo_criar {nome, categoria?, unidade?, materia_seca?}; editar {colecao, registro_id, campos}. Datas AAAA-MM-DD. ' +
      'Antes de lançar, mostre o resumo do que será gravado e peça a confirmação de quem pediu; só então chame com confirmado=true. ' +
      'Nunca invente preço, quantidade, peso, data ou nome: pergunte o que faltar; estimativa vai em obs. Consulte resumo antes de criar, para não duplicar. ' +
      'Pesos lidos de foto ou caderno: repita a lista para quem pediu conferir antes de lançar. Não apaga registros e não faz pagamento.',
    parameters: { type: 'object', additionalProperties: false, required: ['action'], properties: {
      action: { type: 'string', enum: [...LEITURA, ...ESCRITA] },
      dados: { type: 'object', description: 'Campos da ação. Só o que foi informado ou confirmado por quem pediu.' },
      confirmado: { type: 'boolean', description: 'true somente depois de quem pediu confirmar o resumo do lançamento.' },
    } },
    async execute(_id, args) {
      const acesso = autorizar(ctx, configuracao());
      if (!acesso.ok) return texto(acesso);
      const acao = args?.action, escrita = ESCRITA.includes(acao);
      if (!escrita && !LEITURA.includes(acao)) return texto({ ok: false, code: 'ACAO_INVALIDA' });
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
