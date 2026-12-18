import json
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from common import (cache_descriptor, create_job, file_fingerprint, job_input_files, load_json,
                    make_job_id, sanitize_topic, save_json, signature_matches, validate_document)
from unittest.mock import patch


class CommonTests(unittest.TestCase):
    def test_job_name_sanitizes_windows_characters(self):
        self.assertEqual(sanitize_topic(' 周末 / 露营:*? " '), "周末-露营")
        self.assertEqual(make_job_id("周末 露营", "2026-01-01"), "2026-01-01-周末-露营")

    def test_small_file_uses_full_sha256(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "a.bin"
            path.write_bytes(b"abc")
            result = file_fingerprint(path)
            self.assertEqual(result["algorithm"], "sha256-full")
            self.assertEqual(result["size"], 3)
            self.assertEqual(len(result["sha256"]), 64)

    def test_cache_changes_with_config(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.bin"
            meta = Path(directory) / "meta.json"
            source.write_bytes(b"same media")
            save_json(meta, {"cache": cache_descriptor(source, "probe", {"width": 540}, "2")})
            self.assertTrue(signature_matches(meta, source, "probe", {"width": 540}, "2"))
            self.assertFalse(signature_matches(meta, source, "probe", {"width": 720}, "2"))
            self.assertFalse(signature_matches(meta, source, "probe", {"width": 540}, "3"))

    def test_all_schemas_are_valid_json(self):
        from jsonschema import Draft202012Validator
        schema_dir = Path(__file__).resolve().parents[1] / "schemas"
        files = sorted(schema_dir.glob("*.schema.json"))
        self.assertTrue({"brief", "sources", "plan", "history", "manifest", "plan_candidates",
                         "material_understanding", "director_brief"}.issubset(
            {path.name.removesuffix(".schema.json") for path in files}))
        for path in files:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["$schema"], "https://json-schema.org/draft/2020-12/schema")
            Draft202012Validator.check_schema(data)

    def test_schema_rejects_bad_audio_policy(self):
        with self.assertRaises(ValueError):
            validate_document({"audio_policy": "fake"}, "brief")

    def test_new_job_defaults_to_autonomous_workflow_without_template(self):
        with tempfile.TemporaryDirectory() as directory, patch("common.JOBS_DIR", Path(directory)):
            job = create_job("自动策划", "2026-09-16")
            brief = load_json(job / "brief.json")
        self.assertEqual(brief["intake_mode"], "autonomous")
        self.assertEqual(brief["creative_authority"], "llm")
        self.assertFalse(brief["user_direction"]["provided"])
        self.assertNotIn("creative_brief", brief)

    def test_job_scan_is_isolated(self):
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "2026-01-01-first"
            second = Path(directory) / "2026-01-01-second"
            (first / "input").mkdir(parents=True)
            (second / "input").mkdir(parents=True)
            (first / "input" / "one.jpg").write_bytes(b"one")
            (second / "input" / "two.jpg").write_bytes(b"two")
            with patch("common.resolve_job", return_value=first):
                found = job_input_files(first, {".jpg"})
            self.assertEqual([path.name for path in found], ["one.jpg"])


if __name__ == "__main__":
    unittest.main()
