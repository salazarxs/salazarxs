#!/usr/bin/env python3
"""Corre en local los pasos del workflow Pixel y muestra el README como en GitHub.

    python3 pixel/preview.py
    python3 pixel/preview.py --fixture pixel/fixtures/sample.json

Publicar es lo único que se omite. El README se envía a la API de GitHub para
renderizarlo, con las direcciones de correo reemplazadas.
"""

import argparse
import json
import os
import pathlib
import re
import string
import subprocess
import sys
import urllib.error
import urllib.request
import webbrowser

import generate

ROOT = pathlib.Path(__file__).resolve().parent.parent
CSS = ("https://cdnjs.cloudflare.com/ajax/libs/github-markdown-css/5.9.0/"
       "github-markdown-{}.min.css")

PAGE = string.Template("""<!doctype html>
<html lang="es">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vista previa del README</title>
<link rel="stylesheet" id="css-light" href="$light">
<link rel="stylesheet" id="css-dark" href="$dark" media="not all">
<style>
body{margin:0;padding:24px 16px;background:#fff;color:#1f2328;
  font:14px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
body.oscuro{background:#0d1117;color:#e6edf3}
nav{display:flex;gap:8px;justify-content:center;margin-bottom:16px}
button{font:inherit;padding:6px 14px;border-radius:6px;border:1px solid #8b949e66;
  background:transparent;color:inherit;cursor:pointer}
button[aria-pressed="true"]{background:#238636;border-color:#238636;color:#fff}
.caja{box-sizing:border-box;max-width:896px;margin:0 auto;padding:24px;
  border:1px solid #8b949e66;border-radius:6px}
body.movil .caja{max-width:375px;padding:16px}
.ruta{font:12px ui-monospace,SFMono-Regular,Menlo,monospace;opacity:.7;margin-bottom:16px}
.caja .markdown-body{background:transparent}
</style>
<body>
<nav>
  <button type="button" id="claro">Claro</button>
  <button type="button" id="oscuro">Oscuro</button>
  <button type="button" id="movil">Móvil</button>
</nav>
<div class="caja">
<div class="ruta">$path</div>
<article class="markdown-body">
$body
</article>
</div>
<script>
const $$ = id => document.getElementById(id);
function tema(oscuro) {
  $$('css-light').media = oscuro ? 'not all' : 'all';
  $$('css-dark').media = oscuro ? 'all' : 'not all';
  document.body.classList.toggle('oscuro', oscuro);
  $$('claro').setAttribute('aria-pressed', !oscuro);
  $$('oscuro').setAttribute('aria-pressed', oscuro);
}
function movil(activo) {
  document.body.classList.toggle('movil', activo);
  $$('movil').setAttribute('aria-pressed', activo);
}
const hash = location.hash;
tema(hash.includes('oscuro') ||
     (!hash.includes('claro') && matchMedia('(prefers-color-scheme: dark)').matches));
movil(hash.includes('movil'));
$$('claro').onclick = () => tema(false);
$$('oscuro').onclick = () => tema(true);
$$('movil').onclick = () => movil(!document.body.classList.contains('movil'));
</script>
""")


def scrub_email(markdown):
    return re.sub(r"mailto:[^\"')\s]+", "mailto:correo@ejemplo.com", markdown)


def localize(html, user):
    """Apunta a los archivos locales lo que en GitHub saldrá de la rama pixel."""
    branch = f"https://raw.githubusercontent.com/{user}/{user}/pixel/"
    return re.sub(rf'\b(src|href)="{re.escape(branch)}', r'\1="', html)


def page(body, user, filename):
    return PAGE.substitute(body=body, path=f"{user} / {filename}",
                           light=CSS.format("light"), dark=CSS.format("dark"))


def resolve_token():
    if os.environ.get("GH_TOKEN"):
        return os.environ["GH_TOKEN"]
    try:
        answer = subprocess.run(["gh", "auth", "token"],
                                capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return answer.stdout.strip() or None


def render_markdown(markdown, token):
    """Usa el motor de GitHub en modo "markdown", el de los README."""
    # Sin token también funciona, con un límite de peticiones más bajo.
    headers = generate.GitHubApi(token).headers if token else {"User-Agent": "pixel-readme"}
    request = urllib.request.Request(
        "https://api.github.com/markdown",
        data=json.dumps({"text": markdown, "mode": "markdown"}).encode(),
        headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        raise generate.ApiError(error.code, "GitHub falló en /markdown") from error


def main(argv=None, render=None, open_page=None):
    # Tras el cambio de versión, el README v2 pasa a llamarse README.md.
    readme = ROOT / "README.v2.md"
    parser = argparse.ArgumentParser(description="Vista previa local del workflow Pixel.")
    parser.add_argument("--readme", type=pathlib.Path,
                        default=readme if readme.exists() else ROOT / "README.md")
    parser.add_argument("--out", type=pathlib.Path, default=ROOT / "dist")
    parser.add_argument("--fixture", type=pathlib.Path, help="datos de ejemplo, sin descargar")
    parser.add_argument("--no-tests", action="store_true")
    parser.add_argument("--no-open", action="store_true", help="no abrir el navegador")
    args = parser.parse_args(argv)

    if not args.no_tests:
        print("[1/4] Tests", flush=True)
        tests = [sys.executable, "-m", "unittest", "discover", "-q", "-s", str(ROOT / "pixel")]
        if subprocess.run(tests).returncode:
            print("Los tests fallaron; no se dibuja nada.", file=sys.stderr)
            return 1

    print("[2/4] Dibujar los SVG", flush=True)
    token = resolve_token()
    draw = ["--out", str(args.out)]
    if args.fixture:
        draw += ["--fixture", str(args.fixture)]
    code = generate.main(draw, api=generate.GitHubApi(token) if token else None)
    if code:
        return code

    print("[3/4] Publicar en la rama pixel: omitido en local")

    print("[4/4] Renderizar el README", flush=True)
    config = json.loads((ROOT / "pixel" / "config.json").read_text(encoding="utf-8"))
    markdown = scrub_email(args.readme.read_text(encoding="utf-8"))
    try:
        html = (render or render_markdown)(markdown, token)
    except (generate.ApiError, OSError) as error:
        print(f"No se pudo renderizar el README: {error}", file=sys.stderr)
        return 1
    target = args.out / "preview.html"
    target.write_text(page(localize(html, config["user"]), config["user"], args.readme.name),
                      encoding="utf-8")
    print(target)
    if not args.no_open:
        (open_page or webbrowser.open)(target.resolve().as_uri())
    return 0


if __name__ == "__main__":
    sys.exit(main())
