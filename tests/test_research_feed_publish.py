"""#1816（#1647 研究速報フィード S3）: 研究速報の本番公開（取得・許可リスト・起動条件・ナビ）。

担当: 🪐ソラ（SORA_SCHEDULED）

入力は合成のコメントだけ（実コメント・ネットワークは使わない）。取得は ``fetcher`` を差し替える。
"""
from __future__ import annotations

import importlib.util
import json
import re
import tempfile
import unittest
import urllib.error
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yaml

from scripts import research_feed_collect as rfc
from scripts import research_feed_fetch as fetch

ROOT = Path(__file__).resolve().parents[1]
PUBLISH = ROOT / ".github" / "workflows" / "publish-site.yml"
ALLOW = ROOT / "data" / "config" / "research-feed-allow.json"
NAV = ROOT / ".github" / "pages" / "navigation-v1.json"
NOW = datetime.fromisoformat("2026-12-27T16:00:00+09:00")
REPO = "sadouninc/Sado-Investment-Lab"
TARGET_IF = ("github.event.issue.number == 1815 && contains(github.event.comment.body, 'research-feed-v1') && "
             "contains(fromJSON('[\"OWNER\",\"MEMBER\",\"COLLABORATOR\"]'), github.event.comment.author_association)")


def record(**over):
    base = {
        "research_id": "R-PUB-1",
        "revision": 1,
        "tickers": ["7011"],
        "theme": "合成テーマ",
        "author": "❤️レイ（合成）",
        "event_as_of": "2026-12-26T09:00:00+09:00",
        "recorded_at": "2026-12-27T09:00:00+09:00",
        "status": "flash",
        "importance": "normal",
        "summary": "二次（合成）。合成の要約",
        "hypothesis_impact": None,
        "open_questions": [],
        "formal_links": [],
    }
    base.update(over)
    return base


def comment(cid: int, body: str, issue: int = 1815, created: str = "2026-12-27T07:00:00Z") -> dict:
    return {
        "id": cid,
        "html_url": f"https://github.com/{REPO}/issues/{issue}#issuecomment-{cid}",
        "issue_url": f"https://api.github.com/repos/{REPO}/issues/{issue}",
        "created_at": created,
        "updated_at": created,
        "body": body,
        "author_association": "OWNER",
    }


def feed_comment(cid: int, marker: str = "[REI_CLAUDE_SCHEDULED]", **over) -> dict:
    body = (f"From: ❤️レイ {marker}\n種別: 研究速報\n\n```research-feed-v1\n"
            f"{json.dumps(record(**over), ensure_ascii=False)}\n```\n")
    return comment(cid, body)


class FakeFetcher:
    """ページ番号ごとの応答を返す。呼ばれた URL とヘッダーを記録する。"""

    def __init__(self, pages: dict[int, object], status: int = 200, raise_exc: Exception | None = None):
        self.pages = pages
        self.status = status
        self.raise_exc = raise_exc
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, headers: dict[str, str]) -> tuple[int, bytes]:
        self.calls.append((url, headers))
        if self.raise_exc is not None:
            raise self.raise_exc
        page = int(parse_qs(urlparse(url).query)["page"][0])
        data = self.pages.get(page, [])
        return self.status, (data if isinstance(data, bytes) else json.dumps(data).encode("utf-8"))


def run_with(fetcher, allow: object | None = None, token: str | None = "t0ken"):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        allow_file = base / "allow.json"
        allow_file.write_text(json.dumps(json.load(ALLOW.open(encoding="utf-8")) if allow is None else allow),
                              encoding="utf-8")
        output = base / "tmp" / "read-model.json"
        site = base / "site" / "research-feed"
        result = fetch.run(allow_file=allow_file, output=output, site_dir=site, now=NOW,
                           repo=REPO, token=token, fetcher=fetcher)
        page = (site / "index.md").read_text(encoding="utf-8")
        model = json.loads(output.read_text(encoding="utf-8")) if output.exists() else None
        return result, page, model


