import tempfile
import unittest
from pathlib import Path

from fetchflow_cli.main import parse_commands


class CurlParserTests(unittest.TestCase):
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

    def test_missing_url_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                parse_commands("curl -o file.zip", Path(tmp))


if __name__ == "__main__":
    unittest.main()
