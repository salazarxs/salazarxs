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
        fixed = {"room.svg", "stats.svg", "activity.svg", "overview.svg",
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

    def test_project_card_tags_fit_inside_the_card(self):
        for project in self.config["projects"]:
            svg = self.svgs[f"project-{project['slug']}.svg"]
            tags = re.findall(r'<rect x="(\d+)" y="108" width="(\d+)"', svg)
            self.assertEqual(len(tags), len(project["tags"]), project["slug"])
            self.assertLessEqual(max(int(x) + int(w) for x, w in tags), 430, project["slug"])

    def test_project_card_shows_title_description_and_tags(self):
        shown = texts(self.svgs["project-kriteria.svg"])
        self.assertIn("Kriteria", shown)
        self.assertIn("Supabase", shown)
        self.assertIn("App de finanzas personales para", shown)

    def test_configured_descriptions_fit_without_being_cut(self):
        for project in self.config["projects"]:
            shown = texts(self.svgs[f"project-{project['slug']}.svg"])
            self.assertFalse(any(t.endswith("…") for t in shown), project["slug"])


def bars(svg):
    return [r for r in ET.fromstring(svg).iter(SVG + "rect") if r.get("class") == "bar"]


class Overview(unittest.TestCase):
    NOTHING = {"private": 0, "commits": 0, "pull_requests": 0, "issues": 0, "reviews": 0,
               "repos": []}

    def draw(self, **changes):
        return g.overview_svg({**self.NOTHING, **changes})

    def assert_inside_the_card(self, svg):
        root = ET.fromstring(svg)
        for r in root.iter(SVG + "rect"):
            self.assertLessEqual(float(r.get("x")) + float(r.get("width")), float(root.get("width")))
            self.assertLessEqual(float(r.get("y")) + float(r.get("height")),
                                 float(root.get("height")))

    def test_rows_with_zero_are_hidden(self):
        two = self.draw(private=20, commits=10)
        self.assertEqual([r.get("width") for r in bars(two)], ["512", "256"])

    def test_card_grows_with_the_number_of_rows(self):
        height = lambda svg: int(ET.fromstring(svg).get("height"))
        self.assertGreater(height(self.draw(private=1, commits=1, issues=1)),
                           height(self.draw(private=1)))

    def test_a_tiny_value_still_has_a_visible_bar(self):
        tiny = self.draw(private=100_000, commits=1)
        self.assertEqual(bars(tiny)[1].get("width"), "4")

    def test_every_row_and_the_repo_line_stay_inside_the_card(self):
        full = self.draw(private=999_999, commits=999_999, pull_requests=999_999,
                         issues=999_999, reviews=999_999, repos=["a"])
        self.assertEqual(len(bars(full)), 5)
        self.assert_inside_the_card(full)
        number_left = 880 - 24 - g.pixel_width("999.999", 3)
        for bar in bars(full):
            self.assertLess(float(bar.get("x")) + float(bar.get("width")), number_left)

    def test_public_repos_are_listed(self):
        self.assertEqual(texts(self.draw(commits=2, repos=["uno", "org/dos"])), ["uno, org/dos"])

    def test_without_public_repos_there_is_no_repo_line(self):
        self.assertEqual(texts(self.draw(private=5)), [])

    def test_a_long_repo_list_is_summarised(self):
        repos = [f"repositorio-numero-{i}" for i in range(30)]
        line = texts(self.draw(commits=30, repos=repos))[0]
        shown = line.split(" y ")[0].split(", ")
        self.assertEqual(shown, repos[:len(shown)])
        self.assertTrue(line.endswith(f" y {30 - len(shown)} más"), line)
        self.assertLessEqual(len(line), 88)

    def test_a_single_endless_name_is_cut(self):
        line = texts(self.draw(commits=2, repos=["x" * 200, "otro"]))[0]
        self.assertTrue(line.endswith("… y 1 más"), line)
        self.assertLessEqual(len(line), 88)

    def test_a_year_without_contributions_says_so(self):
        empty = self.draw()
        self.assertEqual(texts(empty), ["(sin aportes en el último año)"])
        self.assertEqual(bars(empty), [])
        self.assert_inside_the_card(empty)

    def test_title_reports_every_figure_and_repo(self):
        repos = [f"repositorio-numero-{i}" for i in range(30)]
        title = ET.fromstring(self.draw(private=1291, commits=1, repos=repos)).find(SVG + "title").text
        for part in ("1.291 aportes privados", "1 commit público", "0 pull requests públicos",
                     "0 issues públicos", "0 revisiones públicas", "repositorio-numero-29"):
            self.assertIn(part, title)

    def test_hostile_repo_names_are_escaped(self):
        name = '<b>&"</svg>'
        self.assertEqual(texts(self.draw(commits=1, repos=[name])), [name])


def entry(name, count, owner="salazarxs", private=False):
    """Aportes a un repo, con la forma que devuelve la API."""
    return {"repository": {"name": name, "isPrivate": private, "owner": {"login": owner}},
            "contributions": {"totalCount": count}}


def collection(restricted=0, commits=(), pull_requests=(), issues=(), reviews=()):
    """Un contributionsCollection cuyos totales cuadran con sus repos."""
    answer = {"restrictedContributionsCount": restricted}
    for kind, entries in (("Commit", commits), ("PullRequest", pull_requests),
                          ("Issue", issues), ("PullRequestReview", reviews)):
        answer[f"total{kind}Contributions"] = sum(
            e["contributions"]["totalCount"] for e in entries)
        answer[f"{kind[0].lower()}{kind[1:]}ContributionsByRepository"] = list(entries)
    return answer


class PublicRepos(unittest.TestCase):
    def names(self, **kinds):
        return g.public_repos(collection(**kinds), "salazarxs", ["salazarxs"])

    def test_ranked_by_contributions_added_across_every_kind(self):
        self.assertEqual(self.names(
            commits=[entry("a", 3), entry("b", 2)], pull_requests=[entry("b", 1)],
            issues=[entry("b", 1)], reviews=[entry("c", 1)]), ["b", "a", "c"])

    def test_ties_are_ordered_by_name(self):
        self.assertEqual(self.names(commits=[entry("z", 1), entry("a", 1)]), ["a", "z"])

    def test_private_repos_are_never_named(self):
        self.assertEqual(self.names(
            commits=[entry("secreto", 9, private=True)],
            reviews=[entry("cliente", 9, owner="empresa", private=True)]), [])

    def test_excluded_names_only_apply_to_own_repos(self):
        self.assertEqual(self.names(
            commits=[entry("salazarxs", 2), entry("salazarxs", 1, owner="otro")]),
            ["otro/salazarxs"])

    def test_foreign_repos_are_shown_with_their_owner(self):
        self.assertEqual(self.names(pull_requests=[entry("lib", 1, owner="org")]), ["org/lib"])


class ContributionBreakdown(unittest.TestCase):
    def test_private_contributions_visible_to_the_token_count_as_private(self):
        # Con un PAT, la API detalla aportes privados dentro de los totales por tipo.
        found = g.contribution_breakdown(collection(
            restricted=10,
            commits=[entry("a", 3), entry("secreto", 4, private=True)],
            reviews=[entry("secreto", 2, private=True)]), "salazarxs", [])
        self.assertEqual(found, {"private": 16, "commits": 3, "pull_requests": 0,
                                 "issues": 0, "reviews": 0, "repos": ["a"]})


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
        recent = collection(
            restricted=100,
            commits=[entry("app", 5), entry("salazarxs", 2),
                     entry("cliente-privado", 4, owner="empresa-privada", private=True)],
            pull_requests=[entry("libreria", 1, owner="otra-org")],
            issues=[entry("app", 1)],
        )
        recent["contributionCalendar"] = {"weeks": [{"contributionDays": [day]}]}
        return {"user": {
            "recent": recent,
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

    def test_breakdown_covers_every_kind_of_contribution(self):
        data = g.fetch_data(load_config(), FakeApi(), TODAY)
        self.assertEqual(data["breakdown"], {
            "private": 104, "commits": 7, "pull_requests": 1, "issues": 1, "reviews": 0,
            "repos": ["app", "otra-org/libreria"]})

    def test_private_names_reach_neither_the_data_nor_the_card(self):
        data = g.fetch_data(load_config(), FakeApi(), TODAY)
        saved = json.dumps(data)
        card = g.build_svgs(data, load_config())["overview.svg"]
        for name in ("cliente-privado", "empresa-privada"):
            self.assertNotIn(name, saved)
            self.assertNotIn(name, card)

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