class AllowListTest(unittest.TestCase):
    def test_allow_list_is_exactly_the_contract(self) -> None:
        allow = json.loads(ALLOW.read_text(encoding="utf-8"))
        self.assertEqual({"issues": [1815],
                          "from_markers": ["[REI_CLAUDE_SCHEDULED]", "[ASAHI_SCHEDULED]", "[KAEDE_SCHEDULED]"]},
                         allow)
        issues, markers = rfc.parse_allow(allow)
        self.assertEqual(frozenset({1815}), issues)
        self.assertEqual(3, len(markers))

    def test_only_allowed_markers_reach_the_page(self) -> None:
        pages = {1: [feed_comment(11, research_id="R-OK"),
                     feed_comment(12, marker="[SOMEONE_ELSE]", research_id="R-NG")]}
        result, page, model = run_with(FakeFetcher(pages))
        self.assertEqual("published", result["state"])
        self.assertEqual(["R-OK"], [item["research_id"] for item in model["items"]])
        self.assertIn("R-OK", page)
        self.assertNotIn("R-NG", page)

    def test_only_allow_listed_issues_are_requested(self) -> None:
        fetcher = FakeFetcher({1: []})
        run_with(fetcher)
        self.assertTrue(fetcher.calls)
        for url, headers in fetcher.calls:
            self.assertTrue(url.startswith(f"https://api.github.com/repos/{REPO}/issues/1815/comments?"), url)
            self.assertEqual("Bearer t0ken", headers["Authorization"])

    def test_broken_allow_list_is_unavailable_not_empty(self) -> None:
        result, page, model = run_with(FakeFetcher({1: []}), allow={"issues": [1815], "extra": 1})
        self.assertEqual("unavailable", result["state"])
        self.assertIsNone(model)
        self.assertIn("速報を読み込めませんでした", page)


class TrustedAuthorTest(unittest.TestCase):
    """❤️レイ P1-1: 名乗り（From:）は認証ではない。外部の書き手のコメントは名乗りが一致しても載せない。"""

    def test_untrusted_author_is_not_published_even_with_matching_marker(self) -> None:
        trusted = feed_comment(21, research_id="R-MEMBER")
        outsiders = []
        for i, association in enumerate(["NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", None]):
            c = feed_comment(30 + i, research_id=f"R-OUT-{i}")
            if association is None:
                c.pop("author_association")
            else:
                c["author_association"] = association
            outsiders.append(c)
        result, page, model = run_with(FakeFetcher({1: [trusted, *outsiders]}))
        self.assertEqual("published", result["state"])
        self.assertEqual(5, result["untrusted_skipped"])
        self.assertEqual(["R-MEMBER"], [item["research_id"] for item in model["items"]])
        self.assertNotIn("R-OUT-", page)

    def test_member_and_collaborator_are_trusted(self) -> None:
        rows = []
        for i, association in enumerate(fetch.TRUSTED_ASSOCIATIONS):
            c = feed_comment(40 + i, research_id=f"R-T-{association}")
            c["author_association"] = association
            rows.append(c)
        _, _, model = run_with(FakeFetcher({1: rows}))
        self.assertEqual(len(fetch.TRUSTED_ASSOCIATIONS), len(model["items"]))

    def test_workflow_uses_the_same_trusted_set(self) -> None:
        self.assertEqual(("OWNER", "MEMBER", "COLLABORATOR"), fetch.TRUSTED_ASSOCIATIONS)
        text = PUBLISH.read_text(encoding="utf-8")
        expected = "contains(fromJSON('" + json.dumps(list(fetch.TRUSTED_ASSOCIATIONS), separators=(",", ":")) + \
            "'), github.event.comment.author_association)"
        self.assertEqual(2, text.count(expected), "build if: と concurrency の両方に同じ条件")


class FetchTest(unittest.TestCase):
    def test_reads_every_page(self) -> None:
        first = [comment(i, "雑談") for i in range(1, 101)]
        second = [feed_comment(500, research_id="R-PAGE2")]
        fetcher = FakeFetcher({1: first, 2: second})
        result, page, model = run_with(fetcher)
        self.assertEqual(2, len(fetcher.calls))
        self.assertEqual(101, result["comments"])
        self.assertEqual(["R-PAGE2"], [item["research_id"] for item in model["items"]])
        self.assertIn("生成: 2026-12-27 16:00 JST", page)

    def test_empty_issue_is_zero_items_not_missing(self) -> None:
        result, page, model = run_with(FakeFetcher({1: []}))
        self.assertEqual("published", result["state"])
        self.assertEqual([], model["items"])
        self.assertIn("表示できる速報はありません", page)
        self.assertNotIn("掲載元がまだ決まっていない", page)

    def test_too_many_pages_is_failure_not_truncated(self) -> None:
        full = [comment(i, "雑談") for i in range(1, 101)]
        pages = {n: [dict(c, id=c["id"] + n * 1000) for c in full] for n in range(1, fetch.MAX_PAGES + 2)}
        result, page, _ = run_with(FakeFetcher(pages))
        self.assertEqual("unavailable", result["state"])
        self.assertIn("ページを超えた", page)


class BuilderLoadTest(unittest.TestCase):
    def test_missing_builder_is_a_code_error_not_a_silent_page(self) -> None:
        original = fetch.BUILDER
        fetch.BUILDER = Path("/nonexistent/build_research_feed.py")
        try:
            with self.assertRaises((RuntimeError, OSError)):
                fetch._load_builder()
        finally:
            fetch.BUILDER = original


