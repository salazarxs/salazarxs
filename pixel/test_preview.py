import contextlib
import io
import os
import pathlib
import re
import subprocess
import tempfile
import unittest
from unittest import mock

import generate as g
import preview as p

HERE = pathlib.Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "sample.json"
BRANCH = "https://raw.githubusercontent.com/salazarxs/salazarxs/pixel/"


class Localize(unittest.TestCase):
    def test_images_and_links_of_the_pixel_branch_become_local_files(self):
        html = f'<a href="{BRANCH}room.svg"><img src="{BRANCH}room.svg" alt="x"></a>'
        self.assertEqual(p.localize(html, "salazarxs"),
                         '<a href="room.svg"><img src="room.svg" alt="x"></a>')

    def test_external_images_are_left_alone(self):
        html = ('<img src="https://camo.githubusercontent.com/abc" '
                'data-canonical-src="https://img.shields.io/badge/a-b-fff">'
                '<img src="https://raw.githubusercontent.com/salazarxs/salazarxs/output/s.svg">')
        self.assertEqual(p.localize(html, "salazarxs"), html)


class ScrubEmail(unittest.TestCase):
    def test_mailto_addresses_are_replaced(self):
        text = '<a href="mailto:alguien@dominio.cl">Email</a> [otro](mailto:b.c@d.io) fin'
        self.assertEqual(
            p.scrub_email(text),
            '<a href="mailto:correo@ejemplo.com">Email</a> [otro](mailto:correo@ejemplo.com) fin')


class Page(unittest.TestCase):
    def test_wraps_the_readme_with_theme_and_width_controls(self):
        html = p.page("<p>hola</p>", "salazarxs", "README.v2.md")
        self.assertIn("<p>hola</p>", html)
        self.assertIn('class="markdown-body"', html)
        self.assertIn("salazarxs / README.v2.md", html)
        for label in ("Claro", "Oscuro", "Móvil"):
            self.assertIn(f">{label}</button>", html)
        for theme in ("light", "dark"):
            self.assertIn(f"github-markdown-{theme}.min.css", html)


class Token(unittest.TestCase):
    def test_environment_variable_wins(self):
        with mock.patch.dict(os.environ, {"GH_TOKEN": "del-entorno"}), \
                mock.patch.object(p.subprocess, "run") as run:
            self.assertEqual(p.resolve_token(), "del-entorno")
        run.assert_not_called()

    def test_asks_gh_when_there_is_no_variable(self):
        answer = subprocess.CompletedProcess([], 0, stdout="de-gh\n")
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(p.subprocess, "run", return_value=answer):
            self.assertEqual(p.resolve_token(), "de-gh")

    def test_none_when_gh_is_missing_or_logged_out(self):
        for failure in (FileNotFoundError(), subprocess.CalledProcessError(1, "gh")):
            with mock.patch.dict(os.environ, {}, clear=True), \
                    mock.patch.object(p.subprocess, "run", side_effect=failure):
                self.assertIsNone(p.resolve_token())


class Main(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = pathlib.Path(folder.name) / "dist"
        self.sent = []
        self.opened = []

    def render(self, markdown, token):
        """GitHub de mentira: devuelve el markdown tal cual y lo anota."""
        self.sent.append(markdown)
        return markdown

    def run_main(self, *args, render=None):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors), \
                mock.patch.dict(os.environ, {"GH_TOKEN": "x"}):
            code = p.main(["--out", str(self.out), "--fixture", str(FIXTURE),
                           "--no-tests", *args],
                          render=render or self.render, open_page=self.opened.append)
        return code, output.getvalue(), errors.getvalue()

    def test_writes_the_page_next_to_every_svg(self):
        code, output, _ = self.run_main("--no-open")
        self.assertEqual(code, 0)
        self.assertEqual(len(list(self.out.glob("*.svg"))), 10)
        self.assertTrue((self.out / "preview.html").exists())
        self.assertEqual(self.opened, [])
        self.assertIn("omitido en local", output)

    def test_the_real_email_is_never_sent(self):
        self.run_main("--no-open")
        addresses = re.findall(r"mailto:([^\"')\s]+)", self.sent[0])
        self.assertEqual(addresses, ["correo@ejemplo.com"])

    def test_every_local_image_in_the_page_exists(self):
        self.run_main("--no-open")
        html = (self.out / "preview.html").read_text(encoding="utf-8")
        local = re.findall(r'<img src="(?!https:)([^"]+)"', html)
        self.assertEqual(len(local), 10)
        for name in local:
            self.assertTrue((self.out / name).exists(), name)

    def test_opens_the_page_by_default(self):
        self.run_main()
        self.assertEqual(self.opened, [(self.out / "preview.html").resolve().as_uri()])

    def test_render_failure_is_explained(self):
        def broken(markdown, token):
            raise g.ApiError(403, "GitHub falló en /markdown")

        code, _, errors = self.run_main(render=broken)
        self.assertEqual(code, 1)
        self.assertIn("HTTP 403", errors)
        self.assertEqual(self.opened, [])

    def test_failing_tests_stop_the_run(self):
        failed = subprocess.CompletedProcess([], 1)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(p.subprocess, "run", return_value=failed):
            code = p.main(["--out", str(self.out), "--fixture", str(FIXTURE)],
                          render=self.render, open_page=self.opened.append)
        self.assertEqual(code, 1)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
