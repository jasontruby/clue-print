"""Generate the clue-print theatrical drawing underlay (www/assets/theatre-drawing.svg).

The drawing is pure vector, so it scales losslessly to any screen. Every
measurement below is a parameter; change one and rerun to redraw the sheet:

    py scripts/generate_theatre_drawing.py

The sheet has a transparent background and white line-work. The whole drawing
sits in one group at INK_OPACITY (white at 25% transparency), so overlapping
lines never stack into brighter spots.
"""

from __future__ import annotations

import math
from pathlib import Path

W, H = 3840, 2160
INK = "#ffffff"
INK_OPACITY = 0.75
FONT = "'Courier New', Courier, monospace"
SERIF = "Georgia, 'Times New Roman', serif"

HEAVY, MEDIUM, THIN, HAIR = 5, 3, 2, 1.2

# Front elevation of the proscenium.
STAGE_Y = 1300
OPENING_LEFT, OPENING_RIGHT = 450, 1650
SPRING_Y = 600
ARCH_RISE = 220
ARCH_DEPTH = 60
VOUSSOIRS = 15
PILASTER_W = 140
ENTABLATURE_Y = 230
SWAGS = 5
FOOTLIGHT_GAP = 60

# Section A-A through the fly tower.
SEC_LEFT, SEC_RIGHT, SEC_TOP, SEC_FLOOR = 2150, 3600, 220, 900
GRID_Y = 280
LINE_SETS = [
    (2500, 470, "border"), (2590, 620, "drop"), (2680, 430, "border"),
    (2780, 560, "drop"), (2880, 500, "border"), (2990, 700, "cyc"),
    (3100, 450, "border"), (3220, 640, "drop"),
]
GALLERY_Y = 560

# Ground plan.
PLAN_LEFT, PLAN_RIGHT, PLAN_TOP, PLAN_PLASTER = 2150, 3600, 1090, 1490
PLAN_OPENING = 600
WING_ROWS = [1170, 1250, 1330, 1410]

# Title block.
TB_LEFT, TB_TOP, TB_RIGHT, TB_BOTTOM = 2700, 1770, 3740, 2070


