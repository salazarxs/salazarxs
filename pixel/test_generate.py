import contextlib
import datetime as dt
import io
import json
import os
import pathlib
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

import generate as g

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
SVG = "{http://www.w3.org/2000/svg}"


def days(*counts, end="2026-11-30"):
    """Días consecutivos que terminan en `end`, como (fecha, contribuciones)."""
    last = dt.date.fromisoformat(end)
    first = last - dt.timedelta(days=len(counts) - 1)
    return [((first + dt.timedelta(days=i)).isoformat(), c) for i, c in enumerate(counts)]


TODAY = dt.date(2026, 11, 30)


class Streaks(unittest.TestCase):
    def test_current_streak_reaching_today(self):
        self.assertEqual(g.compute_streaks(days(0, 1, 2, 3), TODAY), (3, 3))

    def test_broken_streak_keeps_best(self):
        self.assertEqual(g.compute_streaks(days(1, 1, 1, 0, 0, 2), TODAY), (1, 3))

    def test_today_without_contributions_does_not_break_the_streak(self):
        self.assertEqual(g.compute_streaks(days(0, 4, 4, 0), TODAY), (2, 2))

    def test_empty_yesterday_breaks_the_streak(self):
        self.assertEqual(g.compute_streaks(days(5, 0, 0), TODAY), (0, 1))

    def test_calendar_ending_before_today_with_zero_has_no_streak(self):
        self.assertEqual(g.compute_streaks(days(3, 0, end="2026-11-29"), TODAY), (0, 1))

    def test_future_days_are_ignored(self):
        self.assertEqual(g.compute_streaks(days(2, 2, 0, end="2026-12-01"), TODAY), (2, 2))

    def test_no_days(self):
        self.assertEqual(g.compute_streaks([], TODAY), (0, 0))


class CommitLines(unittest.TestCase):
    def test_only_the_first_line_of_the_message_is_shown(self):
        self.assertEqual(g.format_commit("repo", "fix: algo\n\ndetalle largo", 40), "repo: fix: algo")

    def test_long_lines_are_truncated_with_ellipsis(self):
        line = g.format_commit("repo", "x" * 100, 20)
        self.assertEqual(len(line), 20)
        self.assertTrue(line.endswith("…"))

    def test_control_characters_are_removed(self):
        self.assertEqual(g.format_commit("r", "a\x00b\tc\x1b", 40), "r: a b c")

    def test_latest_commits_are_merged_by_date_newest_first(self):
        commits = [
            {"repo": "a", "message": "viejo", "date": "2026-01-01T00:00:00Z"},
            {"repo": "b", "message": "nuevo", "date": "2026-03-01T00:00:00Z"},
            {"repo": "a", "message": "medio", "date": "2026-02-01T00:00:00Z"},
        ]
        self.assertEqual([c["message"] for c in g.latest_commits(commits, 2)], ["nuevo", "medio"])


class Repos(unittest.TestCase):
    def test_forks_private_and_excluded_repos_are_dropped_and_sorted_by_push(self):
        def repo(name, pushed, **extra):
            return {"name": name, "pushed_at": pushed, "fork": False, "private": False, **extra}

        repos = [
            repo("viejo", "2024-01-01T00:00:00Z"),
            repo("fork", "2026-01-01T00:00:00Z", fork=True),
            repo("secreto", "2026-01-01T00:00:00Z", private=True),
            repo("perfil", "2026-01-01T00:00:00Z"),
            repo("nuevo", "2025-01-01T00:00:00Z"),
        ]
        self.assertEqual([r["name"] for r in g.select_repos(repos, ["perfil"])], ["nuevo", "viejo"])


