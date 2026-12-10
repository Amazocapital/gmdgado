import { autorizar, criarFerramenta, lerConfiguracao, registrarDiagnostico } from './confinamento.mjs';
import { chamarConfinamento } from './ponte.mjs';
import { registrarRespostaConfinamento } from './resposta.mjs';

export default {
  id: 'rural-confinamento', name: 'Confinamento de gado (GMD)',
  description: 'Consulta e lançamentos do confinamento pelo WhatsApp, só para os números habilitados pelo dono.',
  register(api) {
    // Quem não está habilitado nem enxerga a ferramenta.
    api.registerTool(ctx => {
      const acesso = autorizar(ctx);
      if (acesso.ok) return criarFerramenta(ctx, { ponte: chamarConfinamento, aoResponder: registrarRespostaConfinamento });
      if (acesso.code === 'CONVERSA_PRIVADA_NECESSARIA') registrarDiagnostico(ctx);
      return null;
    }, { names: ['confinamento'] });
    api.registerGatewayMethod('rural.confinamento.health', async ({ respond, params }) => {
      try {
        const configuracao = lerConfiguracao();
        const resultado = { ok: configuracao.usuarios.size > 0, numeros: configuracao.usuarios.size, pessoas: new Set(configuracao.usuarios.values()).size };
        if (params?.checkApi === true) {
          const resumo = await chamarConfinamento({ ferramenta: 'resumo', args: {} }, configuracao.python);
          resultado.api = { ok: resumo?.ok === true, papel: resumo?.resultado?.papel, usuario: resumo?.resultado?.usuario, gravacoes: 0 };
          resultado.ok = resultado.ok && resultado.api.ok;
        }
        respond(true, resultado);
      } catch { respond(true, { ok: false, code: 'CONFINAMENTO_INDISPONIVEL' }); }
    }, { scope: 'operator.admin' });
  },
};
