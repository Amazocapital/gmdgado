// O agente público do Comercial tem um filtro que troca respostas com preço fora da tabela de café.
// Depois de uma chamada autorizada da ferramenta `confinamento`, a resposta para aquele número passa sem o filtro
// por alguns minutos, e só enquanto o número continuar na lista de habilitados.
import { digitos, lerConfiguracao } from './confinamento.mjs';

const CHAVE = Symbol.for('rural.confinamentoRespostas.v1');
const VALIDADE_MS = 10 * 60 * 1000;
const respostas = () => globalThis[CHAVE] ??= new Map();

export function registrarRespostaConfinamento(numero, agora = Date.now()) {
  if (!digitos(numero)) return;
  for (const [chave, quando] of respostas()) if (agora - quando > VALIDADE_MS) respostas().delete(chave);
  respostas().set(digitos(numero), agora);
}

export async function isConfinamentoReply(jid, { agora = Date.now(), configuracao = lerConfiguracao } = {}) {
  try {
    const numero = digitos(String(jid || '')), quando = numero && respostas().get(numero);
    if (!quando || agora < quando || agora - quando > VALIDADE_MS) return false;
    return configuracao().usuarios.has(numero);
  } catch { return false; }
}
