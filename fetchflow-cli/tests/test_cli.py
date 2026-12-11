import tempfile
import unittest
from pathlib import Path

from fetchflow_cli.main import parse_commands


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
                'https://example.com/a.zip\\n'
                'curl.exe -L https://example.com/b.zip -o b.zip\\n'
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

    def test_missing_url_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                parse_commands("curl -o file.zip", Path(tmp))


if __name__ == "__main__":
    unittest.main()
