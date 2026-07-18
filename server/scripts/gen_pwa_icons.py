"""Gera os ícones da PWA de config (checklist 1.6) só com a stdlib — sem PIL/deps novas.

Desenha o elemento-assinatura do painel: um medidor de nível de voz (VU meter) —
barras verticais brancas sobre o violeta-elétrico do device — que é o traço mais
característico do mundo do robô (a voz). Emite PNGs RGBA válidos (zlib + CRC na mão).

Uso (da raiz do repo):  python server/scripts/gen_pwa_icons.py
Regenera server/app/static/icons/{icon-192,icon-512,icon-512-maskable}.png.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

# Paleta (bate com styles.css)
ACCENT = (0x6D, 0x3B, 0xF5)      # violeta-elétrico (fundo)
ACCENT_DEEP = (0x4A, 0x22, 0xC4)  # violeta mais fundo (gradiente vertical sutil)
BAR = (0xFF, 0xFF, 0xFF)         # barras do medidor
BAR_HOT = (0x5E, 0xEA, 0xD4)     # teal de sinal na barra mais alta

# Alturas relativas das 5 barras do VU meter (fração da caixa de conteúdo).
BAR_HEIGHTS = [0.46, 0.74, 1.00, 0.66, 0.52]
HOT_BAR = 2  # índice da barra que recebe o teal


def _lerp(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _canvas(size: int) -> bytearray:
    """RGBA transparente (4 bytes por pixel)."""
    return bytearray(size * size * 4)


def _set(buf: bytearray, size: int, x: int, y: int, rgb: tuple[int, int, int], a: int = 255) -> None:
    if 0 <= x < size and 0 <= y < size:
        i = (y * size + x) * 4
        buf[i] = rgb[0]
        buf[i + 1] = rgb[1]
        buf[i + 2] = rgb[2]
        buf[i + 3] = a


def _fill_bg(buf: bytearray, size: int, radius: int) -> None:
    """Fundo com cantos arredondados (radius=0 => full-bleed, p/ maskable) e
    gradiente vertical sutil accent->accent_deep."""
    r2 = radius * radius
    for y in range(size):
        t = y / (size - 1)
        col = _lerp(ACCENT, ACCENT_DEEP, t)
        for x in range(size):
            if radius > 0:
                # distância aos centros de arco dos cantos
                cx = min(max(x, radius), size - 1 - radius)
                cy = min(max(y, radius), size - 1 - radius)
                dx = x - cx
                dy = y - cy
                if dx * dx + dy * dy > r2:
                    continue  # fora do canto arredondado => transparente
            _set(buf, size, x, y, col)


def _fill_rect(buf: bytearray, size: int, x0: int, y0: int, x1: int, y1: int,
               rgb: tuple[int, int, int], radius: int = 0) -> None:
    r2 = radius * radius
    for y in range(max(0, y0), min(size, y1)):
        for x in range(max(0, x0), min(size, x1)):
            if radius > 0:
                cx = min(max(x, x0 + radius), x1 - 1 - radius)
                cy = min(max(y, y0 + radius), y1 - 1 - radius)
                dx = x - cx
                dy = y - cy
                if dx * dx + dy * dy > r2:
                    continue
            _set(buf, size, x, y, rgb)


def _draw_meter(buf: bytearray, size: int, inset: float) -> None:
    """Desenha as 5 barras do VU meter dentro de uma caixa de conteúdo central."""
    box = round(size * (1 - 2 * inset))
    ox = (size - box) // 2
    oy = (size - box) // 2
    n = len(BAR_HEIGHTS)
    gap = box * 0.10 / (n - 1)  # folga total 10% da caixa
    bar_w = (box - gap * (n - 1)) / n
    baseline = oy + box  # barras crescem de baixo
    radius = max(1, round(bar_w * 0.28))
    for i, h in enumerate(BAR_HEIGHTS):
        bx0 = round(ox + i * (bar_w + gap))
        bx1 = round(bx0 + bar_w)
        bh = round(box * h)
        by0 = baseline - bh
        col = BAR_HOT if i == HOT_BAR else BAR
        _fill_rect(buf, size, bx0, by0, bx1, baseline, col, radius=radius)


def _write_png(path: Path, size: int, buf: bytearray) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    # scanlines com byte de filtro 0 no início de cada linha
    raw = bytearray()
    stride = size * 4
    for y in range(size):
        raw.append(0)
        raw += buf[y * stride:(y + 1) * stride]

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # 8-bit RGBA
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", ihdr)
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    path.write_bytes(png)


def main() -> None:
    out = Path(__file__).resolve().parent.parent / "app" / "static" / "icons"
    out.mkdir(parents=True, exist_ok=True)

    # "any": cantos arredondados (~22% do lado), medidor com respiro
    for size in (192, 512):
        buf = _canvas(size)
        _fill_bg(buf, size, radius=round(size * 0.22))
        _draw_meter(buf, size, inset=0.28)
        _write_png(out / f"icon-{size}.png", size, buf)

    # maskable: full-bleed (sem cantos), medidor na safe zone (inset maior)
    size = 512
    buf = _canvas(size)
    _fill_bg(buf, size, radius=0)
    _draw_meter(buf, size, inset=0.34)
    _write_png(out / "icon-512-maskable.png", size, buf)

    print(f"Ícones gerados em {out}")


if __name__ == "__main__":
    main()
