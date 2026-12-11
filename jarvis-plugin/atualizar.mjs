// Atualização automática do confinamento no servidor do Jarvis Comercial (tarefa agendada, a cada 30 minutos).
// Busca o ramo de produção no GitHub e avança o clone só se for avanço simples e sem edição local. Depois confere:
// testes do plugin e compilação do Python. Se algo falhar, volta ao commit anterior. Ferramenta nova do sistema
// (mcp-server/) vale na próxima chamada, sem reiniciar nada; mudança no próprio plugin reinstala e reinicia o gateway.
// `node atualizar.mjs` aplica; `node atualizar.mjs --previa` só diz o que faria. Registro em ~/.gmd-ia/atualizacao.log.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { PASTA, lerConfiguracao } from './confinamento.mjs';

export const REPOSITORIO = 'https://github.com/Amazocapital/gmdgado.git', RAMO = 'sistema-offline-sync';
const RAIZ = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const REGISTRO = path.join(PASTA, 'atualizacao.log'), TRAVA = path.join(PASTA, 'atualizacao.lock');
const PENDENTE = path.join(PASTA, 'reinstalar.pendente'); // o plugin mudou e a reinstalação falhou: tenta de novo na próxima vez

function rodar(comando, args, opcoes = {}) {
  const r = spawnSync(comando, args, { cwd: RAIZ, encoding: 'utf8', windowsHide: true, timeout: 10 * 60_000, ...opcoes });
  return { ok: r.status === 0, saida: `${r.stdout || ''}${r.stderr || ''}`.trim().slice(-2000) };
}
const git = (...args) => rodar('git', args);

function registrar(entrada) {
  try {
    if (fs.existsSync(REGISTRO) && fs.statSync(REGISTRO).size > 500_000) fs.renameSync(REGISTRO, REGISTRO + '.anterior');
    fs.appendFileSync(REGISTRO, JSON.stringify({ quando: new Date().toISOString(), ...entrada }) + '\n', 'utf8');
  } catch { /* o registro não impede a atualização */ }
}

// Arquivos do plugin que, se mudarem, exigem reinstalar e reiniciar o gateway (testes e documentação não).
export const mexeNoPlugin = arquivos => arquivos.some(a => a.startsWith('jarvis-plugin/') && !a.startsWith('jarvis-plugin/tests/') && !a.endsWith('.md'));

function reinstalar() {
  const instalacao = rodar(process.execPath, ['jarvis-plugin/install.mjs', '--apply']);
  const reinicio = instalacao.ok ? rodar(process.env.ComSpec || 'cmd.exe', ['/d', '/c', 'openclaw', '--profile', 'bot', 'gateway', 'restart']) : null;
  const ok = instalacao.ok && reinicio.ok;
  try { if (ok) fs.rmSync(PENDENTE, { force: true }); else fs.writeFileSync(PENDENTE, new Date().toISOString()); } catch { /* nada */ }
  return { ok, instalacao: instalacao.ok, reinicio: reinicio?.ok ?? false, detalhe: instalacao.ok ? reinicio.saida : instalacao.saida };
}

export function atualizar({ previa = false } = {}) {
  if (!previa && fs.existsSync(PENDENTE)) {
    const r = reinstalar();
    if (!r.ok) return { ok: false, etapa: 'reinstalar pendente', ...r };
  }
  if (!git('fetch', '--quiet', REPOSITORIO, RAMO).ok) return { ok: false, etapa: 'fetch', motivo: 'GitHub fora do ar ou sem internet' };
  const atual = git('rev-parse', 'HEAD').saida, novo = git('rev-parse', 'FETCH_HEAD').saida;
  if (atual === novo) return { ok: true, mudou: false };
  if (git('status', '--porcelain', '--untracked-files=no').saida) return { ok: false, etapa: 'status', motivo: 'há edição local no clone; nada foi feito' };
  if (!git('merge-base', '--is-ancestor', 'HEAD', 'FETCH_HEAD').ok) return { ok: false, etapa: 'ancestral', motivo: 'o GitHub não é continuação do clone; atualize à mão' };
  const arquivos = git('diff', '--name-only', 'HEAD', 'FETCH_HEAD').saida.split(/\r?\n/).filter(Boolean), plugin = mexeNoPlugin(arquivos);
  if (previa) return { ok: true, mudou: true, previa: true, de: atual, para: novo, arquivos, reinstalar: plugin };
  if (!git('merge', '--ff-only', '--quiet', 'FETCH_HEAD').ok) return { ok: false, etapa: 'merge', motivo: 'não avançou' };
  const python = lerConfiguracao().python;
  const conferencias = [
    ['testes do plugin', rodar(process.execPath, ['--test', 'jarvis-plugin/tests/plugin.test.mjs'])],
    ['python', rodar(python, ['-X', 'utf8', '-m', 'py_compile', 'mcp-server/gmd_core.py', 'mcp-server/gmd_cli.py'])],
    ['catálogo', rodar(python, ['-X', 'utf8', 'mcp-server/gmd_cli.py'], { input: '{"ferramenta":"ferramentas"}' })],
  ];
  const falhou = conferencias.find(([, r]) => !r.ok) || (JSON.parse(conferencias[2][1].saida || '{}').ok !== true ? conferencias[2] : null);
  if (falhou) {
    git('reset', '--hard', '--quiet', atual);
    return { ok: false, etapa: falhou[0], motivo: 'conferência falhou; voltou ao commit anterior', de: atual, para: novo, detalhe: falhou[1].saida };
  }
  const reinstalado = plugin ? reinstalar() : null;
  return { ok: !reinstalado || reinstalado.ok, mudou: true, de: atual, para: novo, arquivos: arquivos.length, reinstalado };
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const previa = process.argv.includes('--previa');
  let trava;
  try { fs.mkdirSync(PASTA, { recursive: true }); trava = fs.openSync(TRAVA, 'wx'); } catch {
    // outra execução em andamento; trava esquecida há mais de 1 hora é descartada
    try { if (Date.now() - fs.statSync(TRAVA).mtimeMs > 3_600_000) fs.rmSync(TRAVA, { force: true }); } catch { /* nada */ }
    console.log(JSON.stringify({ ok: true, ocupado: true })); process.exit(0);
  }
  let resultado;
  try { resultado = atualizar({ previa }); } catch (erro) { resultado = { ok: false, etapa: 'erro', motivo: String(erro?.message || erro).slice(0, 500) }; }
  finally { fs.closeSync(trava); fs.rmSync(TRAVA, { force: true }); }
  if (resultado.mudou || !resultado.ok) registrar({ host: os.hostname(), ...resultado });
  console.log(JSON.stringify(resultado));
  process.exitCode = resultado.ok ? 0 : 1;
}