class Languages(unittest.TestCase):
    def test_ranking_sums_repos_and_skips_ignored_languages(self):
        per_repo = {
            "a": {"TypeScript": 300, "HTML": 9000},
            "b": {"TypeScript": 300, "Python": 400},
            "c": {"Java": 1},
        }
        ranked = g.rank_languages(per_repo, ["html"])
        self.assertEqual([name for name, _ in ranked], ["TypeScript", "Python", "Java"])
        self.assertAlmostEqual(ranked[0][1], 600 / 1001)

    def test_no_languages(self):
        self.assertEqual(g.rank_languages({}, []), [])


class TextWrapping(unittest.TestCase):
    def test_wraps_on_words(self):
        self.assertEqual(g.wrap_text("uno dos tres", 7, 2), ["uno dos", "tres"])

    def test_overflow_ends_with_ellipsis(self):
        lines = g.wrap_text("uno dos tres cuatro cinco", 8, 2)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[-1].endswith("…"))
        self.assertTrue(all(len(line) <= 8 for line in lines))


class Pixels(unittest.TestCase):
    def test_consecutive_pixels_of_one_color_become_a_single_rect(self):
        self.assertEqual(
            g.sprite(0, 0, ["aa.a"], {"a": "#fff"}, 4),
            '<rect x="0" y="0" width="8" height="4" fill="#fff"/>'
            '<rect x="12" y="0" width="4" height="4" fill="#fff"/>',
        )

    def test_text_width(self):
        self.assertEqual(g.pixel_width("AB", 5), 55)

    def test_font_covers_spanish_uppercase_digits_and_symbols(self):
        unknown = g.pixel_text(0, 0, "?", 2, "#fff")
        for char in "ABCDEFGHIJKLMNOPQRSTUVWXYZÁÉÍÓÚÑ0123456789.,:-_/>$#+!()":
            self.assertNotEqual(g.pixel_text(0, 0, char, 2, "#fff"), unknown, char)

    def test_accent_is_drawn_above_the_letter(self):
        self.assertIn('y="-', g.pixel_text(0, 0, "Í", 2, "#fff"))
        self.assertNotIn('y="-', g.pixel_text(0, 0, "I", 2, "#fff"))

    def test_unknown_characters_fall_back_to_a_question_mark(self):
        self.assertEqual(g.pixel_text(0, 0, "ë", 2, "#fff"), g.pixel_text(0, 0, "?", 2, "#fff"))


def load_fixture():
    return json.loads((HERE / "fixtures" / "sample.json").read_text(encoding="utf-8"))


def load_config():
    return json.loads((HERE / "config.json").read_text(encoding="utf-8"))


def texts(svg):
    return ["".join(node.itertext()) for node in ET.fromstring(svg).iter(SVG + "text")]


