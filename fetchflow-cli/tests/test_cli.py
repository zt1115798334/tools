import json
import tempfile
import unittest
import requests
from pathlib import Path
from unittest.mock import patch

from fetchflow_cli.main import (
    Task, _safe_error, apply_checksums, download, load_checksum_file, parse_commands, overall_progress, progress_bar, speed_graph, restore, save_manifest, preflight, preflight_tasks, _content_disposition_filename, assign_task_ids, get_task, remove_task, set_task_priority, ordered_tasks, task_exit_code,
    validate_unique_outputs,
)


class ProgressBarTests(unittest.TestCase):
    def test_progress_bar_shows_percentage_and_filled_track(self):
        task = Task("https://example.com/file.bin", "file.bin", downloaded=50, total=100)
        rendered = progress_bar(task, width=10)
        self.assertIn("50.0%", rendered)
        self.assertIn("█████", rendered)
        self.assertIn("░░░░░", rendered)

    def test_overall_progress_uses_tasks_with_known_total(self):
        tasks = [
            Task("https://example.com/a", "a", downloaded=50, total=100),
            Task("https://example.com/b", "b", downloaded=25, total=100),
            Task("https://example.com/c", "c", downloaded=100),
        ]
        self.assertEqual(overall_progress(tasks), 37.5)

    def test_progress_bar_handles_unknown_total(self):
        task = Task("https://example.com/file.bin", "file.bin", downloaded=1024)
        self.assertIn("总量未知", progress_bar(task))


class SpeedGraphTests(unittest.TestCase):
    def test_speed_graph_renders_recent_samples(self):
        task = Task("https://example.com/file.bin", "file.bin", speed_history=[0, 50, 100])
        rendered = speed_graph(task, width=3)
        self.assertIn("▁▄█", rendered)

    def test_speed_graph_handles_no_samples(self):
        task = Task("https://example.com/file.bin", "file.bin")
        self.assertIn("—", speed_graph(task))

    def test_speed_sampling_keeps_only_twelve_points(self):
        task = Task("https://example.com/file.bin", "file.bin")
        task.speed_history = list(range(12))
        task._sample_time -= 1
        task.downloaded = 100
        task.sample()
        self.assertEqual(len(task.speed_history), 12)


