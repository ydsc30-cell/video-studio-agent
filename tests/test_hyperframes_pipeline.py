"""HyperFrames 适配器测试；所有进程均为 mock，不启动服务或渲染。"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import common
import hyperframes_pipeline as hp


def completed(arguments, payload=None, returncode=0, stdout=None, stderr=""):
    if stdout is None:
        stdout = json.dumps(payload if payload is not None else {"ok": True})
    return subprocess.CompletedProcess(arguments, returncode, stdout=stdout, stderr=stderr)


class HyperFramesPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.jobs_dir = Path(self.temporary.name) / "jobs"
        self.job = self.jobs_dir / "2026-12-15-本地适配"
        self.work = self.job / "work" / "versions" / "v001-测试"
        self.composition = self.work / "composition"
        self.composition.mkdir(parents=True)
        (self.composition / "index.html").write_text("<html></html>", encoding="utf-8")
        common.save_json(self.work / "plan.json", {"title": "测试/标题:01", "version": "v001"})
        self.jobs_patch = patch.object(common, "JOBS_DIR", self.jobs_dir)
        self.jobs_patch.start()
        self.addCleanup(self.jobs_patch.stop)

    def run_result(self, command, payload=None, returncode=0, stdout=None, stderr=""):
        with patch.object(hp.subprocess, "run", return_value=completed(
            command, payload=payload, returncode=returncode, stdout=stdout, stderr=stderr,
        )) as mocked:
            yield mocked

    def test_environment_is_pinned_to_workspace_runtime(self):
        with patch.dict(os.environ, {
            "HYPERFRAMES_BROWSER_PATH": "outside-browser.exe",
            "HYPERFRAMES_FFMPEG_PATH": "outside-ffmpeg.exe",
            "NODE_PATH": "outside-node-modules",
            "PATH": "outside-bin",
        }):
            env = hp.local_environment()
        self.assertEqual(env["HYPERFRAMES_BROWSER_PATH"], str(hp.BROWSER_EXE))
        self.assertEqual(env["HYPERFRAMES_FFMPEG_PATH"], str(hp.FFMPEG_EXE))
        self.assertEqual(env["HYPERFRAMES_FFPROBE_PATH"], str(hp.FFPROBE_EXE))
        self.assertEqual(env["HYPERFRAMES_CACHE_DIR"], str(hp.CACHE_DIR))
        self.assertEqual(env["HYPERFRAMES_FONT_CACHE_DIR"], str(hp.FONT_CACHE_DIR))
        self.assertNotIn("NODE_PATH", env)
        self.assertNotIn("outside", env["PATH"])
        self.assertEqual(env["HYPERFRAMES_NO_TELEMETRY"], "1")

    def test_runner_uses_direct_argument_list_without_shell(self):
        with patch.object(hp.subprocess, "run", return_value=completed([], {"ok": True})) as mocked:
            result = hp.run_hyperframes(["doctor", "--json"], self.composition)
        self.assertEqual(result.returncode, 0)
        arguments = mocked.call_args.args[0]
        self.assertEqual(arguments[:3], [str(hp.NODE_EXE), str(hp.HYPERFRAMES_CLI), "doctor"])
        self.assertNotIn("npx", arguments)
        self.assertEqual(mocked.call_args.kwargs["cwd"], str(self.composition.resolve()))
        self.assertFalse(mocked.call_args.kwargs["shell"])
        self.assertFalse(mocked.call_args.kwargs["check"])

    def test_doctor_gates_on_json_ok_even_when_process_exits_zero(self):
        with patch.object(hp.subprocess, "run", return_value=completed([], {"ok": False, "checks": []})):
            with self.assertRaises(hp.HyperFramesError) as caught:
                hp.doctor()
        self.assertEqual(caught.exception.returncode, 0)

    def test_check_persists_json_report_in_version_qa(self):
        payload = {"ok": True, "lint": {"errors": []}, "browserSkipped": False}
        with patch.object(hp.subprocess, "run", return_value=completed([], payload)) as mocked:
            record = hp.check(self.job.name, "v001", at="0.5,1", samples=12, timeout=30000)
        report = self.work / "qa" / hp.CHECK_REPORT
        self.assertTrue(report.is_file())
        self.assertEqual(common.load_json(report), record)
        self.assertEqual(record["job_id"], self.job.name)
        self.assertEqual(record["version"], "v001")
        self.assertEqual(mocked.call_args.args[0][2:], [
            "check", "--json", "--at", "0.5,1", "--samples", "12", "--timeout", "30000",
        ])

    def test_failed_check_is_persisted_before_error_is_raised(self):
        payload = {"ok": False, "lint": {"errors": [{"code": "bad"}]}}
        with patch.object(hp.subprocess, "run", return_value=completed([], payload, returncode=1)):
            with self.assertRaises(hp.HyperFramesError):
                hp.check(self.job.name, "v001")
        self.assertFalse(common.load_json(self.work / "qa" / hp.CHECK_REPORT)["ok"])

    def test_snapshot_forwards_only_review_parameters_and_persists_result(self):
        payload = {"ok": True, "frames": [{"path": "frame.png", "time": 1.0}]}
        with patch.object(hp.subprocess, "run", return_value=completed([], payload)) as mocked:
            hp.snapshot(
                self.job.name, "v001", at="1,2", frames=2,
                time_range="0,3", composition_id="root",
            )
        self.assertEqual(mocked.call_args.args[0][2:], [
            "snapshot", "--json", "--at", "1,2", "--frames", "2",
            "--range", "0,3", "--composition", "root",
        ])
        report = common.load_json(self.work / "qa" / hp.SNAPSHOT_REPORT)
        self.assertEqual(report["frames"][0]["path"], "frame.png")

    def test_preview_uses_required_flags_and_persists_studio_information(self):
        payload = {
            "ok": True, "url": "http://localhost:3017/#project/composition",
            "port": 3017, "browserOpened": False,
        }
        with patch.object(hp, "check_execution"), patch.object(
            hp, "load_json", return_value={"composition_fingerprint": {"sha256": "abc"}, "spec_fingerprint": {"sha256": "def"}},
        ), patch.object(hp.subprocess, "run", return_value=completed([], payload)) as mocked:
            record = hp.preview(self.job.name, "v001", port=3017)
        self.assertEqual(mocked.call_args.args[0][2:], [
            "preview", "--background", "--no-open", "--json", "--port", "3017",
        ])
        self.assertEqual(record["url"], payload["url"])
        self.assertEqual(record["state"], "running")
        saved = common.load_json(hp.studio_state_path(self.job.name, "v001"))
        self.assertEqual(saved, record)

    def test_preview_normalizes_nested_cli_result(self):
        payload = {"ok": True, "result": {
            "state": "started", "ready": True,
            "studioUrl": "http://127.0.0.1:3002/#project/smoke",
        }}
        with patch.object(hp, "check_execution"), patch.object(
            hp, "load_json", return_value={"composition_fingerprint": {"sha256": "abc"}, "spec_fingerprint": {"sha256": "def"}},
        ), patch.object(hp.subprocess, "run", return_value=completed([], payload)):
            record = hp.preview(self.job.name, "v001")
        self.assertTrue(record["running"])
        self.assertEqual(record["state"], "running")
        self.assertEqual(record["url"], payload["result"]["studioUrl"])

    def test_preview_status_updates_only_current_version_state(self):
        state_path = hp.studio_state_path(self.job.name, "v001")
        common.save_json(state_path, {"url": "http://localhost:3002/#project/composition"})
        with patch.object(hp.subprocess, "run", return_value=completed(
            [], {"ok": True, "running": False, "status": "stopped"},
        )) as mocked:
            record = hp.preview_status(self.job.name, "v001")
        self.assertEqual(mocked.call_args.args[0][2:], ["preview", "--status", "--json"])
        self.assertEqual(mocked.call_args.kwargs["cwd"], str(self.composition.resolve()))
        self.assertFalse(record["running"])
        self.assertEqual(record["url"], "http://localhost:3002/#project/composition")

    def test_stop_preview_is_scoped_to_current_composition(self):
        with patch.object(hp.subprocess, "run", return_value=completed([], {"ok": True, "stopped": True})) as mocked:
            record = hp.stop_preview(self.job.name, "v001")
        self.assertEqual(mocked.call_args.args[0][2:], ["preview", "--stop", "--json"])
        self.assertEqual(mocked.call_args.kwargs["cwd"], str(self.composition.resolve()))
        self.assertFalse(record["running"])
        self.assertEqual(record["state"], "stopped")

    def test_render_checks_authorization_before_invoking_hyperframes(self):
        calls = []

        def authorized(job, version):
            calls.append("authorized")

        def invoke(command, **kwargs):
            calls.append("render")
            output = Path(command[command.index("--output") + 1])
            output.write_bytes(b"rendered")
            return completed(command, stdout="render complete")

        with patch.object(hp, "check_execution", side_effect=authorized), patch.object(
            hp.subprocess, "run", side_effect=invoke,
        ) as mocked:
            record = hp.render(self.job.name, "v001")
        self.assertEqual(calls, ["authorized", "render"])
        command = mocked.call_args.args[0]
        self.assertEqual(command[2:7], ["render", "--workers", "1", "--no-browser-gpu", "--strict"])
        self.assertEqual(Path(record["output"]).name, "测试标题01.mp4")
        self.assertEqual(Path(record["output"]).read_bytes(), b"rendered")
        temporary = Path(command[command.index("--output") + 1])
        self.assertNotEqual(temporary, Path(record["output"]))
        self.assertFalse(temporary.exists())

    def test_render_failure_preserves_existing_target_and_removes_temporary_file(self):
        output_dir = self.job / "output" / "v001-测试"
        output_dir.mkdir(parents=True)
        target = output_dir / hp.output_name({"title": "测试/标题:01"})
        target.write_bytes(b"old")

        def invoke(command, **kwargs):
            Path(command[command.index("--output") + 1]).write_bytes(b"partial")
            return completed(command, returncode=1, stdout="", stderr="failed")

        with patch.object(hp, "check_execution"), patch.object(hp.subprocess, "run", side_effect=invoke) as mocked:
            with self.assertRaises(hp.HyperFramesError):
                hp.render(self.job.name, "v001")
        self.assertEqual(target.read_bytes(), b"old")
        command = mocked.call_args.args[0]
        self.assertFalse(Path(command[command.index("--output") + 1]).exists())

    def test_render_requires_validated_preview_before_invoking_hyperframes(self):
        with patch.object(hp, "check_execution"), patch.object(
            hp, "load_json", return_value={"format": "hyperframes", "title": "测试"},
        ), patch.object(
            hp, "check_preview_artifacts", side_effect=ValueError("预览已过期"),
        ), patch.object(hp.subprocess, "run") as mocked:
            with self.assertRaisesRegex(ValueError, "预览已过期"):
                hp.render(self.job.name, "v001")
        mocked.assert_not_called()

    def test_render_rejects_execution_before_opening_an_output_file(self):
        with patch.object(hp, "check_execution", side_effect=ValueError("not confirmed")), patch.object(
            hp.subprocess, "run",
        ) as mocked:
            with self.assertRaisesRegex(ValueError, "not confirmed"):
                hp.render(self.job.name, "v001")
        mocked.assert_not_called()
        self.assertEqual(list((self.job / "output").glob("*.mp4")), [])

    def test_output_name_handles_windows_reserved_names(self):
        self.assertEqual(hp.output_name({"title": "CON"}), "_CON.mp4")
        self.assertEqual(hp.output_name({"title": "  "}), "成片.mp4")
        self.assertNotIn("/", hp.output_name({"title": "a/b:c* d"}))

    def test_cli_defaults_to_one_render_worker(self):
        args = hp.build_parser().parse_args(["render", "--job", self.job.name, "--version", "v001"])
        self.assertIsInstance(args, argparse.Namespace)
        self.assertEqual(args.workers, 1)

    def test_cli_returns_json_error_without_invoking_real_process(self):
        with patch.object(hp, "preview", side_effect=hp.HyperFramesError("mock failure")), patch.object(
            hp.subprocess, "run",
        ) as mocked:
            with patch("sys.stderr") as stderr:
                code = hp.main(["preview", "--job", self.job.name])
        self.assertEqual(code, 1)
        mocked.assert_not_called()
        self.assertIn("mock failure", "".join(call.args[0] for call in stderr.write.call_args_list))

    def test_stale_settings_lock_is_cleared_before_running_hyperframes(self):
        lock = Path(self.temporary.name) / "config.json.lock"
        lock.write_text("stale-token", encoding="utf-8")
        old = lock.stat().st_mtime - 60
        os.utime(lock, (old, old))
        with patch.object(hp, "SETTINGS_LOCK", lock), patch.object(
            hp.subprocess, "run", return_value=completed([], {"ok": True}),
        ):
            hp.run_hyperframes(["doctor", "--json"], self.composition)
        self.assertFalse(lock.exists())

    def test_fresh_settings_lock_is_left_alone(self):
        lock = Path(self.temporary.name) / "config.json.lock"
        lock.write_text("active-token", encoding="utf-8")
        with patch.object(hp, "SETTINGS_LOCK", lock), patch.object(
            hp.subprocess, "run", return_value=completed([], {"ok": True}),
        ):
            hp.run_hyperframes(["doctor", "--json"], self.composition)
        self.assertTrue(lock.exists())

    def test_render_removes_transaction_leftovers_from_output(self):
        def invoke(command, **kwargs):
            output_dir = self.job / "output" / "v001-测试"
            leftover = output_dir / "..测试标题01.abc123.tmp.hf-transaction-zz9y8x"
            leftover.mkdir(parents=True, exist_ok=True)
            (leftover / "owner.json").write_text("{}", encoding="utf-8")
            Path(command[command.index("--output") + 1]).write_bytes(b"rendered")
            return completed(command, stdout="render complete")

        with patch.object(hp, "check_execution"), patch.object(
            hp.subprocess, "run", side_effect=invoke,
        ):
            hp.render(self.job.name, "v001")
        output_dir = self.job / "output" / "v001-测试"
        self.assertEqual([p.name for p in output_dir.iterdir() if p.is_dir()], [])


if __name__ == "__main__":
    unittest.main()