class Cards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config()
        cls.svgs = g.build_svgs(load_fixture(), cls.config)

    def test_all_files_are_generated(self):
        projects = {f"project-{p['slug']}.svg" for p in self.config["projects"]}
        fixed = {"room.svg", "stats.svg", "activity.svg",
                 "h-sobre-mi.svg", "h-proyectos.svg", "h-actividad.svg"}
        self.assertEqual(set(self.svgs), fixed | projects)

    def test_every_svg_is_valid_titled_and_small(self):
        for name, svg in self.svgs.items():
            root = ET.fromstring(svg)
            self.assertTrue(root.find(SVG + "title").text, name)
            self.assertLess(len(svg.encode()), 300_000, name)

    def test_no_placeholders_or_foreign_users(self):
        for name, svg in self.svgs.items():
            for leftover in ("{{", "octocat", "None", "gitskins"):
                self.assertNotIn(leftover, svg, name)

    def test_animations_respect_reduced_motion(self):
        for name, svg in self.svgs.items():
            if "@keyframes" in svg:
                self.assertIn("prefers-reduced-motion", svg, name)

    def test_monitor_shows_the_latest_commits(self):
        shown = texts(self.svgs["room.svg"])
        self.assertIn("$ git log --oneline", shown)
        self.assertTrue(any(t.startswith("desarrollo-movil: feat:") for t in shown))

    def test_hostile_commit_messages_are_escaped(self):
        data = load_fixture()
        data["commits"] = [{"repo": "r", "message": '<b> & "c" </svg>', "date": "2026-01-01T00:00:00Z"}]
        room = g.build_svgs(data, self.config)["room.svg"]
        self.assertIn('r: <b> & "c" </svg>', texts(room))

    def test_room_survives_an_account_with_no_commits_or_languages(self):
        data = load_fixture()
        data.update(commits=[], languages={}, days=[])
        for name, svg in g.build_svgs(data, self.config).items():
            ET.fromstring(svg)
        self.assertIn("sin commits recientes", g.build_svgs(data, self.config)["room.svg"])

    def test_shelf_names_the_languages_without_the_ignored_ones(self):
        title = ET.fromstring(self.svgs["room.svg"]).find(SVG + "title").text
        self.assertIn("TypeScript", title)
        self.assertNotIn("HTML", title)

    def test_a_pug_sleeps_in_the_room_with_the_configured_colors(self):
        room = self.svgs["room.svg"]
        self.assertIn("pug durmiendo", ET.fromstring(room).find(SVG + "title").text)
        for part in ("body", "shade", "mask"):
            self.assertIn(f'fill="{self.config["pet"][part]}"', room, part)

    def test_pug_sprite_is_a_rectangle(self):
        self.assertEqual(len({len(row) for row in g.PUG}), 1)

    def test_stats_title_reports_the_figures(self):
        title = ET.fromstring(self.svgs["stats.svg"]).find(SVG + "title").text
        for figure in ("642 contribuciones en 2026", "15 repositorios", "8 lenguajes"):
            self.assertIn(figure, title)

    def test_activity_draws_one_cell_per_day(self):
        root = ET.fromstring(self.svgs["activity.svg"])
        cells = [r for r in root.iter(SVG + "rect") if r.get("class") == "day"]
        self.assertEqual(len(cells), len(load_fixture()["days"]))
        right_edge = max(float(r.get("x")) + float(r.get("width")) for r in cells)
        self.assertLess(right_edge, float(root.get("width")) - 180)

    def test_project_card_shows_title_description_and_tags(self):
        shown = texts(self.svgs["project-kriteria.svg"])
        self.assertIn("Kriteria", shown)
        self.assertIn("Supabase", shown)
        self.assertIn("App de finanzas personales para", shown)

    def test_configured_descriptions_fit_without_being_cut(self):
        for project in self.config["projects"]:
            shown = texts(self.svgs[f"project-{project['slug']}.svg"])
            self.assertFalse(any(t.endswith("…") for t in shown), project["slug"])


class FakeApi:
    """GitHub de mentira: responde lo justo y anota las rutas pedidas."""

    def __init__(self, repos=None, commit_error=None):
        self.paths = []
        self.commit_error = commit_error
        self.repos = repos if repos is not None else [
            self.repo("app"), self.repo("vacio"),
            self.repo("ajeno", fork=True), self.repo("secreto", private=True),
        ]

    @staticmethod
    def repo(name, **extra):
        return {"name": name, "pushed_at": "2026-01-01T00:00:00Z",
                "fork": False, "private": False, **extra}

    def get(self, path):
        self.paths.append(path)
        if path.startswith("/users/"):
            page = int(path.rsplit("page=", 1)[1])
            return self.repos[(page - 1) * 100:page * 100]
        if path.endswith("/languages"):
            return {"Python": 10}
        if "/vacio/" in path:
            raise g.ApiError(409, "Git Repository is empty")
        if self.commit_error:
            raise g.ApiError(self.commit_error, "falló")
        return [{"commit": {"message": "hola", "committer": {"date": "2026-01-01T00:00:00Z"}}}]

    def graphql(self, query, variables):
        day = {"date": "2026-11-30", "contributionCount": 3,
               "contributionLevel": "SECOND_QUARTILE"}
        return {"user": {
            "recent": {"contributionCalendar": {"weeks": [{"contributionDays": [day]}]}},
            "year": {"contributionCalendar": {"totalContributions": 42}},
        }}


