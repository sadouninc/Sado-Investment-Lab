"""#1685（#1677 S2）: 現行ツリーの内訳 ``repo-tree-breakdown-v1``。一時ディレクトリの小さな git リポジトリ（合成データ）だけを使う。"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts import repo_tree_breakdown as rtb

MIB = 1024 * 1024


def git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        [
            "git",
            "-c", "user.name=test",
            "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false",
            "-c", "init.defaultBranch=main",
            "-C", str(root),
            *args,
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return completed.stdout.decode().strip()


def make_repo(root: Path, files: dict[str, int]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    write_and_commit(root, files)
    return root


def write_and_commit(root: Path, files: dict[str, int]) -> str:
    for rel, size in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "synthetic")
    return git(root, "rev-parse", "HEAD")


BASE_FILES = {
    "README.md": 100,
    "Makefile": 40,  # 拡張子なし
    ".gitignore": 10,  # ドットで始まるだけ → 拡張子なし
    "data/a.json": 1000,
    "data/sub/b.JSON": 500,  # 大文字の拡張子
    "data/c.csv": 300,
    "scripts/run.py": 200,
    "db/x.db": 700,
    "site/index.html": 50,
}


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "repo", BASE_FILES)


def rows(result: dict, section: str, key: str) -> dict:
    return {row[key]: row for row in result[section]}


# --- 合計・ファイル数・ref -----------------------------------------------------------------------


def test_total_file_count_and_ref(repo):
    result = rtb.run(str(repo), "HEAD")
    assert result["schema"] == rtb.OUTPUT_SCHEMA
    assert result["measured_quantity"] == "current_tree_blob_bytes"
    assert "GitHub API の size" in result["measured_note"] and "全履歴" in result["measured_note"]
    assert result["ref"] == git(repo, "rev-parse", "HEAD")
    total = sum(BASE_FILES.values())
    assert result["total"] == {"bytes": total, "kib": round(total / 1024, 1), "mib": 0.0}
    assert result["file_count"] == len(BASE_FILES)
    assert result["submodule_count"] == 0
    assert result["compare"] == {"status": "NOT_PROVIDED"}


def test_root_dir_and_ordering(repo):
    result = rtb.run(str(repo), "HEAD")
    dirs = rows(result, "by_top_dir", "dir")
    assert dirs["(root)"]["bytes"] == 150 and dirs["(root)"]["files"] == 3
    assert dirs["data"]["bytes"] == 1800 and dirs["data"]["files"] == 3
    assert [r["dir"] for r in result["by_top_dir"]] == ["data", "db", "scripts", "(root)", "site"]


def test_extension_none_and_uppercase_normalized(repo):
    exts = rows(rtb.run(str(repo), "HEAD")["by_extension"], "top", "extension")
    assert exts["(none)"]["files"] == 2  # Makefile と .gitignore
    assert exts[".json"]["files"] == 2 and exts[".json"]["bytes"] == 1500  # .JSON をまとめる
    assert ".JSON" not in exts


def test_extension_helper():
    assert rtb.extension("a/b/archive.tar.GZ") == ".gz"
    assert rtb.extension("LICENSE") == "(none)"
    assert rtb.extension("dir.d/.env") == "(none)"
    assert rtb.top_dir("README.md") == "(root)"
    assert rtb.top_dir("data/x/y.json") == "data"


def test_top_n_and_other(repo):
    result = rtb.run(str(repo), "HEAD", top=2)
    ext = result["by_extension"]
    assert [r["extension"] for r in ext["top"]] == [".json", ".db"]
    assert ext["other"]["files"] == len(BASE_FILES) - 3
    assert ext["other"]["bytes"] == sum(BASE_FILES.values()) - 1500 - 700
    assert ext["other"]["extensions"] == 5  # .csv .py .md .html (none)
    assert [f["path"] for f in result["largest_files"]] == ["data/a.json", "db/x.db"]


def test_top_must_be_positive(repo):
    with pytest.raises(rtb.BreakdownError):
        rtb.run(str(repo), "HEAD", top=0)


# --- 50MiB / 100MiB の境界（実ファイルは作らない） --------------------------------------------------


@pytest.mark.parametrize(
    "size, kind",
    [
        (50 * MIB, None),
        (50 * MIB + 1, "WARN_OVER_50MIB"),
        (100 * MIB, "WARN_OVER_50MIB"),
        (100 * MIB + 1, "OVER_100MIB_GIT_LIMIT"),
    ],
)
def test_size_warning_boundaries(size, kind):
    assert rtb.size_warning_kind(size) == kind


def test_size_warnings_in_output_without_real_files():
    entries = [("blob", "big/huge.bin", 100 * MIB + 1), ("blob", "big/mid.bin", 60 * MIB), ("blob", "ok.txt", 10)]
    result = rtb.breakdown(entries, "0" * 40)
    assert [(w["kind"], w["path"]) for w in result["size_warnings"]] == [
        ("OVER_100MIB_GIT_LIMIT", "big/huge.bin"),
        ("WARN_OVER_50MIB", "big/mid.bin"),
    ]
    assert "課金・強制上限の判定ではない" in result["size_warning_thresholds"]["note"]


def test_submodule_is_counted_without_size():
    entries = [("blob", "a.txt", 5), ("commit", "vendor/lib", None)]
    result = rtb.breakdown(entries, "0" * 40)
    assert result["submodule_count"] == 1
    assert result["file_count"] == 1 and result["total"]["bytes"] == 5


# --- generated_like の規則 ------------------------------------------------------------------------


def test_generated_like_rules(repo):
    gen = rtb.run(str(repo), "HEAD")["generated_like"]
    by_rule = {r["rule"]: r for r in gen["by_rule"]}
    assert by_rule["data/**/*.json"]["files"] == 2  # data/a.json と data/sub/b.JSON（拡張子は小文字にそろえる）
    assert by_rule["*.db"]["bytes"] == 700
    assert by_rule["site/**"]["bytes"] == 50
    assert by_rule["*.sqlite"]["files"] == 0
    # data/c.csv・scripts/run.py・README.md は規則に当たらないので生成物と呼ばない
    assert gen["files"] == 4
    assert gen["rules"] == [name for name, _ in rtb.GENERATED_LIKE_RULES]


def test_generated_rule_helper():
    assert rtb.generated_rule("data/x/y.json") == "data/**/*.json"
    assert rtb.generated_rule("other/data/y.json") is None
    assert rtb.generated_rule("data/y.csv") is None
    assert rtb.generated_rule("x/cache.SQLite") == "*.sqlite"
    assert rtb.generated_rule("site-src/index.html") is None


# --- 未 commit ファイル ---------------------------------------------------------------------------


def test_uncommitted_files_are_not_counted(repo):
    (repo / "data" / "a.json").write_bytes(b"y" * 99_999)  # 変更しただけ
    (repo / "untracked.bin").write_bytes(b"z" * 12_345)  # 未追跡
    (repo / "staged.txt").write_bytes(b"s" * 777)
    git(repo, "add", "staged.txt")  # ステージしただけ
    result = rtb.run(str(repo), "HEAD")
    assert result["total"]["bytes"] == sum(BASE_FILES.values())
    paths = {f["path"] for f in rtb.run(str(repo), "HEAD", top=100)["largest_files"]}
    assert "untracked.bin" not in paths and "staged.txt" not in paths


def test_older_ref_is_measured(repo):
    first = git(repo, "rev-parse", "HEAD")
    write_and_commit(repo, {"new/big.bin": 5000})
    assert rtb.run(str(repo), first)["total"]["bytes"] == sum(BASE_FILES.values())
    assert rtb.run(str(repo), "HEAD")["total"]["bytes"] == sum(BASE_FILES.values()) + 5000


# --- --compare -----------------------------------------------------------------------------------


def test_compare_reports_increase_sorted(repo):
    before = rtb.run(str(repo), "HEAD")
    git(repo, "rm", "-q", "site/index.html")
    write_and_commit(repo, {"data/new.json": 4000, "scripts/run.py": 260, "assets/logo.png": 900})
    after = rtb.run(str(repo), "HEAD", previous=json.loads(json.dumps(before)))
    cmp = after["compare"]
    assert cmp["status"] == "USED"
    assert cmp["previous_ref"] == before["ref"] and cmp["same_ref"] is False
    assert cmp["total"]["change"]["bytes"] == 4000 + 60 + 900 - 50
    assert cmp["total"]["files_change"] == 2 - 1
    dirs = [(r["dir"], r["status"], r["change"]["bytes"]) for r in cmp["by_top_dir"]]
    assert dirs[0] == ("data", "OK", 4000)
    assert ("assets", "ADDED", 900) in dirs
    assert ("site", "REMOVED", -50) in dirs
    changes = [r["change"]["bytes"] for r in cmp["by_top_dir"]]
    assert changes == sorted(changes, reverse=True)
    exts = {r["extension"]: r for r in cmp["by_extension"]}
    assert exts[".json"]["change"]["bytes"] == 4000
    assert exts[".png"]["status"] == "ADDED"


def test_compare_does_not_assume_zero_for_hidden_extensions(repo):
    before = rtb.run(str(repo), "HEAD", top=1)  # 上位は .json だけ、残りは「その他」
    write_and_commit(repo, {"db/y.db": 10_000})
    after = rtb.run(str(repo), "HEAD", top=1, previous=before)
    exts = {r["extension"]: r for r in after["compare"]["by_extension"]}
    assert exts[".db"]["status"] == "PREVIOUS_UNKNOWN"
    assert "change" not in exts[".db"]
    assert exts[".json"]["status"] == "CURRENT_UNKNOWN"
    assert "change" not in exts[".json"]


@pytest.mark.parametrize(
    "previous",
    [
        {"schema": "something-else"},
        {"schema": rtb.OUTPUT_SCHEMA},
        {"schema": rtb.OUTPUT_SCHEMA, "total": {"bytes": "1"}, "file_count": 1},
        "not a dict",
    ],
)
def test_broken_previous_is_invalid_but_body_is_output(repo, previous):
    result = rtb.run(str(repo), "HEAD", previous=previous)
    assert result["compare"] == {"status": "INVALID"}
    assert result["total"]["bytes"] == sum(BASE_FILES.values())


# --- CLI ------------------------------------------------------------------------------------------


def test_cli_stdout_output_and_compare(repo, tmp_path, capsys):
    assert rtb.main(["--repo-root", str(repo)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["schema"] == rtb.OUTPUT_SCHEMA

    outdir = tmp_path / "out"
    outdir.mkdir()
    out = outdir / "result.json"
    assert rtb.main(["--repo-root", str(repo), "--output", str(out)]) == 0
    assert capsys.readouterr().out == ""
    assert list(outdir.iterdir()) == [out]

    broken = outdir / "broken.json"
    broken.write_text("{garbage", encoding="utf-8")
    assert rtb.main(["--repo-root", str(repo), "--compare", str(broken)]) == 0
    assert json.loads(capsys.readouterr().out)["compare"] == {"status": "INVALID"}

    assert rtb.main(["--repo-root", str(repo), "--compare", str(out)]) == 0
    cmp = json.loads(capsys.readouterr().out)["compare"]
    assert cmp["status"] == "USED" and cmp["same_ref"] is True
    assert cmp["total"]["change"]["bytes"] == 0


@pytest.mark.parametrize("ref", ["no-such-ref-zz9", "--output=/tmp/x", ""])
def test_missing_ref_exits_2_without_echoing(repo, capsys, ref):
    assert rtb.main(["--repo-root", str(repo), f"--ref={ref}"]) == 2
    err = capsys.readouterr().err
    assert "ERROR" in err
    assert "zz9" not in err and str(repo) not in err


def test_not_a_repository_exits_2_without_path(tmp_path, capsys):
    plain = tmp_path / "secret-dir-qq7"
    plain.mkdir()
    assert rtb.main(["--repo-root", str(plain)]) == 2
    err = capsys.readouterr().err
    assert "ERROR" in err and "qq7" not in err


def test_missing_git_exits_2(repo, capsys, monkeypatch):
    def boom(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(rtb.subprocess, "run", boom)
    assert rtb.main(["--repo-root", str(repo)]) == 2
    assert "ERROR" in capsys.readouterr().err


def test_ls_tree_parsing_ascii_sizes_and_submodule(monkeypatch):
    raw = b"100644 blob aaa      12\ta.txt\x00160000 commit bbb       -\tvendor/lib\x00"
    monkeypatch.setattr(rtb, "_git", lambda *args: raw)
    assert rtb.list_tree(".", "0" * 40) == [("blob", "a.txt", 12), ("commit", "vendor/lib", None)]


@pytest.mark.parametrize("size_text", ["\u00b2".encode(), "\u0663".encode(), b"-", b"x1"])
def test_ls_tree_unreadable_blob_size_fails_closed(monkeypatch, size_text):
    raw = b"100644 blob aaa " + size_text + b"\tsecret-name-zz8.txt\x00"
    monkeypatch.setattr(rtb, "_git", lambda *args: raw)
    with pytest.raises(rtb.BreakdownError) as excinfo:
        rtb.list_tree(".", "0" * 40)
    assert "zz8" not in str(excinfo.value)


def test_module_has_no_network_imports():
    source = open(rtb.__file__, encoding="utf-8").read()
    for name in ("urllib", "requests", "http.client", "socket"):
        assert f"import {name}" not in source
