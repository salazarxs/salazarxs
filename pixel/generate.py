#!/usr/bin/env python3
"""Dibuja los SVG pixel-art del README de perfil a partir de datos de GitHub.

Solo usa la biblioteca estándar. Uso:

    GH_TOKEN=... python3 pixel/generate.py --out dist
    python3 pixel/generate.py --fixture pixel/fixtures/sample.json --out dist
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import pathlib
import sys
import textwrap
import urllib.error
import urllib.request
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

# --- Datos ------------------------------------------------------------------


def compute_streaks(days, today):
    """Devuelve (racha actual, mejor racha) a partir de pares (fecha, contribuciones)."""
    past = [(date, count) for date, count in days if date <= today.isoformat()]
    best = run = 0
    for _, count in past:
        run = run + 1 if count else 0
        best = max(best, run)
    # Hoy todavía no termina: sin contribuciones no corta la racha.
    if past and past[-1] == (today.isoformat(), 0):
        past = past[:-1]
    current = 0
    for _, count in reversed(past):
        if not count:
            break
        current += 1
    return current, best


def truncate(text, width):
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def format_commit(repo, message, width):
    first = (message.strip().splitlines() or [""])[0]
    clean = "".join(ch if ch.isprintable() else " " for ch in first)
    return truncate(f"{repo}: {' '.join(clean.split())}", width)


def latest_commits(commits, limit):
    return sorted(commits, key=lambda c: c["date"], reverse=True)[:limit]


def select_repos(repos, exclude):
    """Repos públicos propios, del último push al más antiguo."""
    mine = [
        r for r in repos
        if not r["fork"] and not r["private"] and r["name"] not in exclude
    ]
    return sorted(mine, key=lambda r: r["pushed_at"] or "", reverse=True)


def rank_languages(per_repo, ignored):
    """Lista de (lenguaje, fracción) ordenada por bytes, sin los ignorados."""
    skip = {name.lower() for name in ignored}
    totals = {}
    for languages in per_repo.values():
        for name, size in languages.items():
            if name.lower() not in skip:
                totals[name] = totals.get(name, 0) + size
    whole = sum(totals.values())
    ranked = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    return [(name, size / whole) for name, size in ranked]


CONTRIBUTION_KINDS = [  # (clave, total en la API, detalle por repo en la API)
    ("commits", "totalCommitContributions", "commitContributionsByRepository"),
    ("pull_requests", "totalPullRequestContributions",
     "pullRequestContributionsByRepository"),
    ("issues", "totalIssueContributions", "issueContributionsByRepository"),
    ("reviews", "totalPullRequestReviewContributions",
     "pullRequestReviewContributionsByRepository"),
]


def public_repos(collection, user, exclude):
    """Repos públicos con aportes, de más a menos. `exclude` solo aplica a los propios."""
    totals = {}
    for _, _, detail in CONTRIBUTION_KINDS:
        for item in collection[detail]:
            repo = item["repository"]
            owner = repo["owner"]["login"]
            own = owner.lower() == user.lower()
            if repo["isPrivate"] or (own and repo["name"] in exclude):
                continue
            name = repo["name"] if own else f"{owner}/{repo['name']}"
            totals[name] = totals.get(name, 0) + item["contributions"]["totalCount"]
    return sorted(totals, key=lambda name: (-totals[name], name))


def contribution_breakdown(collection, user, exclude):
    """Aportes públicos por tipo; todo lo privado se suma en una sola cifra."""
    breakdown = {"private": collection["restrictedContributionsCount"]}
    for key, total, detail in CONTRIBUTION_KINDS:
        # Según el token, la API detalla aportes privados: se sacan de su tipo.
        hidden = sum(item["contributions"]["totalCount"] for item in collection[detail]
                     if item["repository"]["isPrivate"])
        breakdown[key] = collection[total] - hidden
        breakdown["private"] += hidden
    breakdown["repos"] = public_repos(collection, user, exclude)
    return breakdown


def wrap_text(text, width, max_lines):
    return textwrap.wrap(text, width, max_lines=max_lines, placeholder="…")


# --- Primitivas pixel ---------------------------------------------------------

INK = "#f0f6fc"
MUTED = "#8b949e"
CARD = "#161b22"
BORDER = "#30363d"
GREEN = "#2ea043"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"

# Fuente 5x7 propia: un SVG dentro de <img> no puede cargar fuentes externas.
FONT = {
    "A": ".###./#...#/#...#/#####/#...#/#...#/#...#",
    "B": "####./#...#/#...#/####./#...#/#...#/####.",
    "C": ".###./#...#/#..../#..../#..../#...#/.###.",
    "D": "####./#...#/#...#/#...#/#...#/#...#/####.",
    "E": "#####/#..../#..../####./#..../#..../#####",
    "F": "#####/#..../#..../####./#..../#..../#....",
    "G": ".###./#...#/#..../#.###/#...#/#...#/.####",
    "H": "#...#/#...#/#...#/#####/#...#/#...#/#...#",
    "I": "#####/..#../..#../..#../..#../..#../#####",
    "J": "..###/...#./...#./...#./...#./#..#./.##..",
    "K": "#...#/#..#./#.#../##.../#.#../#..#./#...#",
    "L": "#..../#..../#..../#..../#..../#..../#####",
    "M": "#...#/##.##/#.#.#/#.#.#/#...#/#...#/#...#",
    "N": "#...#/##..#/##..#/#.#.#/#..##/#..##/#...#",
    "O": ".###./#...#/#...#/#...#/#...#/#...#/.###.",
    "P": "####./#...#/#...#/####./#..../#..../#....",
    "Q": ".###./#...#/#...#/#...#/#.#.#/#..#./.##.#",
    "R": "####./#...#/#...#/####./#.#../#..#./#...#",
    "S": ".####/#..../#..../.###./....#/....#/####.",
    "T": "#####/..#../..#../..#../..#../..#../..#..",
    "U": "#...#/#...#/#...#/#...#/#...#/#...#/.###.",
    "V": "#...#/#...#/#...#/#...#/#...#/.#.#./..#..",
    "W": "#...#/#...#/#...#/#.#.#/#.#.#/##.##/#...#",
    "X": "#...#/#...#/.#.#./..#../.#.#./#...#/#...#",
    "Y": "#...#/#...#/.#.#./..#../..#../..#../..#..",
    "Z": "#####/....#/...#./..#../.#.../#..../#####",
    "0": ".###./#...#/#..##/#.#.#/##..#/#...#/.###.",
    "1": "..#../.##../..#../..#../..#../..#../.###.",
    "2": ".###./#...#/....#/...#./..#../.#.../#####",
    "3": "####./....#/....#/.###./....#/....#/####.",
    "4": "...#./..##./.#.#./#..#./#####/...#./...#.",
    "5": "#####/#..../####./....#/....#/#...#/.###.",
    "6": "..##./.#.../#..../####./#...#/#...#/.###.",
    "7": "#####/....#/...#./..#../.#.../.#.../.#...",
    "8": ".###./#...#/#...#/.###./#...#/#...#/.###.",
    "9": ".###./#...#/#...#/.####/....#/...#./.##..",
    " ": "...../...../...../...../...../...../.....",
    ".": "...../...../...../...../...../.##../.##..",
    ",": "...../...../...../...../.##../..#../.#...",
    ":": "...../.##../.##../...../.##../.##../.....",
    ";": "...../.##../.##../...../.##../..#../.#...",
    "-": "...../...../...../#####/...../...../.....",
    "_": "...../...../...../...../...../...../#####",
    "/": "...../....#/...#./..#../.#.../#..../.....",
    ">": ".#.../..#../...#./....#/...#./..#../.#...",
    "<": "...#./..#../.#.../#..../.#.../..#../...#.",
    "$": "..#../.####/#.#../.###./..#.#/####./..#..",
    "#": ".#.#./.#.#./#####/.#.#./#####/.#.#./.#.#.",
    "+": "...../..#../..#../#####/..#../..#../.....",
    "!": "..#../..#../..#../..#../..#../...../..#..",
    "?": ".###./#...#/....#/...#./..#../...../..#..",
    "(": "...#./..#../.#.../.#.../.#.../..#../...#.",
    ")": ".#.../..#../...#./...#./...#./..#../.#...",
}
ACUTE = "...#./..#../....."
TILDE = ".##.#/#.##./....."
ACCENTED = {
    "Á": ("A", ACUTE), "É": ("E", ACUTE), "Í": ("I", ACUTE),
    "Ó": ("O", ACUTE), "Ú": ("U", ACUTE), "Ñ": ("N", TILDE),
}


def rect(x, y, width, height, fill, extra=""):
    return f'<rect x="{x}" y="{y}" width="{width}" height="{height}" fill="{fill}"{extra}/>'


def sprite(x, y, rows, palette, scale):
    """Dibuja una grilla de caracteres; las corridas de un color son un solo rect."""
    out = []
    for row, line in enumerate(rows):
        start = 0
        for col in range(1, len(line) + 1):
            if col == len(line) or line[col] != line[start]:
                color = palette.get(line[start])
                if color:
                    out.append(rect(x + start * scale, y + row * scale,
                                    (col - start) * scale, scale, color))
                start = col
    return "".join(out)


def pixel_width(text, scale):
    return (len(text) * 6 - 1) * scale


def pixel_text(x, y, text, scale, color):
    """Texto en la fuente 5x7. Los acentos se dibujan sobre la línea (y - 3*scale)."""
    out = []
    for index, char in enumerate(text.upper()):
        base, accent = ACCENTED.get(char, (char, None))
        left = x + index * 6 * scale
        out.append(sprite(left, y, FONT.get(base, FONT["?"]).split("/"), {"#": color}, scale))
        if accent:
            out.append(sprite(left, y - 3 * scale, accent.split("/"), {"#": color}, scale))
    return "".join(out)


def mono(x, y, text, size, color, extra=""):
    return (f'<text x="{x}" y="{y}" font-family="{MONO}" font-size="{size}" '
            f'fill="{color}"{extra}>{escape(text)}</text>')


def svg_doc(width, height, title, body, style=""):
    if style:
        style = (f"<style>{style}@media (prefers-reduced-motion:reduce)"
                 "{*{animation:none!important}}</style>")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" shape-rendering="crispEdges" role="img">'
            f"<title>{escape(title)}</title>{style}{body}</svg>\n")


def card(width, height):
    return rect(1, 1, width - 2, height - 2, CARD,
                f' rx="12" stroke="{BORDER}" stroke-width="2" shape-rendering="auto"')


def number(value):
    return f"{value:,}".replace(",", ".")


def plural(value, one, many):
    return f"{number(value)} {one if value == 1 else many}"


# --- Habitación ---------------------------------------------------------------

LANGUAGE_STYLE = {  # nombre: (color de linguist, texto del lomo)
    "TypeScript": ("#3178c6", "TS"), "JavaScript": ("#f1e05a", "JS"),
    "Python": ("#3572a5", "PY"), "Java": ("#b07219", "JV"),
    "Kotlin": ("#a97bff", "KT"), "Shell": ("#89e051", "SH"),
    "Dockerfile": ("#5b7b85", "DK"), "PHP": ("#4f5d95", "PH"),
    "GDScript": ("#355570", "GD"), "C": ("#555555", "C"),
    "C++": ("#f34b7d", "C+"), "C#": ("#178600", "C#"),
    "Go": ("#00add8", "GO"), "Rust": ("#dea584", "RS"),
    "Swift": ("#f05138", "SW"), "Jupyter Notebook": ("#da5b0b", "NB"),
    "Vue": ("#41b883", "VU"), "Svelte": ("#ff3e00", "SV"),
    "Ruby": ("#701516", "RB"), "Dart": ("#00b4ab", "DA"),
}

ARCH = [
    "......a......", "......a......", ".....aaa.....", ".....aaa.....",
    "....aaaaa....", "....aaaaa....", "...aaaaaaa...", "...aaaaaaa...",
    "..aaaa.aaaa..", "..aaa...aaa..", ".aaaa...aaaa.", ".aa.......aa.",
    "a...........a",
]
LEAVES = [
    ".....g......", ".gg..g...gg.", ".gGg.g..gGg.", "..gGggg.gg..",
    "...ggGgGg...", ".....Gg.....", ".gg..G..gg..", "..ggGG.gGg..",
    ".....GGg....", ".....G......",
]
GODOT = [
    "..g.....g..", ".ggg.g.ggg.", ".ggggggggg.", "ggggggggggg", "gwwwgggwwwg",
    "gwkwgggwkwg", "gwwwgwgwwwg", "gg.g.g.g.gg", ".ggggggggg.",
]
GAMEPAD = [
    "...kkkk..kkkk...", ".kkggggkkggggkk.", "kgggkgggggggrggk", "kggkkkgggggbgrgk",
    "kgggkgggggggbggk", "kggggggkkggggggk", "kgggkkk..kkkgggk", ".kkk........kkk.",
]
PUG = [  # echado: cola enroscada a la izquierda, cabeza de frente a la derecha
    "..............bbbbbbbb..",
    "............mmbbbbbbbbmm",
    "..bbb.......mmmbbssbbmmm",
    ".b...b......mmbsbbbbsbmm",
    ".b.bbb......mbeeebbeeebm",
    "..b...bbbbbbsbbbmmmmbbb.",
    "...bbbbbbbbbsbbmmnnmmbb.",
    ".bbbbbbbbbbbsbmmmnnmmmb.",
    "bbbbbbssbbbbsbmmnmmnmmb.",
    "bbbbbsbbbbbbssbmmttmmbs.",
    "bbbbsbbbbbbbbssbbttbbss.",
    "bbbbsbbbbbbbbbbbsssbbbbb",
    "sssssbbbbssssbsbsbbsbsbb",
]


def language_style(name):
    if name in LANGUAGE_STYLE:
        return LANGUAGE_STYLE[name]
    digest = hashlib.md5(name.encode()).digest()
    return "#" + "".join(f"{80 + byte % 120:02x}" for byte in digest[:3]), name[:2].upper()


def readable_ink(color):
    r, g_, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return "#12141f" if 0.299 * r + 0.587 * g_ + 0.114 * b > 140 else "#ffffff"


def wall_and_floor():
    out = [rect(0, 0, 880, 440, "#1f2335")]
    out += [rect(x, 0, 32, 340, "#242a3e") for x in range(16, 880, 64)]
    out += [rect(0, 340, 880, 100, "#3b2b24"), rect(0, 340, 880, 8, "#5b4032")]
    for row, y in enumerate((376, 404, 432)):
        out.append(rect(0, y, 880, 4, "#2e211c"))
        out += [rect(x, y - 24, 4, 24, "#2e211c") for x in range(60 + row % 2 * 88, 880, 176)]
    return "".join(out)


def name_sign(name):
    scale = max(1, min(5, 424 // (len(name) * 6 - 1)))
    left = 440 - pixel_width(name, scale) // 2
    return (rect(212, 20, 456, 76, "#12141f") + rect(216, 24, 448, 68, "#f1e8d0")
            + pixel_text(left, 46, name, scale, "#2b1d14"))


def arch_corner():
    return (rect(40, 68, 112, 152, "#12141f") + rect(44, 72, 104, 144, "#0f1a24")
            + sprite(57, 80, ARCH, {"a": "#1793d1"}, 6)
            + pixel_text(61, 170, "ARCH", 3, "#f0f6fc")
            + pixel_text(79, 198, "BTW", 2, "#1793d1"))


def plant_with_pi():
    """Maceta con sensor cableado a una Raspberry Pi (raspiPlantGuard)."""
    out = [
        sprite(52, 226, LEAVES, {"g": "#5cb85c", "G": "#2f7d3a"}, 6),
        rect(56, 286, 64, 8, "#3a251b"),
        rect(52, 292, 72, 10, "#b5704a"),
        rect(58, 302, 60, 38, "#9c5b3d"),
        rect(64, 340, 48, 4, "#7e4630"),
        # sensor clavado en el sustrato
        rect(106, 272, 10, 18, "#2f8f5b"), rect(108, 268, 6, 4, "#d4af37"),
        # cables hacia la placa
        rect(112, 260, 4, 8, "#f85149"), rect(112, 260, 50, 4, "#f85149"),
        rect(158, 260, 4, 54, "#f85149"),
        rect(114, 274, 40, 4, "#f2cc60"), rect(150, 274, 4, 40, "#f2cc60"),
        # Raspberry Pi
        rect(142, 318, 78, 26, "#1f7a4d"),
        rect(162, 324, 20, 14, "#12141f"),
        rect(206, 321, 18, 8, "#c9d1d9"), rect(206, 333, 18, 8, "#c9d1d9"),
        rect(190, 326, 8, 8, "#30363d"),
        rect(148, 330, 6, 6, "#ff5d5d", ' class="led"'),
    ]
    out += [rect(x, 314, 4, 4, "#d4af37") for x in range(150, 200, 8)]
    return "".join(out)


def desk():
    return "".join([
        rect(260, 276, 12, 70, "#543a2a"), rect(608, 276, 12, 70, "#543a2a"),
        rect(236, 262, 408, 14, "#6b4a35"), rect(236, 262, 408, 4, "#835c43"),
        # lámpara
        '<polygon points="242,200 278,200 308,262 212,262" fill="#ffd866" opacity="0.14"/>',
        rect(242, 256, 32, 6, "#8a8f9c"), rect(256, 200, 4, 56, "#8a8f9c"),
        rect(248, 180, 24, 8, "#f2cc60"), rect(240, 188, 40, 12, "#f2cc60"),
        # taza humeante
        rect(608, 240, 20, 22, "#e6e1d3"), rect(628, 244, 8, 4, "#e6e1d3"),
        rect(632, 248, 4, 6, "#e6e1d3"), rect(628, 254, 8, 4, "#e6e1d3"),
        rect(612, 228, 4, 8, "#c9d1d9", ' class="steam"'),
        rect(620, 224, 4, 8, "#c9d1d9", ' class="steam late"'),
    ])


def monitor(commits):
    """Pantalla con los últimos commits; si no caben, suben en loop."""
    line_height, visible = 16, 6
    lines = [format_commit(c["repo"], c["message"], 40) for c in latest_commits(commits, 8)]
    scrolling = len(lines) > visible
    shown = lines * 2 if scrolling else lines or ["(sin commits recientes)"]
    text = "".join(mono(296, 154 + i * line_height, line, 12, "#7ee787")
                   for i, line in enumerate(shown))
    css = ""
    if scrolling:
        css = (f".log{{animation:log {len(lines) * 1.6:.1f}s steps({len(lines)}) infinite}}"
               f"@keyframes log{{to{{transform:translateY(-{len(lines) * line_height}px)}}}}")
    body = (rect(424, 248, 32, 10, "#3a3f52") + rect(392, 256, 96, 6, "#4a5068")
            + rect(280, 112, 320, 136, "#3a3f52") + rect(288, 120, 304, 120, "#0d1526")
            + mono(296, 136, "$ git log --oneline", 12, "#c9d1d9")
            + '<clipPath id="screen"><rect x="292" y="142" width="296" height="96"/></clipPath>'
            + f'<g clip-path="url(#screen)"><g class="log">{text}</g></g>')
    return body, css


def shelves(languages):
    out = [rect(660, 206, 196, 10, "#6b4a35"), rect(660, 278, 196, 10, "#6b4a35")]
    top = languages[:7]
    for index, (name, share) in enumerate(top):
        height = 48 + round(12 * share / top[0][1]) * 4
        x, y = 664 + index * 27, 206 - height
        color, label = language_style(name)
        out += [
            rect(x, y, 24, height, color),
            rect(x, y + 8, 24, 4, "#000000", ' opacity="0.25"'),
            pixel_text(x + (24 - pixel_width(label, 2)) // 2, 186, label, 2, readable_ink(color)),
        ]
    out += [  # cartucho de Godot y control
        rect(676, 226, 56, 52, "#59607a"), rect(682, 220, 44, 6, "#59607a"),
        rect(682, 232, 44, 38, "#e6edf3"),
        sprite(688, 237, GODOT, {"g": "#478cbf", "w": "#ffffff", "k": "#414042"}, 3),
        sprite(756, 238, GAMEPAD,
               {"k": "#6e7681", "g": "#c9d1d9", "r": "#f85149", "b": "#58a6ff"}, 5),
    ]
    return "".join(out)


def sleeping_pug(pet):
    palette = {"b": pet["body"], "s": pet["shade"], "m": pet["mask"],
               "e": "#1a100c", "n": "#120c0a", "t": "#e88a8a"}
    snore = "".join(
        f'<g class="zz" style="animation-delay:{delay}s">{pixel_text(x, y, "Z", 2, "#c9d1d9")}</g>'
        for delay, (x, y) in enumerate(((812, 312), (826, 300), (842, 292)))
    )
    return (rect(668, 372, 160, 12, "#5a3d6b") + rect(680, 384, 136, 4, "#47305a")
            + sprite(686, 311, PUG, palette, 5) + snore)


ROOM_CSS = (
    ".led{animation:blink 1.2s steps(1) infinite}"
    "@keyframes blink{50%{fill:#5a1f1f}}"
    ".steam{animation:rise 3s linear infinite}.late{animation-delay:1.5s}"
    "@keyframes rise{from{transform:translateY(4px);opacity:.8}"
    "to{transform:translateY(-12px);opacity:0}}"
    ".zz{animation:zz 3s linear infinite backwards}"
    "@keyframes zz{0%{opacity:0;transform:translateY(8px)}35%{opacity:1}"
    "100%{opacity:0;transform:translateY(-10px)}}"
)


def room_svg(config, commits, languages):
    screen, screen_css = monitor(commits)
    title = (f"Habitación pixel-art de {config['name']}: terminal con los últimos commits, "
             "planta conectada a una Raspberry Pi, póster de Arch, cartucho de Godot "
             "y un pug durmiendo")
    if languages:
        title += ". En la repisa, un libro por lenguaje: " + ", ".join(n for n, _ in languages[:7])
    body = ('<clipPath id="frame"><rect width="880" height="440" rx="12"/></clipPath>'
            '<g clip-path="url(#frame)">'
            + wall_and_floor() + name_sign(config["name"]) + arch_corner() + plant_with_pi()
            + desk() + screen + shelves(languages) + sleeping_pug(config["pet"]) + "</g>")
    return svg_doc(880, 440, title, body, ROOM_CSS + screen_css)


# --- Tarjetas -----------------------------------------------------------------

HEADERS = {"sobre-mi": "Sobre mí", "proyectos": "Proyectos", "actividad": "Actividad"}
HEAT = ["#21262d", "#0e4429", "#006d32", "#26a641", "#39d353"]
MONTHS = "Ene Feb Mar Abr May Jun Jul Ago Sep Oct Nov Dic".split()

PROJECT_SPRITES = {  # nombre: (grilla 12x12, paleta, fondo)
    "coin": ([
        "....oooo....", "..ooyyyyoo..", ".oyyyyyyyyo.", ".oyydyydyyo.",
        "oyyydydyyyyo", "oyyyddyyyyyo", "oyyyddyyyyyo", "oyyydydyyyyo",
        ".oyydyydyyo.", ".oyyyyyyyyo.", "..ooyyyyoo..", "....oooo....",
    ], {"y": "#f2cc60", "o": "#b8860b", "d": "#7a5200"}, "#3d3116"),
    "browser": ([  # el portafolio: ventana con un cubo en 3D
        "oooooooooooo", "orygoooooooo", "oooooooooooo", "obbbbbbbbbbo",
        "obbbbccbbbbo", "obbccccccbbo", "obbllldddbbo", "obbllldddbbo",
        "obbllldddbbo", "obbbllddbbbo", "obbbbbbbbbbo", "oooooooooooo",
    ], {"o": "#8b949e", "b": "#0d1117", "r": "#f85149", "y": "#f2cc60",
        "g": "#56d364", "c": "#a5d6ff", "l": "#58a6ff", "d": "#1f6feb"}, "#1c2333"),
    "shield": ([  # Custos, el guardián
        "oooooooooooo", "obbbbbbbbbbo", "obbbbbbbbbbo", "obbbwwwwbbbo",
        "obbwwddwwbbo", "obbwwddwwbbo", "obbbwwwwbbbo", ".obbbbbbbbo.",
        ".obbbbbbbbo.", "..obbbbbbo..", "...obbbbo...", ".....oo.....",
    ], {"o": "#1f6feb", "b": "#58a6ff", "w": "#e6edf3", "d": "#0d1b33"}, "#14294a"),
    "critter": ([  # el personaje de tokenNotch
        "............", "..o......o..", "..oo....oo..", "..oooooooo..",
        ".oooooooooo.", ".ooeooooeoo.", ".oeoeooeoeo.", ".oooooooooo.",
        ".dddddddddd.", "..oo....oo..", "..oo....oo..", "............",
    ], {"o": "#d97757", "d": "#a9573c", "e": "#2b1a14"}, "#3d241b"),
}


def stats_svg(year, contributions, repos, languages, active_days):
    # Contribuciones y no commits: GitHub no desglosa las privadas.
    figures = [(contributions, f"APORTES {year}"), (repos, "REPOS PÚBLICOS"),
               (languages, "LENGUAJES"), (active_days, "DÍAS ACTIVOS")]
    body = card(880, 112) + "".join(
        pixel_text(28 + i * 220, 24, number(value), 6, INK)
        + pixel_text(28 + i * 220, 80, label, 2, MUTED)
        for i, (value, label) in enumerate(figures)
    )
    title = (f"{plural(contributions, 'contribución', 'contribuciones')} en {year}, "
             f"{plural(repos, 'repositorio', 'repositorios')} públicos, "
             f"{plural(languages, 'lenguaje', 'lenguajes')} y "
             f"{plural(active_days, 'día activo', 'días activos')} en el último año")
    return svg_doc(880, 112, title, body)


def activity_svg(days, today):
    out = [card(880, 220)]
    if days:
        first = dt.date.fromisoformat(days[0][0])
        sunday = first - dt.timedelta(days=(first.weekday() + 1) % 7)
        months = {}
        for date, _, level in days:
            day = dt.date.fromisoformat(date)
            week, weekday = divmod((day - sunday).days, 7)
            months.setdefault(week, day.month)
            out.append(rect(24 + week * 12, 66 + weekday * 12, 8, 8, HEAT[level], ' class="day"'))
        starts = [w for w in months if w == 0 or months[w] != months.get(w - 1)]
        for week, following in zip(starts, starts[1:] + [len(months) + 3]):
            if following - week >= 3:  # sin espacio, la etiqueta se pisaría
                out.append(mono(24 + week * 12, 54, MONTHS[months[week] - 1], 11, MUTED))
    out.append(mono(24, 176, "Menos", 11, MUTED))
    out += [rect(64 + i * 12, 168, 8, 8, color) for i, color in enumerate(HEAT)]
    out.append(mono(128, 176, "Más", 11, MUTED))

    current, best = compute_streaks([(d, c) for d, c, _ in days], today)
    total = sum(count for _, count, _ in days)
    blocks = [("RACHA ACTUAL", plural(current, "día", "días")),
              ("MEJOR RACHA", plural(best, "día", "días")),
              ("ÚLTIMO AÑO", number(total))]
    for i, (label, value) in enumerate(blocks):
        y = 24 + i * 66
        out += [pixel_text(704, y, label, 2, MUTED), pixel_text(704, y + 24, value, 3, INK)]
    title = (f"Actividad del último año: {plural(total, 'contribución', 'contribuciones')}, "
             f"racha actual de {plural(current, 'día', 'días')} y "
             f"mejor racha de {plural(best, 'día', 'días')}")
    return svg_doc(880, 220, title, "".join(out))


OVERVIEW_ROWS = [  # (clave, etiqueta, color, singular, plural)
    ("private", "PRIVADOS", "#6e7681", "aporte privado", "aportes privados"),
    ("commits", "COMMITS", "#39d353", "commit público", "commits públicos"),
    ("pull_requests", "PULL REQUESTS", "#a371f7",
     "pull request público", "pull requests públicos"),
    ("issues", "ISSUES", "#f0883e", "issue público", "issues públicos"),
    ("reviews", "REVISIONES", "#58a6ff", "revisión pública", "revisiones públicas"),
]
BAR_X, BAR_WIDTH, NAMES_LENGTH = 200, 512, 88


def fit_names(names, width):
    """Une nombres hasta `width` caracteres; los que no caben se resumen en "y N más"."""
    for shown in range(len(names), 0, -1):
        hidden = len(names) - shown
        rest = f" y {hidden} más" if hidden else ""
        line = ", ".join(names[:shown]) + rest
        if len(line) <= width:
            return line
    return truncate(names[0], width - len(rest)) + rest


def overview_svg(breakdown):
    """Barras por tipo de aporte (sin las vacías) y los repos públicos con aportes."""
    rows = [row for row in OVERVIEW_ROWS if breakdown[row[0]]]
    out = [pixel_text(24, 24, "DESGLOSE DEL ÚLTIMO AÑO", 2, MUTED)]
    y = 64  # centro de la fila
    for key, label, color, _, _ in rows:
        value = breakdown[key]
        # Escala lineal, en pasos de 4 px y con un mínimo para que se vea.
        width = max(4, round(value / max(breakdown[r[0]] for r in rows) * BAR_WIDTH / 4) * 4)
        figure = number(value)
        out += [pixel_text(24, y - 7, label, 2, MUTED),
                rect(BAR_X, y - 8, width, 16, color, ' class="bar"'),
                pixel_text(856 - pixel_width(figure, 3), y - 10, figure, 3, INK)]
        y += 32
    if not rows:
        out.append(mono(24, y + 4, "(sin aportes en el último año)", 13, MUTED))
        y += 32
    repos = breakdown["repos"]
    if repos:
        out += [pixel_text(24, y + 4, "APORTÉ EN", 2, MUTED),
                mono(148, y + 17, fit_names(repos, NAMES_LENGTH), 13, INK)]
        y += 36
    title = "Desglose de aportes del último año: " + ", ".join(
        plural(breakdown[key], one, many) for key, _, _, one, many in OVERVIEW_ROWS)
    if repos:
        title += ". Repos públicos con aportes: " + ", ".join(repos)
    return svg_doc(880, y, title, card(880, y) + "".join(out))


def header_svg(label):
    text = f"> {label}"
    start = pixel_width(text, 4) + 40
    dashes = "".join(rect(x, 30, 8, 4, MUTED, ' opacity="0.45"') for x in range(start, 872, 16))
    return svg_doc(880, 56, label, pixel_text(8, 18, text, 4, GREEN) + dashes)


def project_svg(project):
    rows, palette, tint = PROJECT_SPRITES[project["sprite"]]
    out = [card(430, 150), rect(16, 27, 96, 96, tint, ' rx="8" shape-rendering="auto"'),
           sprite(28, 39, rows, palette, 6),
           mono(128, 44, project["title"], 17, INK, ' font-weight="bold"')]
    out += [mono(128, 70 + i * 18, line, 12, "#9da7b3")
            for i, line in enumerate(wrap_text(project["description"], 38, 2))]
    x = 128
    for tag in project["tags"]:
        width = round(len(tag) * 6.6) + 14
        out += [rect(x, 108, width, 20, "#21262d", ' rx="4" shape-rendering="auto"'),
                mono(x + 7, 122, tag, 11, "#c9d1d9")]
        x += width + 6
    title = f"{project['title']}: {project['description']} ({', '.join(project['tags'])})"
    return svg_doc(430, 150, title, "".join(out))


def build_svgs(data, config):
    today = dt.date.fromisoformat(data["today"])
    days = data["days"]
    languages = rank_languages(data["languages"], config["ignored_languages"])
    svgs = {
        "room.svg": room_svg(config, data["commits"], languages),
        "stats.svg": stats_svg(today.year, data["year_contributions"], data["repo_count"],
                               len(languages), sum(1 for _, count, _ in days if count)),
        "activity.svg": activity_svg(days, today),
        "overview.svg": overview_svg(data["breakdown"]),
    }
    for slug, label in HEADERS.items():
        svgs[f"h-{slug}.svg"] = header_svg(label)
    for project in config["projects"]:
        svgs[f"project-{project['slug']}.svg"] = project_svg(project)
    return svgs


# --- Descarga -----------------------------------------------------------------

LEVELS = ["NONE", "FIRST_QUARTILE", "SECOND_QUARTILE", "THIRD_QUARTILE", "FOURTH_QUARTILE"]
BY_REPO = ("(maxRepositories: 100) "
           "{ repository { name isPrivate owner { login } } contributions { totalCount } }")
BREAKDOWN_FIELDS = "\n      ".join(
    ["restrictedContributionsCount"]
    + [f"{total}\n      {detail}{BY_REPO}" for _, total, detail in CONTRIBUTION_KINDS])
CONTRIBUTIONS = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    recent: contributionsCollection {
      contributionCalendar {
        weeks { contributionDays { date contributionCount contributionLevel } }
      }
      %s
    }
    year: contributionsCollection(from: $from, to: $to) {
      contributionCalendar { totalContributions }
    }
  }
}
""" % BREAKDOWN_FIELDS