class Fetching(unittest.TestCase):
    def test_collects_everything_the_cards_need(self):
        data = g.fetch_data(load_config(), FakeApi(), TODAY)
        self.assertEqual(data["today"], "2026-11-30")
        self.assertEqual(data["repo_count"], 2)
        self.assertEqual(data["year_contributions"], 42)
        self.assertEqual(data["days"], [["2026-11-30", 3, 2]])
        self.assertEqual(data["languages"]["app"], {"Python": 10})
        self.assertEqual(data["commits"], [
            {"repo": "app", "message": "hola", "date": "2026-01-01T00:00:00Z"}])

    def test_private_repos_and_forks_are_never_requested(self):
        api = FakeApi()
        g.fetch_data(load_config(), api, TODAY)
        for path in api.paths:
            self.assertTrue(path.startswith(("/users/salazarxs/repos?", "/repos/salazarxs/")), path)
            self.assertNotIn("secreto", path)
            self.assertNotIn("ajeno", path)

    def test_every_page_of_repositories_is_read(self):
        api = FakeApi(repos=[FakeApi.repo(f"r{i}") for i in range(101)])
        self.assertEqual(g.fetch_data(load_config(), api, TODAY)["repo_count"], 101)

    def test_commits_are_read_from_the_six_most_recent_repos(self):
        api = FakeApi(repos=[FakeApi.repo(f"r{i}") for i in range(9)])
        g.fetch_data(load_config(), api, TODAY)
        self.assertEqual(sum("/commits?" in p for p in api.paths), 6)

    def test_other_api_errors_are_not_swallowed(self):
        with self.assertRaises(g.ApiError):
            g.fetch_data(load_config(), FakeApi(commit_error=500), TODAY)


class CommandLine(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = pathlib.Path(folder.name)
        self.out = self.tmp / "dist"

    def run_main(self, *args, **kwargs):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
            code = g.main(["--out", str(self.out), *args], **kwargs)
        return code, errors.getvalue()

    def test_fixture_run_writes_every_svg(self):
        code, _ = self.run_main("--fixture", str(HERE / "fixtures" / "sample.json"))
        self.assertEqual(code, 0)
        self.assertEqual({p.name for p in self.out.iterdir()},
                         set(g.build_svgs(load_fixture(), load_config())))

    def test_failed_download_writes_nothing(self):
        code, errors = self.run_main(api=FakeApi(commit_error=500))
        self.assertEqual(code, 1)
        self.assertIn("HTTP 500", errors)
        self.assertFalse(self.out.exists())

    def test_missing_token_is_explained(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            code, errors = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("GH_TOKEN", errors)
        self.assertFalse(self.out.exists())

    def test_dump_saves_the_downloaded_data(self):
        dump = self.tmp / "data.json"
        code, _ = self.run_main("--dump", str(dump), api=FakeApi())
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(dump.read_text(encoding="utf-8"))["year_contributions"], 42)


class Readme(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Tras el cambio de versión, el README v2 pasa a llamarse README.md.
        path = ROOT / "README.v2.md"
        cls.text = (path if path.exists() else ROOT / "README.md").read_text(encoding="utf-8")

    def test_readme_links_exactly_the_generated_images(self):
        linked = set(re.findall(r"salazarxs/salazarxs/pixel/([\w.-]+\.svg)", self.text))
        self.assertEqual(linked, set(g.build_svgs(load_fixture(), load_config())))

    def test_every_image_has_alt_text(self):
        images = re.findall(r"<img\b[^>]*>", self.text)
        self.assertTrue(images)
        for image in images:
            self.assertRegex(image, r'alt="[^"]+"')


if __name__ == "__main__":
    unittest.main()