class InputAutoDetectionTests(unittest.TestCase):
    def test_multiple_commands_and_headers(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands(
                'curl.exe -L "https://example.com/a.zip" -H "User-Agent: Test" -o "a.zip"\n'
                'curl "https://example.com/b.zip" -b "sid=abc" -o "b.zip"\nEND',
                Path(tmp),
            )
            self.assertEqual(len(tasks), 2)
            self.assertEqual(Path(tasks[0].output).name, "a.zip")
            self.assertEqual(tasks[0].headers["User-Agent"], "Test")
            self.assertEqual(tasks[1].headers["Cookie"], "sid=abc")

    def test_filename_from_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands("curl https://example.com/archive%20one.zip", Path(tmp))
            self.assertEqual(Path(tasks[0].output).name, "archive one.zip")

    def test_standalone_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands("https://example.com/files/photo%20one.jpg?token=abc", Path(tmp))
            self.assertEqual(len(tasks), 1)
            self.assertEqual(Path(tasks[0].output).name, "photo one.jpg")
            self.assertEqual(tasks[0].url, "https://example.com/files/photo%20one.jpg?token=abc")

    def test_blank_lines_do_not_discard_following_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands(
                '\nhttps://example.com/a.zip\n\ncurl.exe -L https://example.com/b.zip -o b.zip\nEND',
                Path(tmp),
            )
            self.assertEqual(len(tasks), 2)

    def test_windows_curl_user_option_is_not_treated_as_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands(
                'curl.exe -u "user:pass" "https://example.com/a.zip" -o a.zip',
                Path(tmp),
            )
            self.assertEqual(tasks[0].url, "https://example.com/a.zip")
            self.assertTrue(tasks[0].headers["Authorization"].startswith("Basic "))

    def test_aria2_basic_command_and_headers(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands(
                'aria2c -c -x 8 -s 8 -d "D:/ignored" -o "video.mp4" '
                '-H "Cookie: sid=abc" --user-agent="FetchFlow Test" '
                '"https://example.com/video?id=1"',
                Path(tmp),
            )
            self.assertEqual(len(tasks), 1)
            self.assertEqual(Path(tasks[0].output).name, "video.mp4")
            self.assertEqual(tasks[0].headers["Cookie"], "sid=abc")
            self.assertEqual(tasks[0].headers["User-Agent"], "FetchFlow Test")

    def test_aria2_multiple_urls(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands(
                'aria2c -c https://example.com/a.zip https://example.com/b.zip',
                Path(tmp),
            )
            self.assertEqual(len(tasks), 2)
            self.assertEqual(Path(tasks[0].output).name, "a.zip")
            self.assertEqual(Path(tasks[1].output).name, "b.zip")

    def test_aria2_http_basic_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands(
                'aria2c --http-user=user --http-passwd=pass https://example.com/a.zip',
                Path(tmp),
            )
            self.assertTrue(tasks[0].headers["Authorization"].startswith("Basic "))

    def test_aria2_output_with_multiple_urls_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                parse_commands('aria2c -o same.zip https://example.com/a https://example.com/b', Path(tmp))

    def test_mixed_aria2_curl_and_http(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands(
                'https://example.com/a.zip\n'
                'curl.exe -L https://example.com/b.zip -o b.zip\n'
                'aria2c -c https://example.com/c.zip',
                Path(tmp),
            )
            self.assertEqual(len(tasks), 3)

    def test_curl_resume_option_and_baidu_style_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands(
                'curl.exe -L -C - "https://d.pcs.baidu.com/file/example?fid=1&sign=abc&access_token=redacted" '
                '-o "LLP_1634.jpg" -A "pan.baidu.com"',
                Path(tmp),
            )
            self.assertEqual(len(tasks), 1)
            self.assertEqual(Path(tasks[0].output).name, "LLP_1634.jpg")
            self.assertEqual(tasks[0].headers["User-Agent"], "pan.baidu.com")
            self.assertIn("access_token=redacted", tasks[0].url)

    def test_windows_backslashes_and_quoted_output_path_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands(
                'curl.exe -L "https://example.com/a.zip" -o "folder\\child file.zip"',
                Path(tmp),
            )
            self.assertIn(r"folder\child file.zip", tasks[0].output)

    def test_curl_multiple_urls_create_multiple_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands(
                'curl.exe -L "https://example.com/a.zip" "https://example.com/b.zip"',
                Path(tmp),
            )
            self.assertEqual([Path(task.output).name for task in tasks], ["a.zip", "b.zip"])

    def test_curl_multiple_urls_with_one_output_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "多个 URL"):
                parse_commands(
                    'curl.exe https://example.com/a https://example.com/b -o same.zip',
                    Path(tmp),
                )

    def test_curl_remote_name_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = parse_commands(
                'curl.exe -L -O https://example.com/downloads/archive.tar.gz',
                Path(tmp),
            )
            self.assertEqual(Path(tasks[0].output).name, "archive.tar.gz")

    def test_curl_proxy_is_not_silently_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "尚不支持.*代理"):
                parse_commands(
                    'curl.exe --proxy http://127.0.0.1:7890 https://example.com/a.zip',
                    Path(tmp),
                )

    def test_missing_url_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                parse_commands("curl -o file.zip", Path(tmp))



class PreflightTests(unittest.TestCase):
    class FakeResponse:
        def __init__(self, status_code=200, headers=None):
            self.status_code = status_code
            self.headers = headers or {}
            self.closed = False
        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.exceptions.HTTPError("HTTP {}".format(self.status_code), response=self)
        def close(self):
            self.closed = True

    def test_head_success_extracts_metadata_and_range(self):
        task = Task("https://example.com/file.bin", "local.bin")
        response = self.FakeResponse(headers={
            "Content-Length": "1234", "Accept-Ranges": "bytes",
            "Content-Disposition": "attachment; filename*=UTF-8''remote%20name.bin",
            "Content-Type": "application/octet-stream",
        })
        with patch("fetchflow_cli.main.requests.head", return_value=response):
            self.assertTrue(preflight(task, timeout=5))
        self.assertEqual(task.preflight_status, "预检通过")
        self.assertEqual(task.remote_size, 1234)
        self.assertEqual(task.remote_filename, "remote name.bin")
        self.assertTrue(task.supports_range)
        self.assertEqual(task.content_type, "application/octet-stream")
        self.assertTrue(response.closed)

    def test_head_405_falls_back_to_one_byte_range_probe(self):
        task = Task("https://example.com/file.bin", "local.bin")
        head = self.FakeResponse(status_code=405)
        probe = self.FakeResponse(status_code=206, headers={
            "Content-Range": "bytes 0-0/900", "Content-Length": "1",
        })
        with patch("fetchflow_cli.main.requests.head", return_value=head), patch(
            "fetchflow_cli.main.requests.get", return_value=probe
        ) as get:
            self.assertTrue(preflight(task, timeout=5))
        self.assertEqual(task.remote_size, 900)
        self.assertTrue(task.supports_range)
        self.assertEqual(get.call_args.kwargs["headers"]["Range"], "bytes=0-0")
        self.assertTrue(probe.closed)

    def test_404_is_definitive_preflight_failure(self):
        task = Task("https://example.com/missing", "missing.bin")
        missing = self.FakeResponse(status_code=404)
        with patch("fetchflow_cli.main.requests.head", return_value=missing), patch(
            "fetchflow_cli.main.requests.get", return_value=missing
        ):
            self.assertFalse(preflight(task, timeout=5))
        self.assertEqual(task.preflight_status, "预检失败")
        self.assertIn("HTTP 404", task.preflight_error)

    def test_transient_preflight_error_does_not_block_download(self):
        task = Task("https://example.com/file.bin", "file.bin")
        with patch("fetchflow_cli.main.requests.head", side_effect=requests.exceptions.ConnectionError("offline")), patch(
            "fetchflow_cli.main.requests.get", side_effect=requests.exceptions.Timeout("timeout")
        ):
            self.assertTrue(preflight(task, timeout=5))
        self.assertEqual(task.preflight_status, "预检未知（继续下载）")

    def test_content_disposition_filename_fallback(self):
        self.assertEqual(_content_disposition_filename('attachment; filename="my file.zip"'), "my file.zip")

    def test_preflight_tasks_excludes_only_definitive_failures(self):
        tasks = [Task("https://example.com/a", "a"), Task("https://example.com/b", "b")]
        with patch("fetchflow_cli.main.preflight", side_effect=[False, True]):
            eligible = preflight_tasks(tasks, jobs=2, timeout=5)
        self.assertEqual(eligible, [tasks[1]])




class TaskManagementTests(unittest.TestCase):
    def test_task_ids_are_assigned_and_preserved(self):
        tasks = [Task("https://example.com/a", "a"), Task("https://example.com/b", "b", task_id=7)]
        assign_task_ids(tasks)
        self.assertEqual([task.task_id for task in tasks], [8, 7])
        assign_task_ids(tasks)
        self.assertEqual([task.task_id for task in tasks], [8, 7])

    def test_priority_updates_and_queue_order(self):
        tasks = [
            Task("https://example.com/a", "a", task_id=1),
            Task("https://example.com/b", "b", task_id=2),
            Task("https://example.com/c", "c", task_id=3),
        ]
        set_task_priority(tasks, "1=5")
        set_task_priority(tasks, "3=20")
        self.assertEqual([task.task_id for task in ordered_tasks(tasks)], [3, 1, 2])
        with self.assertRaisesRegex(ValueError, "范围"):
            set_task_priority(tasks, "2=1001")

    def test_priority_rejects_unknown_task_and_bad_format(self):
        tasks = [Task("https://example.com/a", "a", task_id=1)]
        with self.assertRaisesRegex(ValueError, "找不到任务"):
            set_task_priority(tasks, "9=10")
        with self.assertRaisesRegex(ValueError, "格式"):
            set_task_priority(tasks, "not-an-assignment")

    def test_remove_task_removes_only_selected_id(self):
        tasks = [
            Task("https://example.com/a", "a", task_id=1),
            Task("https://example.com/b", "b", task_id=2),
        ]
        removed = remove_task(tasks, 1)
        self.assertEqual(removed.output, "a")
        self.assertEqual([task.task_id for task in tasks], [2])
        with self.assertRaisesRegex(ValueError, "找不到任务"):
            get_task(tasks, 1)

    def test_exit_codes_distinguish_success_failure_and_interrupt(self):
        self.assertEqual(task_exit_code([Task("https://example.com/a", "a", status="已完成")]), 0)
        self.assertEqual(task_exit_code([Task("https://example.com/a", "a", status="下载失败")]), 1)
        self.assertEqual(task_exit_code([Task("https://example.com/a", "a", status="校验失败")]), 1)
        self.assertEqual(task_exit_code([Task("https://example.com/a", "a", status="已取消")]), 130)

    def test_manifest_persists_task_id_and_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "tasks.json"
            tasks = [Task("https://example.com/a", str(Path(tmp) / "a"), priority=12)]
            save_manifest(manifest, tasks)
            restored = restore(manifest)
            self.assertEqual(restored[0].task_id, 1)
            self.assertEqual(restored[0].priority, 12)

    def test_manifest_rejects_invalid_priority(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "tasks.json"
            manifest.write_text(json.dumps([{
                "id": 1, "priority": 1001, "url": "https://example.com/a",
                "output": "a", "headers": {},
            }]), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "优先级无效"):
                restore(manifest)

class StabilityTests(unittest.TestCase):
    class FakeResponse:
        def __init__(self, status_code=200, headers=None, chunks=None):
            self.status_code = status_code
            self.headers = headers or {}
            self.chunks = chunks or []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.exceptions.HTTPError("HTTP {}".format(self.status_code), response=self)

        def iter_content(self, chunk_size):
            yield from self.chunks

    def test_sha256_download_passes_and_promotes_part_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "verified.bin"
            task = Task("https://example.com/verified.bin", str(target), checksum_algorithm="sha256", checksum_expected="2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824")
            response = self.FakeResponse(headers={"Content-Length": "5"}, chunks=[b"hello"])
            with patch("fetchflow_cli.main.requests.get", return_value=response):
                download(task, retries=0, timeout=5)
            self.assertEqual(task.status, "已完成")
            self.assertEqual(target.read_bytes(), b"hello")
            self.assertFalse(Path(str(target) + ".part").exists())

    def test_checksum_mismatch_keeps_part_and_does_not_publish_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "bad.bin"
            task = Task("https://example.com/bad.bin", str(target), checksum_algorithm="sha256", checksum_expected="0" * 64)
            response = self.FakeResponse(headers={"Content-Length": "5"}, chunks=[b"hello"])
            with patch("fetchflow_cli.main.requests.get", return_value=response):
                download(task, retries=0, timeout=5)
            self.assertEqual(task.status, "校验失败")
            self.assertFalse(target.exists())
            self.assertEqual(Path(str(target) + ".part").read_bytes(), b"hello")
            self.assertIn("SHA256 校验失败", task.error)

    def test_existing_target_is_verified_before_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "existing.bin"
            target.write_bytes(b"hello")
            task = Task("https://example.com/existing.bin", str(target), checksum_algorithm="md5", checksum_expected="5d41402abc4b2a76b9719d911017c592")
            download(task, retries=0, timeout=5)
            self.assertEqual(task.status, "已跳过（校验通过）")

    def test_checksum_file_maps_multiple_tasks_by_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            checksum_file = Path(tmp) / "checksums.txt"
            checksum_file.write_text("5d41402abc4b2a76b9719d911017c592  a.bin\n2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824 *folder/b.bin\n", encoding="utf-8")
            tasks = [Task("https://example.com/a", str(Path(tmp) / "a.bin")), Task("https://example.com/b", str(Path(tmp) / "b.bin"))]
            apply_checksums(tasks, checksum_file=checksum_file)
            self.assertEqual([x.checksum_algorithm for x in tasks], ["md5", "sha256"])

    def test_checksum_file_rejects_invalid_lines_and_missing_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            checksum_file = Path(tmp) / "checksums.txt"
            checksum_file.write_text("not a checksum\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "格式无效"):
                load_checksum_file(checksum_file)
            checksum_file.write_text("5d41402abc4b2a76b9719d911017c592  a.bin\n", encoding="utf-8")
            task = Task("https://example.com/b", str(Path(tmp) / "b.bin"))
            with self.assertRaisesRegex(ValueError, "找不到任务文件"):
                apply_checksums([task], checksum_file=checksum_file)

    def test_manifest_persists_checksum_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "tasks.json"
            task = Task("https://example.com/a.bin", str(Path(tmp) / "a.bin"), checksum_algorithm="sha256", checksum_expected="a" * 64)
            save_manifest(manifest, [task])
            restored = restore(manifest)
            self.assertEqual(restored[0].checksum_algorithm, "sha256")
            self.assertEqual(restored[0].checksum_expected, "a" * 64)
    def test_error_redacts_signed_url_parameters(self):
        message = _safe_error("failed https://example.com/a?access_token=secret&sign=signature")
        self.assertNotIn("secret", message)
        self.assertNotIn("signature", message)
        self.assertIn("[REDACTED]", message)

    def test_duplicate_output_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            tasks = [
                Task("https://example.com/a", str(Path(tmp) / "same.zip")),
                Task("https://example.com/b", str(Path(tmp) / "same.zip")),
            ]
            with self.assertRaisesRegex(ValueError, "同一目标文件"):
                validate_unique_outputs(tasks)

    def test_manifest_restore_rejects_corrupt_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "tasks.json"
            manifest.write_text("{broken", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "JSON 已损坏"):
                restore(manifest)

    def test_manifest_restore_validates_task_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "tasks.json"
            manifest.write_text(json.dumps([{"url": "file:///etc/passwd", "output": "x"}]), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "URL 无效"):
                restore(manifest)

    def test_manifest_write_is_readable_and_error_is_redacted(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "tasks.json"
            task = Task(
                "https://example.com/file?access_token=secret-value",
                str(Path(tmp) / "file.bin"),
                error="request failed access_token=secret-value",
            )
            save_manifest(manifest, [task])
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertIn("access_token=secret-value", payload[0]["url"])
            self.assertNotIn("secret-value", payload[0]["error"])
            self.assertIn("[REDACTED]", payload[0]["error"])

    def test_download_requests_identity_encoding_and_checks_length(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "file.bin"
            task = Task("https://example.com/file.bin", str(target))
            response = self.FakeResponse(
                headers={"Content-Length": "5", "Content-Encoding": "gzip"},
                chunks=[b"he", b"llo"],
            )
            with patch("fetchflow_cli.main.requests.get", return_value=response) as get:
                download(task, retries=0, timeout=5)
            self.assertEqual(task.status, "已完成")
            self.assertEqual(target.read_bytes(), b"hello")
            self.assertEqual(get.call_args.kwargs["headers"]["Accept-Encoding"], "identity")

    def test_resume_rejects_mismatched_content_range_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "file.bin"
            Path(str(target) + ".part").write_bytes(b"abc")
            task = Task("https://example.com/file.bin", str(target))
            response = self.FakeResponse(
                status_code=206,
                headers={"Content-Range": "bytes 2-5/6", "Content-Length": "4"},
                chunks=[b"defg"],
            )
            with patch("fetchflow_cli.main.requests.get", return_value=response):
                download(task, retries=0, timeout=5)
            self.assertEqual(task.status, "下载失败")
            self.assertFalse(target.exists())
            self.assertTrue(Path(str(target) + ".part").exists())

    def test_transient_connection_error_retries_and_completes(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "file.bin"
            task = Task("https://example.com/file.bin", str(target))
            response = self.FakeResponse(
                headers={"Content-Length": "5"},
                chunks=[b"hello"],
            )
            with patch(
                "fetchflow_cli.main.requests.get",
                side_effect=[requests.exceptions.ConnectionError("network down"), response],
            ) as get, patch("fetchflow_cli.main.time.sleep"):
                download(task, retries=0, timeout=5, retry_forever=True)
            self.assertEqual(get.call_count, 2)
            self.assertEqual(task.status, "已完成")
            self.assertEqual(target.read_bytes(), b"hello")

    def test_retry_after_header_controls_retry_wait(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "file.bin"
            task = Task("https://example.com/file.bin", str(target))
            throttled = self.FakeResponse(
                status_code=429,
                headers={"Retry-After": "7"},
            )
            success = self.FakeResponse(
                headers={"Content-Length": "5"},
                chunks=[b"hello"],
            )
            with patch(
                "fetchflow_cli.main.requests.get",
                side_effect=[throttled, success],
            ) as get, patch("fetchflow_cli.main.time.sleep") as sleep:
                download(task, retries=0, timeout=5, retry_forever=True)
            self.assertEqual(get.call_count, 2)
            sleep.assert_called_once_with(7.0)
            self.assertEqual(task.status, "已完成")
            self.assertEqual(target.read_bytes(), b"hello")

    def test_permanent_http_error_does_not_retry_forever(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "file.bin"
            task = Task("https://example.com/file.bin", str(target))
            response = self.FakeResponse(status_code=404)
            with patch("fetchflow_cli.main.requests.get", return_value=response) as get:
                download(task, retries=0, timeout=5, retry_forever=True)
            self.assertEqual(get.call_count, 1)
            self.assertEqual(task.status, "下载失败")
            self.assertFalse(target.exists())

    def test_server_ignoring_range_restarts_file_instead_of_appending(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "file.bin"
            Path(str(target) + ".part").write_bytes(b"old-partial")
            task = Task("https://example.com/file.bin", str(target))
            response = self.FakeResponse(
                status_code=200,
                headers={"Content-Length": "5"},
                chunks=[b"fresh"],
            )
            with patch("fetchflow_cli.main.requests.get", return_value=response):
                download(task, retries=0, timeout=5)
            self.assertEqual(task.status, "已完成")
            self.assertEqual(target.read_bytes(), b"fresh")



if __name__ == "__main__":
    unittest.main()