class ApiError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(f"{message} (HTTP {status})")
        self.status = status


class GitHubApi:
    def __init__(self, token):
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "pixel-readme",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _request(self, path, payload=None):
        request = urllib.request.Request(
            "https://api.github.com" + path,
            data=None if payload is None else json.dumps(payload).encode(),
            headers=self.headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            raise ApiError(error.code, f"GitHub falló en {path}") from error

    def get(self, path):
        return self._request(path)

    def graphql(self, query, variables):
        body = self._request("/graphql", {"query": query, "variables": variables})
        if body.get("errors"):
            raise ApiError(200, f"GraphQL: {body['errors'][0]['message']}")
        return body["data"]


def fetch_data(config, api, today):
    """Reúne los datos. Solo consulta repos públicos propios: nunca /user/repos."""
    user = config["user"]
    repos, page = [], 1
    while True:
        batch = api.get(f"/users/{user}/repos?type=owner&per_page=100&page={page}")
        repos += batch
        if len(batch) < 100:
            break
        page += 1
    mine = select_repos(repos, config["exclude_repos"])

    languages = {r["name"]: api.get(f"/repos/{user}/{r['name']}/languages") for r in mine}

    commits = []
    for repo in mine[:6]:
        try:
            found = api.get(f"/repos/{user}/{repo['name']}/commits?author={user}&per_page=5")
        except ApiError as error:
            if error.status != 409:  # 409: repositorio vacío
                raise
            continue
        commits += [{"repo": repo["name"], "message": c["commit"]["message"],
                     "date": c["commit"]["committer"]["date"]} for c in found]

    answer = api.graphql(CONTRIBUTIONS, {
        "login": user,
        "from": f"{today.year}-01-01T00:00:00Z",
        "to": f"{today.isoformat()}T23:59:59Z",
    })["user"]
    weeks = answer["recent"]["contributionCalendar"]["weeks"]
    days = [[d["date"], d["contributionCount"], LEVELS.index(d["contributionLevel"])]
            for week in weeks for d in week["contributionDays"]]

    return {
        "today": today.isoformat(),
        "commits": latest_commits(commits, 8),
        "languages": languages,
        "repo_count": len(mine),
        "year_contributions": answer["year"]["contributionCalendar"]["totalContributions"],
        "days": days,
        "breakdown": contribution_breakdown(answer["recent"], user, config["exclude_repos"]),
    }


# --- Línea de comandos --------------------------------------------------------


def main(argv=None, api=None):
    here = pathlib.Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Genera los SVG del README de perfil.")
    parser.add_argument("--out", default="dist", type=pathlib.Path)
    parser.add_argument("--config", default=here / "config.json", type=pathlib.Path)
    parser.add_argument("--fixture", type=pathlib.Path, help="dibuja desde un JSON, sin red")
    parser.add_argument("--dump", type=pathlib.Path, help="guarda los datos descargados")
    args = parser.parse_args(argv)
    config = json.loads(args.config.read_text(encoding="utf-8"))

    if args.fixture:
        data = json.loads(args.fixture.read_text(encoding="utf-8"))
    else:
        if api is None:
            token = os.environ.get("GH_TOKEN")
            if not token:
                print("Falta la variable GH_TOKEN (o usa --fixture).", file=sys.stderr)
                return 1
            api = GitHubApi(token)
        try:
            data = fetch_data(config, api, dt.datetime.now(ZoneInfo(config["timezone"])).date())
        except (ApiError, OSError) as error:
            # No se escribe nada: se conserva la versión ya publicada.
            print(f"No se pudieron descargar los datos: {error}", file=sys.stderr)
            return 1

    if args.dump:
        args.dump.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    svgs = build_svgs(data, config)  # todo se dibuja antes de escribir
    args.out.mkdir(parents=True, exist_ok=True)
    for name, svg in svgs.items():
        (args.out / name).write_text(svg, encoding="utf-8")
    print(f"{len(svgs)} archivos en {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
