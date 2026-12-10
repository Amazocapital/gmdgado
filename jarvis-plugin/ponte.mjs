// Chama a linha de comando do confinamento (mcp-server/gmd_cli.py) com o pedido em JSON pela entrada padrão.
// Nada do pedido vai em argumento de processo; o token fica no arquivo que o Python lê.
import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { PASTA } from './confinamento.mjs';

const CLI = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'mcp-server', 'gmd_cli.py');
const PRAZO_MS = 90_000, LIMITE = 4 * 1024 * 1024;
// O gateway carrega chaves de outros serviços no ambiente; o Python do confinamento só recebe o básico.
const HERDADAS = ['SYSTEMROOT', 'PATH', 'PATHEXT', 'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'HOME', 'TEMP', 'TMP', 'APPDATA', 'LOCALAPPDATA', 'GMD_URL', 'GMD_SOMENTE_LEITURA'];
const ambiente = () => Object.fromEntries(Object.entries(process.env).filter(([nome]) => HERDADAS.includes(nome.toUpperCase())));

export function chamarConfinamento(pedido, python = 'python', { iniciar = spawn, prazo = PRAZO_MS } = {}) {
  return new Promise((resolve, reject) => {
    const falha = () => reject(Error('CONFINAMENTO_INDISPONIVEL'));
    let processo;
    try {
      processo = iniciar(python, ['-X', 'utf8', CLI], {
        windowsHide: true, shell: false, stdio: ['pipe', 'pipe', 'ignore'],
        env: { ...ambiente(), GMD_TOKEN_FILE: path.join(PASTA, 'token'), PYTHONIOENCODING: 'utf-8' },
      });
    } catch { return falha(); }
    let saida = '', tamanho = 0;
    const relogio = setTimeout(() => processo.kill(), prazo);
    processo.stdout.setEncoding('utf8');
    processo.stdout.on('data', parte => { tamanho += parte.length; if (tamanho > LIMITE) processo.kill(); else saida += parte; });
    processo.on('error', () => { clearTimeout(relogio); falha(); });
    processo.on('close', codigo => {
      clearTimeout(relogio);
      if (codigo !== 0 || tamanho > LIMITE) return falha();
      try { resolve(JSON.parse(saida)); } catch { falha(); }
    });
    processo.stdin.on('error', () => {});
    processo.stdin.end(JSON.stringify(pedido));
  });
}
