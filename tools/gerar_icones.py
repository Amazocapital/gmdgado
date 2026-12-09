"""Gera os ícones do aplicativo (PWA, Android e iPhone) em icons/.

Uso, a partir da raiz do repositório:  python tools/gerar_icones.py
Precisa de Pillow (pip install pillow).
"""
from pathlib import Path

from PIL import Image, ImageDraw

RAIZ = Path(__file__).resolve().parent.parent
SAIDA = RAIZ / "icons"
VERDE = (18, 36, 26)
VERDE_CLARO = (30, 58, 42)
CREME = (242, 239, 228)
AMBAR = (224, 150, 40)
N = 1024  # desenha grande e reduz, para as bordas ficarem lisas


def desenho(escala: float, fundo_redondo: bool) -> Image.Image:
    """Cabeça de boi estilizada. `escala` encolhe o desenho (área segura do ícone maskable)."""
    img = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if fundo_redondo:
        d.rounded_rectangle([0, 0, N - 1, N - 1], radius=int(N * 0.22), fill=VERDE)
    else:
        d.rectangle([0, 0, N, N], fill=VERDE)
    # faixa inferior listrada, como a marcação de curral do cabeçalho do app
    camada = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    c = ImageDraw.Draw(camada)

    def p(x: float, y: float) -> tuple:
        cx = cy = N / 2
        return (cx + (x - 0.5) * N * escala, cy + (y - 0.5) * N * escala)

    def caixa(x0, y0, x1, y1):
        a, b = p(x0, y0), p(x1, y1)
        return [a[0], a[1], b[0], b[1]]

    esp = int(N * 0.075 * escala)
    # chifres: dois arcos grossos
    c.arc(caixa(0.14, 0.10, 0.52, 0.58), start=180, end=292, fill=AMBAR, width=esp)
    c.arc(caixa(0.48, 0.10, 0.86, 0.58), start=248, end=360, fill=AMBAR, width=esp)
    # orelhas
    c.polygon([p(0.17, 0.42), p(0.36, 0.40), p(0.34, 0.52)], fill=CREME)
    c.polygon([p(0.83, 0.42), p(0.64, 0.40), p(0.66, 0.52)], fill=CREME)
    # cabeça
    c.polygon(
        [p(0.31, 0.34), p(0.69, 0.34), p(0.73, 0.52), p(0.63, 0.80), p(0.37, 0.80), p(0.27, 0.52)],
        fill=CREME,
    )
    c.ellipse(caixa(0.31, 0.26, 0.69, 0.46), fill=CREME)
    c.rounded_rectangle(caixa(0.34, 0.66, 0.66, 0.88), radius=int(N * 0.09 * escala), fill=CREME)
    # focinho e olhos
    c.rounded_rectangle(caixa(0.38, 0.72, 0.62, 0.85), radius=int(N * 0.06 * escala), fill=VERDE_CLARO)
    r = 0.028
    for x in (0.445, 0.555):
        c.ellipse(caixa(x - r, 0.785 - r, x + r, 0.785 + r), fill=CREME)
    r = 0.03
    for x in (0.40, 0.60):
        c.ellipse(caixa(x - r, 0.52 - r, x + r, 0.52 + r), fill=VERDE)
    img.alpha_composite(camada)
    return img


def salvar(img: Image.Image, nome: str, tamanho: int, opaco: bool = False) -> None:
    out = img.resize((tamanho, tamanho), Image.LANCZOS)
    if opaco:
        base = Image.new("RGB", out.size, VERDE)
        base.paste(out, mask=out.split()[3])
        out = base
    out.save(SAIDA / nome, optimize=True)
    print(nome, tamanho)


def main() -> None:
    SAIDA.mkdir(exist_ok=True)
    normal = desenho(0.92, fundo_redondo=True)
    cheio = desenho(0.92, fundo_redondo=False)
    seguro = desenho(0.66, fundo_redondo=False)  # maskable: o desenho cabe no círculo central
    salvar(normal, "icon-192.png", 192)
    salvar(normal, "icon-512.png", 512)
    salvar(seguro, "maskable-512.png", 512, opaco=True)
    salvar(cheio, "apple-touch-icon.png", 180, opaco=True)  # o iPhone arredonda sozinho
    salvar(normal, "favicon-48.png", 48)


if __name__ == "__main__":
    main()