class UnavailableTest(unittest.TestCase):
    """取得の失敗は build を落とさず、S2 の「読み込めません」（理由つき）にする。中身は出さない。"""

    def assert_unavailable(self, fetcher, reason: str, token: str | None = "t0ken") -> None:
        result, page, model = run_with(fetcher, token=token)
        self.assertEqual("unavailable", result["state"])
        self.assertIsNone(model, "失敗のときは read model を作らない")
        self.assertIn("速報を読み込めませんでした", page)
        self.assertIn("速報が無いという意味ではありません", page)
        self.assertIn(reason, page)
        self.assertIn("permalink: /research-feed/", page)
        self.assertIn("生成: 2026-12-27 16:00 JST", page)
        self.assertNotIn("R-PUB-1", page)

    def test_http_error(self) -> None:
        self.assert_unavailable(FakeFetcher({1: [feed_comment(1)]}, status=403), "HTTP 403")

    def test_network_error(self) -> None:
        self.assert_unavailable(FakeFetcher({}, raise_exc=urllib.error.URLError("down")), "URLError")

    def test_not_json(self) -> None:
        self.assert_unavailable(FakeFetcher({1: b"<html>"}), "JSON ではない")

    def test_not_list(self) -> None:
        self.assert_unavailable(FakeFetcher({1: {"message": "x"}}), "配列ではない")

    def test_second_page_failure_does_not_publish_first_page(self) -> None:
        class Partial(FakeFetcher):
            def __call__(self, url, headers):
                status, body = super().__call__(url, headers)
                return (500, b"") if "page=2" in url else (status, body)

        first = [feed_comment(i, research_id=f"R-{i}") for i in range(1, 101)]
        self.assert_unavailable(Partial({1: first}), "HTTP 500")

    def test_missing_token(self) -> None:
        self.assert_unavailable(FakeFetcher({1: []}), "トークンがない", token=None)

    def test_previous_read_model_is_not_reused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            output = base / "read-model.json"
            output.write_text('{"stale": true}', encoding="utf-8")
            result = fetch.run(allow_file=ALLOW, output=output, site_dir=base / "site", now=NOW,
                               repo=REPO, token="t", fetcher=FakeFetcher({}, status=502))
            self.assertEqual("unavailable", result["state"])
            self.assertFalse(output.exists())

    def test_main_exits_zero_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            env_backup = {k: fetch.os.environ.pop(k, None) for k in ("GH_TOKEN", "GITHUB_TOKEN")}
            try:
                code = fetch.main(["--output", str(base / "m.json"), "--site-dir", str(base / "site"),
                                   "--now", "2026-12-27T16:00:00+09:00"])
            finally:
                for k, v in env_backup.items():
                    if v is not None:
                        fetch.os.environ[k] = v
            self.assertEqual(0, code)
            self.assertIn("読み込めません", (base / "site" / "index.md").read_text(encoding="utf-8"))


def _workflow() -> dict:
    return yaml.safe_load(PUBLISH.read_text(encoding="utf-8"))


def _triggers(workflow: dict) -> dict:
    return workflow.get("on", workflow.get(True))


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


