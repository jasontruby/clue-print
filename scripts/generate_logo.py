"""Generate the clue-print logo set from pure geometry (no fonts needed).

The mark is a keyhole being 3D-printed layer by layer inside an escutcheon
plate. The wordmark is drawn as monoline, round-capped "filament" strokes.
The accent is the dashboard's printers-online indicator red (#ff4444).

Usage:  py scripts/generate_logo.py
Writes: www/assets/  (header logo, favicons, touch icons)
        docs/brand/  (lockups and high-resolution PNGs for documents)

PNG and ICO output needs Playwright (Chromium) and Pillow, which the
end-to-end tests already use. Pass --svg-only to skip them.
"""
from __future__ import annotations

import io
import sys
from base64 import b64encode
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "www" / "assets"
DOCS = ROOT / "docs" / "brand"

RED = "#ff4444"  # .status-dot.error in www/style.css
BLUE_A, BLUE_B = "#1e3c72", "#2a5298"  # body gradient in www/style.css
ON_BLUE = dict(ink="#ffffff", accent=RED, ghost="#d7e3f7")
ON_LIGHT = dict(ink="#13294f", accent=RED, ghost="#9aa8bf")


def mark(ink, accent, ghost, ox=0.0, oy=0.0, s=1.0, small=False, uid="cp"):
    """Mark in a 120 x 176 box. small=True uses thicker, fewer layers for 16-48 px."""
    cx, cy, r = 60, 74, 30
    sil = (f'<circle cx="{cx}" cy="{cy}" r="{r}"/>'
           '<path d="M50 90 L70 90 L82 150 Q83 156 77 156 L43 156 Q37 156 38 150 Z"/>')
    if small:
        pitch, h, y, plate = 26, 22, 130, 0
    else:
        pitch, h, y, plate = 7, 5, 151, 8
    rows = []
    while y >= 54:
        rows.append(f'<rect x="0" y="{y}" width="120" height="{h}"/>')
        y -= pitch
    cur, nx = y, 70
    half = plate / 2
    out = [
        f'<g transform="translate({ox} {oy}) scale({s})">',
        f'<defs><clipPath id="{uid}-kh">{sil}</clipPath></defs>',
    ]
    if plate:
        out.append(f'<rect x="{half}" y="{half}" width="{120 - plate}" height="{176 - plate}" rx="20" '
                   f'fill="none" stroke="{ink}" stroke-width="{plate}"/>')
    if not small:
        out.append(f'<circle class="cp-ghost" cx="{cx}" cy="{cy}" r="{r}" fill="none" '
                   f'stroke="{ghost}" stroke-width="2" stroke-dasharray="4 4"/>')
    out += [
        f'<g clip-path="url(#{uid}-kh)" fill="{ink}">{"".join(rows)}</g>',
        f'<g class="cp-accent" fill="{accent}">',
        f'<rect clip-path="url(#{uid}-kh)" x="0" y="{cur - 12 if small else cur}" '
        f'width="{120 if small else nx}" height="{h + 12 if small else h}"/>',
        f'<rect x="{nx - 12}" y="{cur - 27}" width="24" height="13" rx="2.5"/>',
        f'<path d="M{nx - 6} {cur - 14} H{nx + 6} L{nx + 2} {cur - 2.5} H{nx - 2} Z"/></g>',
    ]
    if not small:
        out.append(f'<rect x="{nx - 4.5}" y="{cur - 35}" width="9" height="8" rx="1.5" fill="{ink}"/>')
    out.append("</g>")
    return "".join(out)


def wordmark(ink, accent, ox, oy, s=1.0):
    """Monoline wordmark; baseline at y=62, x-height 40, about 400 units wide."""
    B, sw = 62, 9
    st = f'fill="none" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"'
    p = []

    def path(d, col=ink, cls=""):
        c = f' class="{cls}"' if cls else ""
        p.append(f'<path{c} d="{d}" stroke="{col}" {st}/>')

    x = 0    # c
    path(f"M{x + 34} {B - 34} A20 20 0 1 0 {x + 34} {B - 6}")
    x = 50   # l
    path(f"M{x} {B - 62} V{B - 9} Q{x} {B} {x + 10} {B}")
    x = 76   # u
    path(f"M{x} {B - 40} V{B - 20} A18 18 0 0 0 {x + 36} {B - 20} M{x + 36} {B - 40} V{B}")
    x = 126  # e
    path(f"M{x} {B - 20} H{x + 40} A20 20 0 1 0 {x + 34} {B - 6}")
    x = 180  # hyphen: the fresh extrusion
    path(f"M{x} {B - 20} H{x + 18}", accent, "cp-accent-stroke")
    x = 212  # p
    path(f"M{x} {B - 40} V{B + 22}")
    p.append(f'<circle cx="{x + 20}" cy="{B - 20}" r="20" stroke="{ink}" {st}/>')
    x = 266  # r
    path(f"M{x} {B} V{B - 40} M{x} {B - 18} A20 20 0 0 1 {x + 20} {B - 40} H{x + 26}")
    x = 306  # i
    path(f"M{x} {B - 40} V{B}")
    p.append(f'<circle class="cp-accent" cx="{x}" cy="{B - 57}" r="{sw * 0.62:.2f}" fill="{accent}"/>')
    x = 324  # n
    path(f"M{x} {B} V{B - 40} M{x} {B - 20} A18 18 0 0 1 {x + 36} {B - 20} V{B}")
    x = 374  # t
    path(f"M{x + 8} {B - 58} V{B - 10} Q{x + 8} {B} {x + 19} {B} M{x} {B - 40} H{x + 22}")
    return f'<g transform="translate({ox} {oy}) scale({s})">{"".join(p)}</g>'


