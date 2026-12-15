"""#1546: deprecated OpenAI model fails with an explicit reason, and defaults stay aligned."""
from __future__ import annotations

import importlib
import io
import json
import os
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch
from urllib import error

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import scripts.ai_morning_analyst as analyst

SUCCESSOR = "gpt-6.2-sol"
DEPRECATED_BODY = json.dumps(
    {
        "error": {
            "message": "The model `gpt-5` has been deprecated, learn more here: https://platform.openai.com/docs/deprecations",
            "type": "invalid_request_error",
            "code": "model_not_found",
        }
    }
)


def _http_error(code: int, body: str) -> error.HTTPError:
    return error.HTTPError(
        analyst.API_URL, code, "error", hdrs=None, fp=io.BytesIO(body.encode("utf-8"))
    )


class ModelNotFoundErrorTest(unittest.TestCase):
    def _call(self, exc: error.HTTPError, model: str = "gpt-5") -> RuntimeError:
        with patch.object(analyst.request, "urlopen", side_effect=exc):
            with self.assertRaises(RuntimeError) as ctx:
                analyst.call_openai({"as_of": "2026-12-14"}, model=model, api_key="test-key")
        return ctx.exception

    def test_404_model_not_found_names_model_and_fix(self) -> None:
        message = str(self._call(_http_error(404, DEPRECATED_BODY)))
        self.assertIn("モデル `gpt-5` が使えません（廃止の可能性）", message)
        self.assertIn("リポジトリ変数 OPENAI_MODEL か既定値の更新が必要", message)
        self.assertIn("model_not_found", message)
        # The raw API detail is still kept for diagnosis.
        self.assertIn("OpenAI API HTTP 404", message)
        self.assertIn("has been deprecated", message)

    def test_404_message_uses_requested_model_name(self) -> None:
        message = str(self._call(_http_error(404, DEPRECATED_BODY), model="custom-model"))
        self.assertIn("モデル `custom-model` が使えません", message)

    def test_404_without_model_not_found_keeps_generic_message(self) -> None:
        body = json.dumps({"error": {"message": "Not found", "code": "not_found"}})
        message = str(self._call(_http_error(404, body)))
        self.assertEqual(message, f"OpenAI API HTTP 404: {body}")

    def test_non_json_404_keeps_generic_message(self) -> None:
        message = str(self._call(_http_error(404, "<html>gateway</html>")))
        self.assertEqual(message, "OpenAI API HTTP 404: <html>gateway</html>")

    def test_unexpected_json_shapes_keep_generic_message(self) -> None:
        for body in ("[]", '{"error": "model_not_found"}', '{"error": null}', "null"):
            with self.subTest(body=body):
                message = str(self._call(_http_error(404, body)))
                self.assertEqual(message, f"OpenAI API HTTP 404: {body}")

    def test_other_http_errors_unchanged(self) -> None:
        body = json.dumps({"error": {"message": "Rate limit", "code": "model_not_found"}})
        message = str(self._call(_http_error(429, body)))
        self.assertEqual(message, f"OpenAI API HTTP 429: {body}")

    def test_main_fails_without_writing_a_report(self) -> None:
        """main() ends with the error (non-zero exit), not an empty or partial report."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dataset_path = tmp_path / "morning-dataset.json"
            dataset_path.write_text(json.dumps({"as_of": "2026-12-14"}), encoding="utf-8")
            report_dir = tmp_path / "reports"
            diagnostics_dir = tmp_path / "diagnostics"
            argv = [
                "ai_morning_analyst.py",
                "--input", str(dataset_path),
                "--report-dir", str(report_dir),
                "--diagnostics-dir", str(diagnostics_dir),
                "--optimized-output", str(tmp_path / "optimized.json"),
                "--model", "gpt-5",
            ]
            with patch.object(sys, "argv", argv), \
                    patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}), \
                    patch.object(analyst, "optimize_dataset", return_value=({"as_of": "2026-12-14"}, {"status": "OK"})), \
                    patch.object(analyst.request, "urlopen", side_effect=_http_error(404, DEPRECATED_BODY)):
                with self.assertRaises(RuntimeError) as ctx:
                    analyst.main()
            self.assertIn("モデル `gpt-5` が使えません", str(ctx.exception))
            self.assertFalse(report_dir.exists())
            self.assertFalse(diagnostics_dir.exists())


class DefaultModelTest(unittest.TestCase):
    def test_script_default_is_successor_when_variable_unset(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "OPENAI_MODEL"}
        with patch.dict(os.environ, env, clear=True):
            module = importlib.reload(analyst)
            self.assertEqual(module.DEFAULT_MODEL, SUCCESSOR)
        importlib.reload(analyst)

    def test_variable_still_takes_precedence(self) -> None:
        with patch.dict(os.environ, {"OPENAI_MODEL": "owner-chosen-model"}):
            module = importlib.reload(analyst)
            self.assertEqual(module.DEFAULT_MODEL, "owner-chosen-model")
        importlib.reload(analyst)

    def test_all_defaults_aligned(self) -> None:
        workflow_pattern = re.compile(r"vars\.OPENAI_MODEL \|\| '([^']+)'")
        for name in ("ai-morning-analyst.yml", "daily-knowledge-trigger.yml", "openai-spike.yml"):
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            self.assertEqual(workflow_pattern.findall(text), [SUCCESSOR], name)
        script_pattern = re.compile(r'os\.environ\.get\("OPENAI_MODEL", "([^"]+)"\)')
        for name in ("ai_morning_analyst.py", "daily_knowledge_planner.py", "openai_spike.py"):
            text = (ROOT / "scripts" / name).read_text(encoding="utf-8")
            self.assertEqual(script_pattern.findall(text), [SUCCESSOR], name)


if __name__ == "__main__":
    unittest.main()
