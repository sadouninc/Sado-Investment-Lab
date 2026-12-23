"""#1709（#1677 S6）: 保存済み応答 → 観測1件 → 履歴への追記。合成データのみ。ネットワークに出ない。"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts import repo_size_budget as rsb
from scripts import repo_size_observe as rso

ROOT = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
LAB = "sadouninc/Sado-Investment-Lab"
OTHER_REPO = "sadouninc/Hidden-Data-Zz9"
OBSERVED_AT = "2026-12-24T09:00:00+09:00"
FIVE_KEYS = {"repo", "observed_at", "size_kb", "status", "source"}


def response(size=123_456, full_name=LAB) -> dict:
    """GET /repos/{owner}/{repo} の応答の形（合成）。容量以外の値も入れて、出力に漏れないことを確かめる。"""
    return {
        "id": 987654321,
        "full_name": full_name,
        "private": True,
        "owner": {"login": "secret-owner-login-q7"},
        "html_url": "https://example.invalid/secret-url-q7",
        "default_branch": "main",
        "size": size,
    }


def write_json(path: Path, value) -> Path:
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def history_doc(*observations, **extra) -> dict:
    return {"schema": rsb.INPUT_SCHEMA, "observations": list(observations), **extra}


def old_obs(observed_at="2026-12-23T09:00:00+09:00", size_kb=100_000, status="OK", repo=LAB) -> dict:
    return {"repo": repo, "observed_at": observed_at, "size_kb": size_kb, "status": status, "source": rso.SOURCE}


def run_cli(tmp_path: Path, *args: str, capsys) -> tuple[int, str, str]:
    code = rso.main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


# --- 3. 応答 OK ------------------------------------------------------------------------------------


def test_ok_response_builds_exactly_five_fields(tmp_path, capsys):
    resp = write_json(tmp_path / "resp.json", response())
    code, out, err = run_cli(tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp), capsys=capsys)
    assert code == 0
    assert err == ""
    document = json.loads(out)
    assert document == {
        "schema": rsb.INPUT_SCHEMA,
        "observations": [
            {"repo": LAB, "observed_at": OBSERVED_AT, "size_kb": 123_456, "status": "OK", "source": "github_api_repos_size"}
        ],
    }
    assert set(document["observations"][0]) == FIVE_KEYS
    for leaked in ("secret-owner-login-q7", "secret-url-q7", "987654321", "private", "default_branch"):
        assert leaked not in out


def test_ok_size_zero_is_kept_as_zero(tmp_path, capsys):
    resp = write_json(tmp_path / "resp.json", response(size=0))
    code, out, _ = run_cli(tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp), capsys=capsys)
    assert code == 0
    assert json.loads(out)["observations"][0]["size_kb"] == 0


def test_size_is_not_converted(tmp_path, capsys):
    """単位は KB（= KiB）のまま。MiB や バイトに変換しない。"""
    resp = write_json(tmp_path / "resp.json", response(size=1_048_576))
    _, out, _ = run_cli(tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp), capsys=capsys)
    assert json.loads(out)["observations"][0]["size_kb"] == 1_048_576


def test_repo_is_written_in_allowlist_spelling(tmp_path, capsys):
    resp = write_json(tmp_path / "resp.json", response(full_name=LAB.upper()))
    code, out, _ = run_cli(tmp_path, "--repo", LAB.lower(), "--observed-at", OBSERVED_AT, "--response", str(resp), capsys=capsys)
    assert code == 0
    assert json.loads(out)["observations"][0]["repo"] == LAB


def test_full_name_mismatch_exits_2_and_writes_nothing(tmp_path, capsys):
    resp = write_json(tmp_path / "resp.json", response(full_name=OTHER_REPO))
    out_path = tmp_path / "out.json"
    code, out, err = run_cli(
        tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp), "--output", str(out_path), capsys=capsys
    )
    assert code == 2
    assert out == ""
    assert not out_path.exists()
    assert "full_name_mismatch" in err
    assert OTHER_REPO not in err and LAB not in err


def test_full_name_mismatch_wins_even_when_size_is_broken(tmp_path, capsys):
    """別の repo の応答を、この repo の取得失敗として残さない。"""
    resp = write_json(tmp_path / "resp.json", response(size="big", full_name=OTHER_REPO))
    code, out, err = run_cli(tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp), capsys=capsys)
    assert code == 2 and out == ""
    assert "full_name_mismatch" in err


def test_missing_full_name_with_size_exits_2(tmp_path, capsys):
    """容量はあるが repo を照合できない応答は OK として記録しない（fail-closed）。"""
    body = response()
    del body["full_name"]
    resp = write_json(tmp_path / "resp.json", body)
    code, out, err = run_cli(tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp), capsys=capsys)
    assert code == 2 and out == ""
    assert "missing_full_name" in err


# --- 4. 取得失敗 -----------------------------------------------------------------------------------


def _failed_case(tmp_path, content: str | None, capsys):
    resp = tmp_path / "resp.json"
    if content is not None:
        resp.write_text(content, encoding="utf-8")
    code, out, err = run_cli(tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp), capsys=capsys)
    assert code == 0
    observations = json.loads(out)["observations"]
    assert observations == [
        {"repo": LAB, "observed_at": OBSERVED_AT, "size_kb": None, "status": "FETCH_FAILED", "source": rso.SOURCE}
    ]
    return err


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (None, "unreadable"),
        ("{not json", "invalid_json"),
        ("[1, 2, 3]", "not_an_object"),
        (json.dumps({"full_name": LAB, "message": "Not Found"}), "missing_size"),
        (json.dumps({"message": "Not Found"}), "missing_size"),
        (json.dumps({"full_name": LAB, "size": "123"}), "invalid_size"),
        (json.dumps({"full_name": LAB, "size": 12.5}), "invalid_size"),
        (json.dumps({"full_name": LAB, "size": -1}), "invalid_size"),
        (json.dumps({"full_name": LAB, "size": True}), "invalid_size"),
        (json.dumps({"full_name": LAB, "size": None}), "invalid_size"),
    ],
)
def test_broken_response_is_recorded_as_fetch_failed(tmp_path, capsys, content, reason):
    err = _failed_case(tmp_path, content, capsys)
    assert err.strip() == f"FETCH_FAILED: {reason}"


def test_broken_response_does_not_echo_values(tmp_path, capsys):
    err = _failed_case(tmp_path, json.dumps({"full_name": LAB, "size": "secret-size-q7"}), capsys)
    assert "secret-size-q7" not in err and LAB not in err


@pytest.mark.parametrize("status", ["FETCH_FAILED", "FORBIDDEN"])
def test_fetch_status_records_null_size(tmp_path, capsys, status):
    code, out, err = run_cli(tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--fetch-status", status, capsys=capsys)
    assert code == 0 and err == ""
    assert json.loads(out)["observations"] == [
        {"repo": LAB, "observed_at": OBSERVED_AT, "size_kb": None, "status": status, "source": rso.SOURCE}
    ]


def test_build_observation_rejects_unknown_fetch_status():
    with pytest.raises(rso.ObserveError) as info:
        rso.build_observation(LAB, OBSERVED_AT, fetch_status="OK")
    assert info.value.code == "invalid_fetch_status"


# --- 1. 引数 --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ["--repo", LAB, "--fetch-status", "FORBIDDEN"],  # --observed-at なし
        ["--observed-at", OBSERVED_AT, "--fetch-status", "FORBIDDEN"],  # --repo なし
        ["--repo", LAB, "--observed-at", OBSERVED_AT],  # 応答も失敗もなし
        ["--repo", LAB, "--observed-at", OBSERVED_AT, "--response", "x.json", "--fetch-status", "FORBIDDEN"],  # 両方
        ["--repo", LAB, "--observed-at", OBSERVED_AT, "--fetch-status", "OK"],  # 許可されていない状態
    ],
)
def test_argument_errors_exit_2(tmp_path, capsys, args):
    with pytest.raises(SystemExit) as info:
        rso.main(args)
    assert info.value.code == 2
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("value", ["2026-12-24T09:00:00", "2026-12-24", "yesterday", "", "  "])
def test_observed_at_without_timezone_exits_2(tmp_path, capsys, value):
    out_path = tmp_path / "out.json"
    code, out, err = run_cli(
        tmp_path, "--repo", LAB, "--observed-at", value, "--fetch-status", "FORBIDDEN", "--output", str(out_path), capsys=capsys
    )
    assert code == 2 and out == "" and not out_path.exists()
    assert "invalid_observed_at" in err


def test_observed_at_with_z_is_accepted(tmp_path, capsys):
    code, out, _ = run_cli(tmp_path, "--repo", LAB, "--observed-at", "2026-12-24T00:00:00Z", "--fetch-status", "FORBIDDEN", capsys=capsys)
    assert code == 0
    assert json.loads(out)["observations"][0]["observed_at"] == "2026-12-24T00:00:00Z"


# --- 2. 許可リスト ----------------------------------------------------------------------------------


def test_allowlist_reuses_budget_constant():
    """許可リストの定数を複製しない（repo_size_budget の既定を使う）。"""
    assert not hasattr(rso, "DEFAULT_ALLOWED_REPOS")
    source = (ROOT / "scripts" / "repo_size_observe.py").read_text(encoding="utf-8")
    assert LAB not in source
    assert "rsb.DEFAULT_ALLOWED_REPOS" in source


@pytest.mark.parametrize("repo", [OTHER_REPO, "not-a-repo", "a/b/c", "../etc/passwd"])
def test_repo_outside_allowlist_exits_2_without_naming_it(tmp_path, capsys, repo):
    resp = write_json(tmp_path / "resp.json", response(full_name=repo))
    out_path = tmp_path / "out.json"
    code, out, err = run_cli(
        tmp_path, "--repo", repo, "--observed-at", OBSERVED_AT, "--response", str(resp), "--output", str(out_path), capsys=capsys
    )
    assert code == 2 and out == "" and not out_path.exists()
    assert err.strip() == "ERROR: repo_not_allowed"
    assert repo not in err


def test_allow_repo_option_allows_listed_repo(tmp_path, capsys):
    code, out, _ = run_cli(
        tmp_path, "--repo", OTHER_REPO, "--allow-repo", OTHER_REPO, "--observed-at", OBSERVED_AT, "--fetch-status", "FORBIDDEN", capsys=capsys
    )
    assert code == 0
    assert json.loads(out)["observations"][0]["repo"] == OTHER_REPO


def test_allow_repo_option_replaces_default(tmp_path, capsys):
    code, _, err = run_cli(
        tmp_path, "--repo", LAB, "--allow-repo", OTHER_REPO, "--observed-at", OBSERVED_AT, "--fetch-status", "FORBIDDEN", capsys=capsys
    )
    assert code == 2 and "repo_not_allowed" in err


# --- 5. 既存履歴 ----------------------------------------------------------------------------------


def test_appends_to_history_and_keeps_existing_order_and_values(tmp_path, capsys):
    broken = {"repo": 1, "junk": True}
    existing = [old_obs("2026-12-22T09:00:00+09:00", 90_000), broken, old_obs()]
    hist = write_json(tmp_path / "hist.json", history_doc(*existing, note="keep-me"))
    resp = write_json(tmp_path / "resp.json", response(size=101_000))
    code, out, _ = run_cli(
        tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp), "--history", str(hist), capsys=capsys
    )
    assert code == 0
    document = json.loads(out)
    assert document["schema"] == rsb.INPUT_SCHEMA
    assert document["note"] == "keep-me"
    assert document["observations"][:3] == existing  # 不正な要素も消さない
    assert document["observations"][3]["size_kb"] == 101_000


@pytest.mark.parametrize(
    ("content", "code_name"),
    [
        (None, "history_unreadable"),
        ("{oops", "history_invalid_json"),
        (json.dumps([]), "history_wrong_schema"),
        (json.dumps({"schema": "repo-size-budget-v1", "observations": []}), "history_wrong_schema"),
        (json.dumps({"observations": []}), "history_wrong_schema"),
        (json.dumps({"schema": rsb.INPUT_SCHEMA, "observations": {}}), "history_observations_not_array"),
        (json.dumps({"schema": rsb.INPUT_SCHEMA}), "history_observations_not_array"),
    ],
)
def test_broken_history_exits_2_and_is_not_overwritten(tmp_path, capsys, content, code_name):
    hist = tmp_path / "hist.json"
    if content is not None:
        hist.write_text(content, encoding="utf-8")
    code, out, err = run_cli(
        tmp_path,
        "--repo", LAB, "--observed-at", OBSERVED_AT, "--fetch-status", "FETCH_FAILED",
        "--history", str(hist), "--output", str(hist),
        capsys=capsys,
    )
    assert code == 2 and out == ""
    assert code_name in err
    if content is None:
        assert not hist.exists()
    else:
        assert hist.read_text(encoding="utf-8") == content


@pytest.mark.parametrize(
    ("existing_at", "existing_repo"),
    [
        (OBSERVED_AT, LAB),
        ("2026-12-24T00:00:00Z", LAB),  # 表記は違うが同じ時刻
        ("2026-12-24T00:00:00+00:00", LAB.lower()),  # repo の大文字小文字も無視
    ],
)
def test_same_repo_and_instant_is_not_added_again(tmp_path, capsys, existing_at, existing_repo):
    existing = [old_obs(), old_obs(existing_at, None, "FORBIDDEN", existing_repo)]
    hist = write_json(tmp_path / "hist.json", history_doc(*existing))
    resp = write_json(tmp_path / "resp.json", response(size=101_000))
    code, out, err = run_cli(
        tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp), "--history", str(hist), capsys=capsys
    )
    assert code == 0
    assert json.loads(out)["observations"] == existing
    assert "already_observed" in err


def test_same_instant_for_other_repo_is_added(tmp_path, capsys):
    existing = [old_obs(OBSERVED_AT, 5, repo=OTHER_REPO)]
    hist = write_json(tmp_path / "hist.json", history_doc(*existing))
    code, out, _ = run_cli(
        tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--fetch-status", "FORBIDDEN", "--history", str(hist), capsys=capsys
    )
    assert code == 0
    assert len(json.loads(out)["observations"]) == 2


def test_running_twice_is_idempotent(tmp_path, capsys):
    hist = write_json(tmp_path / "hist.json", history_doc(old_obs()))
    resp = write_json(tmp_path / "resp.json", response(size=101_000))
    args = ["--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp), "--history", str(hist), "--output", str(hist)]
    assert rso.main(args) == 0
    first = hist.read_text(encoding="utf-8")
    assert rso.main(args) == 0
    assert hist.read_text(encoding="utf-8") == first
    assert len(json.loads(first)["observations"]) == 2


def test_output_writes_only_that_file(tmp_path, capsys):
    resp = write_json(tmp_path / "resp.json", response())
    out_path = tmp_path / "out.json"
    before = sorted(p.name for p in tmp_path.iterdir())
    code, out, _ = run_cli(
        tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp), "--output", str(out_path), capsys=capsys
    )
    assert code == 0 and out == ""
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(before + ["out.json"])
    assert json.loads(out_path.read_text(encoding="utf-8"))["observations"][0]["size_kb"] == 123_456


# --- 6b. --output の書き込み（#1711：一時ファイル＋置き換え、output_unwritable） -----------------------


def _observe_into_history(tmp_path, capsys, hist):
    resp = write_json(tmp_path / "resp.json", response(size=101_000))
    return run_cli(
        tmp_path,
        "--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp),
        "--history", str(hist), "--output", str(hist),
        capsys=capsys,
    )


def test_output_same_as_history_leaves_no_temp_file(tmp_path, capsys):
    hist = write_json(tmp_path / "hist.json", history_doc(old_obs()))
    before = sorted(p.name for p in tmp_path.iterdir())
    code, out, err = _observe_into_history(tmp_path, capsys, hist)
    assert code == 0 and out == "" and err == ""
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(before + ["resp.json"])
    assert len(json.loads(hist.read_text(encoding="utf-8"))["observations"]) == 2


def test_output_uses_temp_file_in_same_directory_and_os_replace(tmp_path, capsys, monkeypatch):
    calls = []
    real_replace = rso.os.replace

    def spy(src, dst):
        calls.append((Path(src), Path(dst)))
        return real_replace(src, dst)

    monkeypatch.setattr(rso.os, "replace", spy)
    hist = write_json(tmp_path / "hist.json", history_doc(old_obs()))
    code, _, _ = _observe_into_history(tmp_path, capsys, hist)
    assert code == 0
    assert len(calls) == 1
    src, dst = calls[0]
    assert dst == hist and src.parent == hist.parent and src != hist


def _assert_unwritable(code, out, err, *secrets):
    assert code == 2 and out == ""
    assert err == "ERROR: output_unwritable\n"  # トレースバック・パス・repo 名を出さない
    for secret in secrets:
        assert secret not in err


def test_replace_failure_keeps_history_bytes_and_removes_temp(tmp_path, capsys, monkeypatch):
    hist = tmp_path / "hist.json"
    original = (json.dumps(history_doc(old_obs()), indent=4) + "\n").encode("utf-8")
    hist.write_bytes(original)

    def broken_replace(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(rso.os, "replace", broken_replace)
    code, out, err = _observe_into_history(tmp_path, capsys, hist)
    _assert_unwritable(code, out, err, str(tmp_path), LAB, "simulated")
    assert hist.read_bytes() == original
    assert sorted(p.name for p in tmp_path.iterdir()) == ["hist.json", "resp.json"]


def test_write_failure_keeps_history_bytes_and_removes_temp(tmp_path, capsys, monkeypatch):
    hist = tmp_path / "hist.json"
    original = (json.dumps(history_doc(old_obs())) + "\n").encode("utf-8")
    hist.write_bytes(original)
    real_fdopen = rso.os.fdopen

    class BrokenHandle:
        def __init__(self, handle):
            self._handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._handle.close()
            return False

        def write(self, text):
            self._handle.write(text[: len(text) // 2])  # 途中まで書いてから失敗する
            raise OSError("simulated write failure")

    monkeypatch.setattr(rso.os, "fdopen", lambda fd, *a, **k: BrokenHandle(real_fdopen(fd, *a, **k)))
    code, out, err = _observe_into_history(tmp_path, capsys, hist)
    _assert_unwritable(code, out, err, str(tmp_path), LAB, "simulated")
    assert hist.read_bytes() == original
    assert sorted(p.name for p in tmp_path.iterdir()) == ["hist.json", "resp.json"]


def test_missing_output_directory_exits_2(tmp_path, capsys):
    target = tmp_path / "no-such-dir" / "out.json"
    code, out, err = run_cli(
        tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--fetch-status", "FORBIDDEN", "--output", str(target), capsys=capsys
    )
    _assert_unwritable(code, out, err, str(tmp_path), LAB, "no-such-dir")
    assert not target.parent.exists()


def test_output_that_is_a_directory_exits_2_and_leaves_no_temp(tmp_path, capsys):
    target = tmp_path / "out.json"
    target.mkdir()
    code, out, err = run_cli(
        tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--fetch-status", "FORBIDDEN", "--output", str(target), capsys=capsys
    )
    _assert_unwritable(code, out, err, str(tmp_path), LAB)
    assert target.is_dir() and list(target.iterdir()) == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["out.json"]


# --- 6c. fsync・権限・シンボリックリンク（#1713：レイ P3-1・P3-2） -----------------------------------


def test_fsync_is_called_before_replace(tmp_path, capsys, monkeypatch):
    events = []
    real_fsync, real_replace = rso.os.fsync, rso.os.replace

    def spy_fsync(fd):
        events.append("fsync")
        return real_fsync(fd)

    def spy_replace(src, dst):
        events.append("replace")
        return real_replace(src, dst)

    monkeypatch.setattr(rso.os, "fsync", spy_fsync)
    monkeypatch.setattr(rso.os, "replace", spy_replace)
    hist = write_json(tmp_path / "hist.json", history_doc(old_obs()))
    code, _, _ = _observe_into_history(tmp_path, capsys, hist)
    assert code == 0
    assert events == ["fsync", "replace"]


def test_existing_0644_file_stays_0644(tmp_path, capsys):
    hist = write_json(tmp_path / "hist.json", history_doc(old_obs()))
    os.chmod(hist, 0o644)
    code, _, _ = _observe_into_history(tmp_path, capsys, hist)
    assert code == 0
    assert stat.S_IMODE(os.stat(hist).st_mode) == 0o644


def test_existing_file_mode_is_kept_even_when_not_default(tmp_path, capsys):
    hist = write_json(tmp_path / "hist.json", history_doc(old_obs()))
    os.chmod(hist, 0o640)
    code, _, _ = _observe_into_history(tmp_path, capsys, hist)
    assert code == 0
    assert stat.S_IMODE(os.stat(hist).st_mode) == 0o640


def test_new_file_uses_umask_022_as_0644(tmp_path, capsys):
    target = tmp_path / "out.json"
    previous = os.umask(0o022)
    try:
        code, _, _ = run_cli(
            tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--fetch-status", "FORBIDDEN",
            "--output", str(target), capsys=capsys,
        )
    finally:
        os.umask(previous)
    assert code == 0
    assert stat.S_IMODE(os.stat(target).st_mode) == 0o644


def test_symlink_output_exits_2_and_keeps_link_and_target(tmp_path, capsys):
    real = tmp_path / "real.json"
    original = (json.dumps(history_doc(old_obs())) + "\n").encode("utf-8")
    real.write_bytes(original)
    link = tmp_path / "hist.json"
    link.symlink_to(real.name)
    resp = write_json(tmp_path / "resp.json", response(size=101_000))
    code, out, err = run_cli(
        tmp_path,
        "--repo", LAB, "--observed-at", OBSERVED_AT, "--response", str(resp),
        "--history", str(link), "--output", str(link),
        capsys=capsys,
    )
    _assert_unwritable(code, out, err, str(tmp_path), LAB)
    assert link.is_symlink() and os.readlink(link) == real.name
    assert real.read_bytes() == original
    assert sorted(p.name for p in tmp_path.iterdir()) == ["hist.json", "real.json", "resp.json"]


def test_dangling_symlink_output_exits_2(tmp_path, capsys):
    link = tmp_path / "out.json"
    link.symlink_to("missing.json")
    code, out, err = run_cli(
        tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--fetch-status", "FORBIDDEN",
        "--output", str(link), capsys=capsys,
    )
    _assert_unwritable(code, out, err, str(tmp_path), LAB)
    assert link.is_symlink() and not (tmp_path / "missing.json").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["out.json"]


@pytest.mark.parametrize("name", ["fsync", "chmod"])
def test_fsync_or_chmod_failure_keeps_history_bytes_and_removes_temp(tmp_path, capsys, monkeypatch, name):
    hist = tmp_path / "hist.json"
    original = (json.dumps(history_doc(old_obs()), indent=3) + "\n").encode("utf-8")
    hist.write_bytes(original)
    replaced = []

    def broken(*args, **kwargs):
        raise OSError(f"simulated {name} failure")

    monkeypatch.setattr(rso.os, name, broken)
    monkeypatch.setattr(rso.os, "replace", lambda *a: replaced.append(a))
    code, out, err = _observe_into_history(tmp_path, capsys, hist)
    _assert_unwritable(code, out, err, str(tmp_path), LAB, "simulated")
    assert replaced == []
    assert hist.read_bytes() == original
    assert sorted(p.name for p in tmp_path.iterdir()) == ["hist.json", "resp.json"]


def test_stdout_mode_is_unchanged_when_output_is_omitted(tmp_path, capsys):
    before = sorted(p.name for p in tmp_path.iterdir())
    code, out, err = run_cli(
        tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, "--fetch-status", "FORBIDDEN", capsys=capsys
    )
    assert code == 0 and err == ""
    assert json.loads(out)["observations"][0]["status"] == "FORBIDDEN"
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_append_observation_does_not_mutate_input():
    history = history_doc(old_obs())
    snapshot = json.loads(json.dumps(history))
    new = rso.observation(LAB, OBSERVED_AT, 1, "OK")
    document, added = rso.append_observation(history, new)
    assert added and len(document["observations"]) == 2
    assert history == snapshot


# --- 6. S1 との結合 --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "status"),
    [
        (["--response", "RESP"], "OK"),
        (["--fetch-status", "FETCH_FAILED"], "FETCH_FAILED"),
        (["--fetch-status", "FORBIDDEN"], "FORBIDDEN"),
    ],
)
def test_output_is_used_by_budget_evaluate(tmp_path, capsys, args, status):
    resp = write_json(tmp_path / "resp.json", response(size=101_000))
    hist = write_json(tmp_path / "hist.json", history_doc(old_obs()))
    args = [str(resp) if a == "RESP" else a for a in args]
    code, out, _ = run_cli(
        tmp_path, "--repo", LAB, "--observed-at", OBSERVED_AT, *args, "--history", str(hist), capsys=capsys
    )
    assert code == 0
    result = rsb.evaluate(json.loads(out), datetime(2026, 12, 24, 12, 0, tzinfo=JST))
    assert result["rejected"] == []
    assert result["counts"]["rejected"] == 0
    repo = result["repos"][0]
    assert repo["observations_used"] == 2
    if status == "OK":
        assert repo["latest"]["size"] == {"kib": 101_000, "mib": rsb.mib(101_000)}
        assert repo["latest"]["jst_date"] == "2026-12-24"
        assert repo["missing_days"] == []
    else:
        # 取得失敗は欠測の日として見え、0 や「変化なし」にならない
        assert repo["latest"]["size"]["kib"] == 100_000
        assert repo["missing_days"] == [{"jst_date": "2026-12-24", "reason": status}]
        assert repo["unchanged_days"] == []


def test_script_runs_directly_without_network(tmp_path):
    """python3 scripts/repo_size_observe.py として直接動く。"""
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "repo_size_observe.py"), "--repo", LAB, "--observed-at", OBSERVED_AT, "--fetch-status", "FORBIDDEN"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["observations"][0]["status"] == "FORBIDDEN"