def grad(uid):
    return (f'<defs><linearGradient id="{uid}-bg" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0" stop-color="{BLUE_A}"/><stop offset="1" stop-color="{BLUE_B}"/>'
            '</linearGradient></defs>')


def svg(view, body, bg=None, rx=0, uid="cp", size=None, attrs=""):
    x, y, w, h = view
    if bg == "gradient":
        back = grad(uid) + f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="url(#{uid}-bg)"/>'
    elif bg:
        back = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{bg}"/>'
    else:
        back = ""
    sw, sh = size or (w, h)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x} {y} {w} {h}" '
            f'width="{sw}" height="{sh}"{attrs}><title>clue-print</title>{back}{body}</svg>\n')


# Lockup: mark (120 x 176) beside the wordmark scaled 1.55.
LOCKUP_TIGHT = (36, 28, 788, 184)   # content box, used for the header
LOCKUP_PADDED = (0, 0, 860, 240)    # clear space for documents


def lockup_body(c, uid):
    return mark(c["ink"], c["accent"], c["ghost"], 40, 32, 1.0, uid=uid) + \
        wordmark(c["ink"], c["accent"], 200, 98, 1.55)


def icon(c, uid, small=False, rx=56):
    # Mark centred in a 256 tile. The small variant drops the plate and zooms
    # in on the keyhole (x 30-90, y 23-156) so it survives 16 px.
    if small:
        s = 1.45
        ox, oy = 128 - 60 * s, (256 - 133 * s) / 2 - 23 * s
    else:
        s = 1.17
        ox, oy = (256 - 120 * s) / 2, (256 - 176 * s) / 2
    return svg((0, 0, 256, 256), mark(c["ink"], c["accent"], c["ghost"], ox, oy, s, small, uid),
               "gradient", rx=rx, uid=uid)


def header_inline():
    """Scheme-aware inline SVG for www/index.html; colours come from CSS."""
    body = mark("currentColor", "currentColor", "currentColor", 40, 32, 1.0, uid="cp-hdr") + \
        wordmark("currentColor", "currentColor", 200, 98, 1.55)
    x, y, w, h = LOCKUP_TIGHT
    return (f'<svg class="brand-logo" xmlns="http://www.w3.org/2000/svg" viewBox="{x} {y} {w} {h}" '
            f'role="img" aria-labelledby="brand-logo-title"><title id="brand-logo-title">clue-print</title>'
            f'{body}</svg>')


def build_svgs():
    files = {
        WEB / "favicon.svg": icon(ON_BLUE, "cpf", small=True, rx=48),
        WEB / "icon.svg": icon(ON_BLUE, "cpi"),
        WEB / "logo.svg": svg(LOCKUP_TIGHT, lockup_body(ON_BLUE, "cpl"), uid="cpl"),
        DOCS / "clue-print-logo.svg": svg(LOCKUP_PADDED, lockup_body(ON_BLUE, "cpd")),
        DOCS / "clue-print-logo-on-blue.svg": svg(LOCKUP_PADDED, lockup_body(ON_BLUE, "cpb"), "gradient", uid="cpb"),
        DOCS / "clue-print-logo-light.svg": svg(LOCKUP_PADDED, lockup_body(ON_LIGHT, "cpw")),
        DOCS / "clue-print-icon.svg": icon(ON_BLUE, "cpn"),
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return files


def render_pngs(files):
    from PIL import Image
    from playwright.sync_api import sync_playwright

    def shot(page, svg_text, w, h):
        page.set_viewport_size({"width": w, "height": h})
        page.set_content(
            '<html><body style="margin:0;background:transparent">'
            f'<img style="display:block;width:{w}px;height:{h}px" '
            f'src="data:image/svg+xml;base64,{b64encode(svg_text.encode()).decode()}"></body></html>')
        page.wait_for_function("document.images[0].complete")
        return Image.open(io.BytesIO(page.screenshot(omit_background=True))).convert("RGBA")

    fav, full = files[WEB / "favicon.svg"], files[WEB / "icon.svg"]
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(device_scale_factor=1)
        small = {n: shot(page, fav, n, n) for n in (16, 32, 48)}
        small[48].save(WEB / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)],
                       append_images=[small[16], small[32]])
        small[32].save(WEB / "favicon-32.png", optimize=True)
        # Touch icons are square; iOS adds its own rounding.
        square = full.replace('rx="56"', 'rx="0"')
        shot(page, square, 180, 180).save(WEB / "apple-touch-icon.png", optimize=True)
        for n in (192, 512):
            shot(page, full, n, n).save(WEB / f"icon-{n}.png", optimize=True)
        for name in ("clue-print-logo", "clue-print-logo-on-blue", "clue-print-logo-light"):
            shot(page, files[DOCS / f"{name}.svg"], 3440, 960).save(DOCS / f"{name}@4x.png", optimize=True)
        shot(page, files[DOCS / "clue-print-icon.svg"], 1024, 1024).save(
            DOCS / "clue-print-icon@4x.png", optimize=True)
        browser.close()


if __name__ == "__main__":
    written = build_svgs()
    if "--header" in sys.argv:
        print(header_inline())
        sys.exit(0)
    if "--svg-only" not in sys.argv:
        render_pngs(written)
    print("wrote", ", ".join(sorted(p.name for p in WEB.iterdir())), "|",
          ", ".join(sorted(p.name for p in DOCS.iterdir())))