def f(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def line(x1, y1, x2, y2, w=THIN, extra=""):
    return f'<line x1="{f(x1)}" y1="{f(y1)}" x2="{f(x2)}" y2="{f(y2)}" stroke-width="{w}"{extra}/>'


def rect(x, y, w, h, sw=THIN, extra=""):
    return f'<rect x="{f(x)}" y="{f(y)}" width="{f(w)}" height="{f(h)}" stroke-width="{sw}"{extra}/>'


def circle(cx, cy, r, sw=THIN, extra=""):
    return f'<circle cx="{f(cx)}" cy="{f(cy)}" r="{f(r)}" stroke-width="{sw}"{extra}/>'


def path(d, sw=THIN, extra=""):
    return f'<path d="{d}" stroke-width="{sw}"{extra}/>'


def text(x, y, body, size=26, anchor="start", family=FONT, extra=""):
    return (
        f'<text x="{f(x)}" y="{f(y)}" font-size="{size}" text-anchor="{anchor}" '
        f'font-family="{family}" fill="{INK}" stroke="none"{extra}>{body}</text>'
    )


DASHED = ' stroke-dasharray="18 10"'
CENTER = ' stroke-dasharray="40 10 6 10"'
ARROWS = ' marker-start="url(#arrow)" marker-end="url(#arrow)"'


def hdim(x1, x2, y, label, ext_from=None):
    out = [line(x1, y, x2, y, HAIR, ARROWS)]
    if ext_from is not None:
        out += [line(x1, ext_from, x1, y + 14, HAIR), line(x2, ext_from, x2, y + 14, HAIR)]
    out.append(text((x1 + x2) / 2, y - 12, label, 24, "middle"))
    return out


def vdim(x, y1, y2, label, ext_from=None):
    out = [line(x, y1, x, y2, HAIR, ARROWS)]
    if ext_from is not None:
        out += [line(ext_from, y1, x - 14, y1, HAIR), line(ext_from, y2, x - 14, y2, HAIR)]
    mid = (y1 + y2) / 2
    out.append(text(x - 14, mid, label, 24, "middle", extra=f' transform="rotate(-90 {f(x - 14)} {f(mid)})"'))
    return out


def level(x, y, label):
    return [
        path(f"M{f(x)},{f(y)} l-14,-22 h28 z", HAIR),
        text(x + 24, y - 6, label, 22),
    ]


def sheet():
    out = [rect(60, 60, W - 120, H - 120, HEAVY), rect(90, 90, W - 180, H - 180, HAIR)]
    cols, rows = 12, 8
    for i in range(1, cols):
        x = 90 + (W - 180) * i / cols
        out += [line(x, 60, x, 90, HAIR), line(x, H - 90, x, H - 60, HAIR)]
    for i in range(cols):
        x = 90 + (W - 180) * (i + 0.5) / cols
        out += [text(x, 83, str(i + 1), 20, "middle"), text(x, H - 67, str(i + 1), 20, "middle")]
    for i in range(1, rows):
        y = 90 + (H - 180) * i / rows
        out += [line(60, y, 90, y, HAIR), line(W - 90, y, W - 60, y, HAIR)]
    for i in range(rows):
        y = 90 + (H - 180) * (i + 0.5) / rows + 7
        letter = "ABCDEFGH"[i]
        out += [text(75, y, letter, 20, "middle"), text(W - 75, y, letter, 20, "middle")]
    return out


def ellipse_point(cx, rx, ry, t):
    return cx + rx * math.cos(t), SPRING_Y - ry * math.sin(t)


def proscenium():
    cx = (OPENING_LEFT + OPENING_RIGHT) / 2
    rx = (OPENING_RIGHT - OPENING_LEFT) / 2
    orx, ory = rx + ARCH_DEPTH, ARCH_RISE + ARCH_DEPTH
    left_out, right_out = OPENING_LEFT - ARCH_DEPTH, OPENING_RIGHT + ARCH_DEPTH
    out = [text(cx, 175, "FRONT ELEVATION — PROSCENIUM &amp; HOUSE CURTAIN", 34, "middle", SERIF),
           line(cx - 470, 190, cx + 470, 190, THIN)]

    out.append(path(
        f"M{f(OPENING_LEFT)},{STAGE_Y} V{SPRING_Y} "
        f"A{f(rx)},{ARCH_RISE} 0 0 1 {f(OPENING_RIGHT)},{SPRING_Y} V{STAGE_Y}", HEAVY))
    out.append(path(
        f"M{f(left_out)},{STAGE_Y} V{SPRING_Y} "
        f"A{f(orx)},{f(ory)} 0 0 1 {f(right_out)},{SPRING_Y} V{STAGE_Y}", MEDIUM))
    for i in range(1, VOUSSOIRS):
        t = math.pi * i / VOUSSOIRS
        x1, y1 = ellipse_point(cx, rx, ARCH_RISE, t)
        x2, y2 = ellipse_point(cx, orx, ory, t)
        out.append(line(x1, y1, x2, y2, THIN))
    top_in, top_out = SPRING_Y - ARCH_RISE, SPRING_Y - ory
    out.append(path(
        f"M{f(cx - 34)},{f(top_in + 4)} L{f(cx - 48)},{f(top_out - 22)} "
        f"H{f(cx + 48)} L{f(cx + 34)},{f(top_in + 4)}", MEDIUM))
    out.append(text(cx, top_out + 22, "C", 30, "middle", SERIF, ' font-style="italic"'))

    # Pilasters with fluting, capitals and plinths.
    for x in (left_out - PILASTER_W, right_out):
        out.append(rect(x, 520, PILASTER_W, STAGE_Y - 520, MEDIUM))
        for k in range(1, 6):
            fx = x + PILASTER_W * k / 6
            out.append(line(fx, 560, fx, STAGE_Y - 70, HAIR))
            out.append(path(f"M{f(fx - 8)},{560} a8,8 0 0 1 16,0", HAIR))
        out += [rect(x - 14, 490, PILASTER_W + 28, 30, THIN), rect(x - 22, 470, PILASTER_W + 44, 20, THIN),
                rect(x - 14, STAGE_Y - 60, PILASTER_W + 28, 60, THIN),
                line(x - 14, STAGE_Y - 36, x + PILASTER_W + 14, STAGE_Y - 36, HAIR)]

    # Entablature with dentils.
    ent_left, ent_right = left_out - PILASTER_W - 40, right_out + PILASTER_W + 40
    out += [rect(ent_left, ENTABLATURE_Y, ent_right - ent_left, 60, MEDIUM),
            line(ent_left - 20, ENTABLATURE_Y, ent_right + 20, ENTABLATURE_Y, MEDIUM),
            line(ent_left, ENTABLATURE_Y + 22, ent_right, ENTABLATURE_Y + 22, HAIR)]
    x = ent_left + 10
    while x < ent_right - 20:
        out.append(rect(x, ENTABLATURE_Y + 60, 16, 16, HAIR))
        x += 30
    out.append(text(cx, ENTABLATURE_Y + 48, "· THEATRE ROYAL ·", 26, "middle", SERIF, ' letter-spacing="8"'))

    # House curtain: swagged valance and gathered legs with tie-backs.
    span = (OPENING_RIGHT - OPENING_LEFT - 40) / SWAGS
    for i in range(SWAGS):
        x1 = OPENING_LEFT + 20 + span * i
        x2 = x1 + span
        sag = 70 if i in (0, SWAGS - 1) else 90
        base_y = SPRING_Y - ARCH_RISE * math.sin(math.pi * (i + 0.5) / SWAGS) * 0.55 + 40
        for k in range(3):
            out.append(path(
                f"M{f(x1)},{f(base_y + k * 16)} Q{f((x1 + x2) / 2)},{f(base_y + sag + k * 22)} "
                f"{f(x2)},{f(base_y + k * 16)}", THIN if k == 0 else HAIR))
        out.append(path(f"M{f(x2)},{f(base_y - 6)} l-10,40 l10,30 l10,-30 z", HAIR))
    for side in (-1, 1):
        edge = OPENING_LEFT + 20 if side < 0 else OPENING_RIGHT - 20
        inner = edge - side * 150
        tie_y = 980
        for k in range(6):
            fx = edge - side * k * 26
            bulge = inner + side * (40 - k * 6)
            out.append(path(
                f"M{f(fx)},{SPRING_Y - 40} C{f(fx)},{tie_y - 200} {f(bulge)},{tie_y - 40} {f(bulge)},{tie_y} "
                f"C{f(bulge)},{tie_y + 120} {f(fx + side * 20)},{STAGE_Y - 80} {f(fx + side * 24)},{STAGE_Y}",
                HAIR if k else THIN))
        out.append(path(f"M{f(inner - 30)},{tie_y - 8} q{f(side * 10 + 30)},24 60,0", THIN))

    # Stage floor, footlights and the orchestra pit.
    out.append(line(130, STAGE_Y, 1950, STAGE_Y, HEAVY))
    x = OPENING_LEFT + 30
    while x < OPENING_RIGHT - 10:
        out += [path(f"M{f(x - 12)},{STAGE_Y} a12,12 0 0 1 24,0", HAIR), line(x - 18, STAGE_Y - 4, x + 18, STAGE_Y - 4, HAIR)]
        x += FOOTLIGHT_GAP
    out += [rect(OPENING_LEFT - 40, STAGE_Y, OPENING_RIGHT - OPENING_LEFT + 80, 70, THIN, ' fill="url(#hatch)"'),
            line(OPENING_LEFT - 60, STAGE_Y + 110, OPENING_RIGHT + 60, STAGE_Y + 110, MEDIUM)]
    for k in range(25):
        px = OPENING_LEFT - 60 + (OPENING_RIGHT - OPENING_LEFT + 120) * k / 24
        out.append(line(px, STAGE_Y + 110, px, STAGE_Y + 150, HAIR))
    out.append(line(OPENING_LEFT - 60, STAGE_Y + 150, OPENING_RIGHT + 60, STAGE_Y + 150, THIN))
    out.append(text(cx, STAGE_Y + 92, "ORCHESTRA PIT", 22, "middle"))

    out.append(line(cx, 140, cx, 1560, HAIR, CENTER))
    out.append(text(cx + 14, 1556, "℄ STAGE", 24))
    out += hdim(OPENING_LEFT, OPENING_RIGHT, 1510, "PROSCENIUM OPENING 36'-0\"", ext_from=STAGE_Y + 160)
    out += vdim(150, SPRING_Y, STAGE_Y, "21'-0\" TO SPRING", ext_from=left_out - PILASTER_W - 30)
    out += vdim(1960, SPRING_Y - ARCH_RISE, SPRING_Y, "RISE 6'-6\"", ext_from=right_out + 10)
    return out


def fly_section():
    out = [text((SEC_LEFT + SEC_RIGHT) / 2, 175, "SECTION A–A — FLY TOWER &amp; RIGGING", 34, "middle", SERIF),
           line(SEC_LEFT + 220, 190, SEC_RIGHT - 220, 190, THIN)]
    wall = 34
    out += [rect(SEC_LEFT, SEC_TOP, wall, SEC_FLOOR + 60 - SEC_TOP, MEDIUM, ' fill="url(#hatch)"'),
            rect(SEC_RIGHT - wall, SEC_TOP, wall, SEC_FLOOR + 60 - SEC_TOP, MEDIUM, ' fill="url(#hatch)"'),
            line(SEC_LEFT - 40, SEC_TOP, SEC_RIGHT + 40, SEC_TOP, HEAVY)]
    roof_peak = SEC_TOP - 40
    out.append(path(f"M{SEC_LEFT - 40},{SEC_TOP} L{(SEC_LEFT + SEC_RIGHT) / 2},{roof_peak} L{SEC_RIGHT + 40},{SEC_TOP}", THIN))

    # Proscenium wall seen in section, with the house ceiling beyond.
    pro_x = SEC_LEFT + 250
    out += [rect(pro_x, SEC_TOP, 40, 290, MEDIUM, ' fill="url(#hatch)"'),
            line(SEC_LEFT + wall, 360, pro_x, 360, THIN, DASHED),
            text(pro_x + 66, SEC_TOP + 145, "PROSCENIUM WALL", 20, "middle",
                 extra=f' transform="rotate(-90 {pro_x + 66} {SEC_TOP + 145})"')]

    # Gridiron, loft blocks and line sets.
    out.append(line(SEC_LEFT + wall, GRID_Y, SEC_RIGHT - wall, GRID_Y, MEDIUM))
    for k in range(int((SEC_RIGHT - SEC_LEFT - 2 * wall) / 40)):
        gx = SEC_LEFT + wall + 20 + k * 40
        out.append(line(gx, GRID_Y, gx, GRID_Y + 10, HAIR))
    head_x = SEC_RIGHT - 110
    for x, batten_y, kind in LINE_SETS:
        out += [circle(x, GRID_Y + 18, 14, THIN), circle(x, GRID_Y + 18, 4, HAIR),
                line(x, GRID_Y + 32, x, batten_y, HAIR), line(x, GRID_Y + 4, head_x, GRID_Y + 4, HAIR, ' stroke-dasharray="6 6"'),
                circle(x, batten_y, 9, MEDIUM)]
        drop = {"border": 120, "drop": SEC_FLOOR - batten_y - 30, "cyc": SEC_FLOOR - batten_y - 8}[kind]
        out.append(line(x, batten_y + 9, x, batten_y + drop, THIN if kind != "border" else HAIR))
        if kind == "border":
            out.append(path(f"M{x},{batten_y + drop} q-8,10 0,20", HAIR))

    # Head block, counterweight arbor, fly gallery and pin rail.
    out += [circle(head_x, GRID_Y + 30, 30, MEDIUM), circle(head_x, GRID_Y + 30, 8, THIN)]
    for k in range(8):
        a = math.pi * k / 4
        out.append(line(head_x + 8 * math.cos(a), GRID_Y + 30 + 8 * math.sin(a),
                        head_x + 28 * math.cos(a), GRID_Y + 30 + 28 * math.sin(a), HAIR))
    arbor_x, arbor_top = head_x + 18, 620
    out += [line(head_x + 30, GRID_Y + 30, head_x + 30, arbor_top, THIN),
            rect(arbor_x, arbor_top, 28, 170, MEDIUM)]
    for k in range(1, 9):
        out.append(line(arbor_x, arbor_top + 19 * k, arbor_x + 28, arbor_top + 19 * k, HAIR))
    out += [line(head_x + 44, GRID_Y + 30, head_x + 44, SEC_FLOOR, HAIR, DASHED),
            line(head_x - 150, GALLERY_Y, SEC_RIGHT - wall, GALLERY_Y, MEDIUM),
            line(head_x - 150, GALLERY_Y, head_x - 150, GALLERY_Y - 60, THIN),
            line(head_x - 150, GALLERY_Y - 60, head_x - 60, GALLERY_Y - 60, THIN),
            line(head_x - 150, GALLERY_Y - 30, head_x - 60, GALLERY_Y - 30, HAIR)]
    for k in range(5):
        out.append(circle(head_x - 140 + k * 18, GALLERY_Y - 70, 5, HAIR))
    out.append(text(head_x - 160, GALLERY_Y + 30, "FLY GALLERY / PIN RAIL", 20, "end"))
    out.append(text(arbor_x + 40, arbor_top + 100, "ARBOR", 20))

    # Stage floor, traps and the cellar below.
    out += [line(SEC_LEFT + wall, SEC_FLOOR, SEC_RIGHT - wall, SEC_FLOOR, HEAVY),
            line(SEC_LEFT + wall, SEC_FLOOR + 60, SEC_RIGHT - wall, SEC_FLOOR + 60, THIN, DASHED),
            rect(2680, SEC_FLOOR - 4, 160, 8, THIN), rect(2700, SEC_FLOOR + 8, 120, 46, HAIR, DASHED),
            text(2760, SEC_FLOOR + 40, "TRAP", 18, "middle")]
    out += level(SEC_LEFT + 60, GRID_Y, "GRID +68'-0\"")
    out += level(SEC_LEFT + 60, SEC_FLOOR, "STAGE ±0'-0\"")
    out += level(SEC_LEFT + 60, GALLERY_Y, "GALLERY +30'-0\"")
    out += vdim(SEC_RIGHT + 70, GRID_Y, SEC_FLOOR, "68'-0\"", ext_from=SEC_RIGHT)
    return out


def ground_plan():
    cx = (PLAN_LEFT + PLAN_RIGHT) / 2
    half = PLAN_OPENING / 2
    wall = 30
    out = [text(cx, PLAN_TOP - 30, "GROUND PLAN — STAGE &amp; HOUSE", 34, "middle", SERIF),
           line(cx - 360, PLAN_TOP - 16, cx + 360, PLAN_TOP - 16, THIN)]
    out += [rect(PLAN_LEFT, PLAN_TOP, PLAN_RIGHT - PLAN_LEFT, wall, MEDIUM, ' fill="url(#hatch)"'),
            rect(PLAN_LEFT, PLAN_TOP, wall, PLAN_PLASTER - PLAN_TOP, MEDIUM, ' fill="url(#hatch)"'),
            rect(PLAN_RIGHT - wall, PLAN_TOP, wall, PLAN_PLASTER - PLAN_TOP, MEDIUM, ' fill="url(#hatch)"'),
            rect(PLAN_LEFT, PLAN_PLASTER - wall, cx - half - PLAN_LEFT, wall, MEDIUM, ' fill="url(#hatch)"'),
            rect(cx + half, PLAN_PLASTER - wall, PLAN_RIGHT - cx - half, wall, MEDIUM, ' fill="url(#hatch)"'),
            line(cx - half, PLAN_PLASTER, cx + half, PLAN_PLASTER, THIN, DASHED),
            text(cx + half + 20, PLAN_PLASTER + 30, "PLASTER LINE", 20)]
    out.append(path(f"M{f(cx - half)},{PLAN_PLASTER} Q{f(cx)},{PLAN_PLASTER + 150} {f(cx + half)},{PLAN_PLASTER}", MEDIUM))

    # Raked wing flats, stage left and right.
    for row, y in enumerate(WING_ROWS):
        inset = 230 - row * 20
        for side in (-1, 1):
            x1 = cx + side * (half + 30 + row * 8)
            x2 = x1 + side * inset
            out += [line(x1, y, x2, y - 40, MEDIUM), line(x1, y + 6, x2, y - 34, HAIR)]
        out.append(text(PLAN_LEFT + wall + 14, y - 10, f"{row + 1}", 20))
    for k in range(18):
        ty = PLAN_TOP + wall + 14 + k * 20
        out.append(line(PLAN_RIGHT - wall - 18, ty, PLAN_RIGHT - wall, ty, HAIR))

    out += [rect(cx - 140, PLAN_TOP + 170, 120, 70, HAIR, DASHED), rect(cx + 20, PLAN_TOP + 170, 120, 70, HAIR, DASHED),
            rect(cx - 60, PLAN_TOP + 270, 120, 60, HAIR, DASHED),
            line(PLAN_LEFT + 120, PLAN_TOP + 70, PLAN_RIGHT - 120, PLAN_TOP + 70, THIN, DASHED),
            text(cx, PLAN_TOP + 62, "CYCLORAMA", 20, "middle")]
    out.append(line(cx, PLAN_TOP - 10, cx, 1740, HAIR, CENTER))

    # House seating in concentric rows beyond the apron.
    for k in range(5):
        r = 210 + k * 34
        a1, a2 = math.radians(28), math.radians(152)
        x1, y1 = cx + r * math.cos(a1), PLAN_PLASTER + 20 + r * math.sin(a1)
        x2, y2 = cx + r * math.cos(a2), PLAN_PLASTER + 20 + r * math.sin(a2)
        if max(y1, y2) < 1745:
            out.append(path(f"M{f(x1)},{f(y1)} A{r},{r} 0 0 1 {f(x2)},{f(y2)}", THIN if k == 0 else HAIR))

    # Section cut markers for A-A.
    for x in (PLAN_LEFT - 50, PLAN_RIGHT + 50):
        y = PLAN_TOP + 200
        out += [circle(x, y, 26, THIN), line(x - 26, y, x + 26, y, HAIR), text(x, y - 4, "A", 20, "middle"),
                path(f"M{f(x - 10)},{f(y - 40)} l10,-18 l10,18 z", HAIR, f' fill="{INK}"')]
    out += hdim(cx - half, cx + half, PLAN_PLASTER - 38, "36'-0\"")
    return out


def lantern_detail():
    ox, oy = 420, 1800
    out = [text(ox, 1600, "DETAIL 1 — LIMELIGHT LANTERN", 26, "middle", SERIF),
           text(ox, 1630, "SCALE 1\" = 1'-0\"", 20, "middle")]
    g = [rect(-150, -60, 300, 120, MEDIUM, ' rx="18"'),
         path("M150,-70 L210,-90 V90 L150,70", MEDIUM),
         circle(212, 0, 88, THIN, ' transform="scale(0.35 1)"'),
         rect(-110, -100, 60, 40, THIN), path("M-100,-100 v-40 h40 v40", THIN),
         line(-140, -30, 140, -30, HAIR), line(-140, 30, 140, 30, HAIR)]
    for k in range(5):
        g.append(line(-80 + k * 40, -60, -80 + k * 40, -45, HAIR))
    g.append(path("M210,0 L470,-50 M210,0 L470,50", HAIR, DASHED))
    out.append(f'<g transform="translate({ox} {oy}) rotate(-14)">{"".join(g)}</g>')
    out += [path(f"M{ox - 160},{oy - 10} A170,170 0 0 0 {ox + 160},{oy - 10}", THIN),
            line(ox, oy + 30, ox, oy + 150, MEDIUM), line(ox - 8, oy + 30, ox - 8, oy + 150, HAIR),
            line(ox, oy + 150, ox - 110, oy + 220, THIN), line(ox, oy + 150, ox + 110, oy + 220, THIN),
            line(ox, oy + 150, ox, oy + 220, THIN), circle(ox, oy + 40, 10, THIN)]
    return out


def pulley_detail():
    cx, cy = 1080, 1850
    out = [text(cx, 1600, "DETAIL 2 — LOFT BLOCK", 26, "middle", SERIF),
           text(cx, 1630, "SCALE 3\" = 1'-0\" · SHEAVE Ø 12\"", 20, "middle"),
           path(f"M{cx - 140},{cy - 150} H{cx + 140} V{cy + 30} A140,140 0 0 1 {cx - 140},{cy + 30} Z", THIN),
           circle(cx, cy, 120, MEDIUM), circle(cx, cy, 100, HAIR), circle(cx, cy, 34, THIN), circle(cx, cy, 10, THIN)]
    for k in range(6):
        a = math.pi * k / 3
        out.append(line(cx + 34 * math.cos(a), cy + 34 * math.sin(a), cx + 100 * math.cos(a), cy + 100 * math.sin(a), THIN))
    out += [line(cx - 120, cy, cx - 120, cy + 180, THIN), line(cx + 120, cy, cx + 120, cy + 180, THIN),
            line(cx, cy - 150, cx, cy - 175, MEDIUM), rect(cx - 50, cy - 187, 100, 12, THIN)]
    return out


def notes():
    x, y = 1420, 1620
    items = [
        "GENERAL NOTES",
        "1. ALL DIMENSIONS TO BE VERIFIED ON SITE BEFORE ERECTION.",
        "2. LINE SETS 1–8 HEMP; ARBOR SET COUNTERWEIGHTED TO SUIT.",
        "3. FOOTLIGHTS: 20 LAMPS IN HOODED TROUGH, GAS-FED.",
        "4. TRAPS TO BE SECURED BEFORE EACH PERFORMANCE.",
        "5. HOUSE CURTAIN TO CLEAR GRID BY NOT LESS THAN 2'-0\".",
        "6. NO PERSON TO STAND BENEATH A MOVING BATTEN.",
    ]
    out = []
    for i, item in enumerate(items):
        out.append(text(x, y + i * 40, item, 26 if i == 0 else 22, extra=' font-weight="bold"' if i == 0 else ""))
    out.append(line(x, y + 10, x + 260, y + 10, THIN))
    sx, sy, seg = x, 1960, 60
    for k in range(8):
        out.append(rect(sx + k * seg, sy, seg, 14, HAIR, f' fill="{INK}"' if k % 2 == 0 else ""))
        out.append(text(sx + k * seg, sy + 40, f"{k * 4}", 18, "middle"))
    out.append(text(sx + 8 * seg, sy + 40, "32 FT", 18, "middle"))
    out.append(text(sx, sy - 14, "SCALE OF FEET", 20))

    # Compass rose for stage directions.
    rx, ry = 2450, 1830
    out += [circle(rx, ry, 70, THIN), circle(rx, ry, 56, HAIR),
            path(f"M{rx},{ry - 90} L{rx + 14},{ry} L{rx},{ry + 90} L{rx - 14},{ry} Z", THIN),
            path(f"M{rx - 90},{ry} L{rx},{ry - 14} L{rx + 90},{ry} L{rx},{ry + 14} Z", HAIR),
            text(rx, ry - 100, "UP", 20, "middle"), text(rx, ry + 118, "DOWN", 20, "middle"),
            text(rx - 100, ry + 7, "SR", 20, "end"), text(rx + 100, ry + 7, "SL", 20)]
    return out


def title_block():
    out = [rect(TB_LEFT, TB_TOP, TB_RIGHT - TB_LEFT, TB_BOTTOM - TB_TOP, HEAVY),
           line(TB_LEFT, TB_TOP + 110, TB_RIGHT, TB_TOP + 110, THIN),
           line(TB_LEFT, TB_TOP + 170, TB_RIGHT, TB_TOP + 170, THIN),
           line(TB_LEFT, TB_TOP + 235, TB_RIGHT, TB_TOP + 235, THIN),
           line(TB_LEFT + 340, TB_TOP + 170, TB_LEFT + 340, TB_BOTTOM, THIN),
           line(TB_LEFT + 690, TB_TOP + 170, TB_LEFT + 690, TB_BOTTOM, THIN),
           text(TB_LEFT + 30, TB_TOP + 80, "clue-print", 72, family=SERIF, extra=' font-style="italic"'),
           text(TB_RIGHT - 30, TB_TOP + 52, "DRAWING OFFICE", 22, "end"),
           text(TB_RIGHT - 30, TB_TOP + 84, "EST. MDCCCXCVIII", 22, "end"),
           text(TB_LEFT + 30, TB_TOP + 150, "THEATRE ROYAL · STAGE, PROSCENIUM &amp; FLY SYSTEM", 28)]
    cells = [
        (TB_LEFT + 20, "DRAWN", "J. T."), (TB_LEFT + 360, "SCALE", "1/4\" = 1'-0\""),
        (TB_LEFT + 710, "SHEET", "1 OF 1"),
    ]
    for x, label, value in cells:
        out += [text(x, TB_TOP + 195, label, 16), text(x, TB_TOP + 225, value, 24)]
    lower = [(TB_LEFT + 20, "CHECKED", "—"), (TB_LEFT + 360, "DATE", "XII · MDCCCXCVIII"),
             (TB_LEFT + 710, "DWG NO.", "CP-1898-01")]
    for x, label, value in lower:
        out += [text(x, TB_TOP + 260, label, 16), text(x, TB_TOP + 288, value, 24)]
    return out


def build() -> str:
    body = sheet() + proscenium() + fly_section() + ground_plan() + lantern_detail() + pulley_detail() + notes() + title_block()
    defs = (
        "<defs>"
        '<pattern id="hatch" width="16" height="16" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
        f'<line x1="0" y1="0" x2="0" y2="16" stroke="{INK}" stroke-width="1.5"/></pattern>'
        '<marker id="arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="14" markerHeight="14" '
        'markerUnits="userSpaceOnUse" orient="auto-start-reverse">'
        f'<path d="M0,1 L10,5 L0,9 z" fill="{INK}"/></marker>'
        "</defs>"
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
        'preserveAspectRatio="xMidYMid slice">\n'
        "<title>clue-print theatre drawing underlay</title>\n"
        "<!-- Generated by scripts/generate_theatre_drawing.py; edit the parameters there. -->\n"
        f"{defs}\n"
        f'<g opacity="{INK_OPACITY}" fill="none" stroke="{INK}" stroke-linecap="round" stroke-linejoin="round">\n'
        + "\n".join(body)
        + "\n</g>\n</svg>\n"
    )


def main() -> None:
    target = Path(__file__).resolve().parent.parent / "www" / "assets" / "theatre-drawing.svg"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(build(), encoding="utf-8", newline="\n")
    print(f"Wrote {target}")


if __name__ == "__main__":
    main()
