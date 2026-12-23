"""Генерирует app/icon.ico для ярлыков Windows (без внешних ассетов)."""
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
S = 1024  # суперсэмплинг


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def make_icon():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    px = img.load()
    # Градиентный скруглённый квадрат
    c1, c2 = (129, 140, 248), (34, 211, 238)
    margin = 28
    x0, y0, x1, y1 = margin, margin, S - margin, S - margin
    grad = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gp = grad.load()
    for y in range(y0, y1):
        ty = (y - y0) / (y1 - y0 - 1)
        for x in range(x0, x1):
            tx = (x - x0) / (x1 - x0 - 1)
            t = max(0.0, min(1.0, 0.5 * tx + 0.5 * ty))
            r, g, b = lerp(c1, c2, t)
            gp[x, y] = (r, g, b, 255)
    mask = Image.new("L", (S, S), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([x0, y0, x1, y1], radius=250, fill=255)
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img, "RGBA")
    # Облачко чата
    bx0, by0, bx1, by1 = 210, 240, 814, 690
    d.rounded_rectangle([bx0, by0, bx1, by1], radius=122, fill=(255, 255, 255, 246))
    # Хвостик облачка
    d.polygon([(295, 655), (262, 800), (430, 678)], fill=(255, 255, 255, 246))
    # Свеча/искра внутри
    cx, cy = 512, 462
    star = [(cx, cy - 150), (cx + 42, cy - 42), (cx + 150, cy), (cx + 42, cy + 42), (cx, cy + 150), (cx - 42, cy + 42), (cx - 150, cy), (cx - 42, cy - 42)]
    d.polygon(star, fill=(79, 70, 229, 255))
    # Маленькая искра сверху справа
    sx, sy = 690, 300
    small = [(sx, sy - 52), (sx + 16, sy - 16), (sx + 52, sy), (sx + 16, sy + 16), (sx, sy + 52), (sx - 16, sy + 16), (sx - 52, sy), (sx - 16, sy - 16)]
    d.polygon(small, fill=(224, 231, 255, 235))

    icon = img.resize((256, 256), Image.LANCZOS)
    out = ROOT / "app" / "icon.ico"
    icon.save(out, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    # PNG-версия для проверки/документации
    icon.save(ROOT / "app" / "web" / "assets" / "icon-256.png")
    print("saved", out, out.stat().st_size)


if __name__ == "__main__":
    make_icon()
