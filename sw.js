// Service worker: guarda o aplicativo no aparelho para abrir sem internet.
// Os DADOS não passam por aqui: ficam no localStorage e sobem pela API (/api), que nunca é guardada em cache.
// Ao mudar a lista de arquivos, troque a VERSAO para os aparelhos baixarem tudo de novo.
const VERSAO = 'confinamento-v10';
const ARQUIVOS = [
  './',
  'index.html',
  'manifest.webmanifest',
  'icons/icon-192.png',
  'icons/icon-512.png',
  'icons/maskable-512.png',
  'icons/apple-touch-icon.png',
  'icons/favicon-48.png',
  'icons/campo.webp',
  'fonts/barlow-400.woff2',
  'fonts/barlow-500.woff2',
  'fonts/barlow-600.woff2',
  'fonts/barlow-condensed-500.woff2',
  'fonts/barlow-condensed-600.woff2',
  'fonts/barlow-condensed-700.woff2',
];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(VERSAO).then((c) => c.addAll(ARQUIVOS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((nomes) => Promise.all(nomes.filter((n) => n.startsWith('confinamento-v') && n !== VERSAO).map((n) => caches.delete(n))))
      .then(() => self.clients.claim())
  );
});

// rede com limite de tempo: em sinal fraco de curral, não deixa a tela esperando
function redeComLimite(req, ms) {
  return new Promise((ok, falha) => {
    const t = setTimeout(() => falha(new Error('tempo esgotado')), ms);
    fetch(req).then((r) => { clearTimeout(t); ok(r); }, (e) => { clearTimeout(t); falha(e); });
  });
}

self.addEventListener('fetch', (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin) return;
  if (url.pathname.includes('/api/')) return; // dados: sempre direto na rede
  if (url.pathname.endsWith('.apk')) return; // instalador do Android: sempre direto na rede
  if (url.pathname.includes('/assinar/')) return; // página pública de assinatura: não é o aplicativo e não vai para o cache

  const pagina = req.mode === 'navigate' || url.pathname.endsWith('/') || url.pathname.endsWith('/index.html');
  if (pagina) {
    // a página: tenta a versão nova na rede e cai para a guardada se estiver offline ou lento
    e.respondWith(
      redeComLimite(req, 4000)
        .then((r) => {
          if (r.ok) { const copia = r.clone(); caches.open(VERSAO).then((c) => c.put('index.html', copia)); }
          return r;
        })
        .catch(() => caches.match('index.html').then((r) => r || Response.error()))
    );
    return;
  }
  // ícones, fontes e manifesto: usa o guardado e atualiza por trás
  e.respondWith(
    caches.match(req).then((guardado) => {
      const daRede = fetch(req)
        .then((r) => { if (r.ok) { const copia = r.clone(); caches.open(VERSAO).then((c) => c.put(req, copia)); } return r; })
        .catch(() => guardado || Response.error());
      return guardado || daRede;
    })
  );
});