class WorkflowTest(unittest.TestCase):
    def test_issue_comment_created_trigger(self) -> None:
        triggers = _triggers(_workflow())
        self.assertEqual({"types": ["created"]}, triggers["issue_comment"])
        # 既存の起動は残る
        for key in ("push", "pull_request", "workflow_run", "schedule", "workflow_dispatch"):
            self.assertIn(key, triggers)

    def test_build_if_limits_issue_comment_to_1815_feed(self) -> None:
        condition = _squash(_workflow()["jobs"]["build"]["if"])
        self.assertIn(f"(github.event_name != 'issue_comment' || ({TARGET_IF}))", condition)
        # 既存の workflow_run の条件は残る
        self.assertIn("github.event.workflow_run.conclusion == 'success'", condition)
        self.assertIn("github.event.workflow_run.name == 'AI Morning Analyst'", condition)

    def test_ignored_comments_do_not_share_the_production_concurrency_group(self) -> None:
        group = _squash(_workflow()["concurrency"]["group"])
        self.assertIn(f"(github.event_name == 'issue_comment' && !({TARGET_IF}) && "
                      "format('ignored-comment-{0}', github.run_id))", group)
        self.assertTrue(group.startswith("pages-${{ github.event.pull_request.number ||"))
        self.assertTrue(group.endswith("|| github.ref }}"))

    def test_permissions_add_only_issues_read_to_build(self) -> None:
        workflow = _workflow()
        top = {"contents": "read", "pages": "write", "id-token": "write"}
        self.assertEqual(top, workflow["permissions"])
        self.assertEqual(dict(top, issues="read"), workflow["jobs"]["build"]["permissions"])
        for name, job in workflow["jobs"].items():
            if name != "build":
                self.assertNotIn("issues", job.get("permissions") or {}, name)

    def test_comment_body_is_never_expanded_in_run(self) -> None:
        workflow = _workflow()
        for job in workflow["jobs"].values():
            for step in job.get("steps", []):
                for key in ("run", "script"):
                    text = step.get(key) or step.get("with", {}).get(key) or ""
                    self.assertNotIn("github.event.comment", text)
                    self.assertNotIn("github.event.issue.title", text)
                    self.assertNotIn("github.event.issue.body", text)
                for value in (step.get("env") or {}).values():
                    self.assertNotIn("github.event.comment", str(value))

    def test_publish_step_uses_fetch_script_with_read_only_token(self) -> None:
        steps = _workflow()["jobs"]["build"]["steps"]
        names = [s.get("name") for s in steps]
        step = steps[names.index("Publish research feed")]
        self.assertEqual({"GH_TOKEN": "${{ github.token }}"}, step["env"])
        run = _squash(step["run"])
        self.assertIn("python3 scripts/research_feed_fetch.py", run)
        self.assertIn("--allow data/config/research-feed-allow.json", run)
        self.assertIn('--output "${RUNNER_TEMP}/research-feed/read-model.json"', run)
        self.assertIn("--site-dir site-src/research-feed", run)
        # site-src を作り直す Prepare site の後、Jekyll の前
        self.assertLess(names.index("Prepare site"), names.index("Publish research feed"))
        self.assertLess(names.index("Publish research feed"), names.index("Build with Jekyll"))
        self.assertIn("site-src/research-feed/index.md", steps[names.index("Verify generated routes")]["run"])
        self.assertIn("_site/research-feed/index.html", steps[names.index("Verify published routes")]["run"])


class NavigationTest(unittest.TestCase):
    def test_research_feed_route(self) -> None:
        nav = json.loads(NAV.read_text(encoding="utf-8"))
        rows = [row for row in nav["routes"] if row.get("route") == "/research-feed/"]
        self.assertEqual(1, len(rows))
        row = rows[0]
        self.assertEqual("研究速報", row["user_facing_label_ja"])
        self.assertEqual("/research-feed/", row["canonical_destination"])
        self.assertEqual("home", row["primary_journey_stage"])
        self.assertEqual(["discover"], row["secondary_journey_stages"])
        self.assertEqual("/", row["parent_route"])
        self.assertEqual("AVAILABLE", row["availability"])
        spec = importlib.util.spec_from_file_location("navigation_for_feed", ROOT / ".github" / "pages" / "navigation.py")
        navigation = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(navigation)
        navigation.validate_navigation(nav)
        self.assertEqual("home", navigation.resolve_route(nav, "/research-feed/")["primary_journey_stage"])


class HomeEntryTest(unittest.TestCase):
    """#1816 仕様 5（⭐️ミナ D2）: ホームの最初の画面（今日見る）に /research-feed/ への導線が1つある。"""

    LINK = "href=\"{{ '/research-feed/' | relative_url }}\""

    def _today_section(self, path: Path) -> str:
        text = path.read_text(encoding="utf-8")
        start = text.index('aria-labelledby="today-title"')
        end = text.index("</section>", start)
        return text[start:end]

    def test_template_and_generated_home_link_once_in_today(self) -> None:
        for name in ("home-os-map-template.md", "home.md"):
            with self.subTest(file=name):
                path = ROOT / ".github" / "pages" / name
                self.assertEqual(1, path.read_text(encoding="utf-8").count(self.LINK))
                today = self._today_section(path)
                self.assertIn(self.LINK, today)
                self.assertIn("研究速報を開く", today)
                self.assertIn("レビュー前の内容を含みます", today)

    def test_home_is_the_render_of_the_template(self) -> None:
        spec = importlib.util.spec_from_file_location("home_os_map_for_feed", ROOT / ".github" / "pages" / "home_os_map.py")
        home_os_map = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(home_os_map)
        template = (ROOT / ".github" / "pages" / "home-os-map-template.md").read_text(encoding="utf-8")
        payload = json.loads((ROOT / ".github" / "pages" / "os-map-v1.json").read_text(encoding="utf-8"))
        home = (ROOT / ".github" / "pages" / "home.md").read_text(encoding="utf-8")
        self.assertEqual(home_os_map.render_home(template, payload), home)


if __name__ == "__main__":
    unittest.main()
