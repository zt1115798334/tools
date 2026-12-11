from __future__ import annotations
import argparse, hashlib, hmac, json, os, random, re, shlex, sys, time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from email.message import Message
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock
from urllib.parse import unquote, urlparse
import requests
from rich import box
from rich.console import Console
from rich.live import Live
from rich.table import Table

console = Console()
CHUNK = 256 * 1024

@dataclass
class Task:
    url: str
    output: str
    headers: dict[str, str] = field(default_factory=dict)
    checksum_algorithm: str = ""
    checksum_expected: str = ""
    task_id: int = 0
    priority: int = 0
    preflight_status: str = ""
    preflight_error: str = ""
    remote_filename: str = ""
    remote_size: int = 0
    content_type: str = ""
    supports_range: bool | None = None
    status: str = "等待中"
    downloaded: int = 0
    total: int = 0
    speed: float = 0.0
    speed_history: list[float] = field(default_factory=list)
    error: str = ""
    _sample_bytes: int = 0
    _sample_time: float = field(default_factory=time.monotonic)
    lock: Lock = field(default_factory=Lock, repr=False)

    @property
    def percent(self):
        return self.downloaded / self.total * 100 if self.total else 0.0
    @property
    def eta(self):
        if not self.speed or not self.total: return "—"
        sec = max(0, int((self.total-self.downloaded)/self.speed))
        return f"{sec//3600:02}:{sec%3600//60:02}:{sec%60:02}"
    def sample(self):
        now=time.monotonic()
        if now-self._sample_time >= .5:
            self.speed=max(0,self.downloaded-self._sample_bytes)/(now-self._sample_time)
            self.speed_history.append(self.speed)
            if len(self.speed_history) > 12:
                del self.speed_history[:-12]
            self._sample_bytes,self._sample_time=self.downloaded,now

def _default_output_name(url):
    name = unquote(Path(urlparse(url).path).name)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "download"


def _split_command_lines(text):
    """Join shell continuation lines while preserving separate commands."""
    lines = []
    buf = ""
    for raw in text.splitlines():
        s = raw.rstrip()
        if s.endswith("^") or s.endswith("\\"):
            buf += s[:-1] + " "
        else:
            lines.append(buf + s)
            buf = ""
    if buf:
        lines.append(buf)
    return lines


def _target_path(outdir, output):
    target = Path(output)
    return str(target if target.is_absolute() else Path(outdir) / target)


def _parse_aria2(args, outdir, original_line):
    """Parse common aria2c CLI syntax into FetchFlow HTTP tasks."""
    urls = []
    output = ""
    headers = {}
    value_options = {
        "-o": "output", "--out": "output",
        "-d": "dir", "--dir": "dir",
        "-H": "header", "--header": "header",
        "-U": "user-agent", "--user-agent": "user-agent",
        "--referer": "referer",
        "--http-user": "http-user", "--http-passwd": "http-passwd",
    }
    # aria2 options that affect its own scheduling/console, but are not
    # needed because FetchFlow manages concurrency and progress itself.
    ignored_value_options = {
        "-x", "--max-connection-per-server", "-s", "--split",
        "-k", "--min-split-size", "-j", "--max-concurrent-downloads",
        "--file-allocation", "--summary-interval", "--console-log-level",
        "--retry-wait", "--max-tries", "--timeout", "--connect-timeout",
        "--all-proxy", "--all-proxy-user", "--all-proxy-passwd",
        "--load-cookies", "--save-cookies", "--referer",
    }
    ignored_flags = {
        "-c", "--continue", "--enable-rpc", "--quiet", "-q",
        "--show-console-readout", "--allow-overwrite",
        "--auto-file-renaming", "--check-integrity", "--remote-time",
        "--no-conf", "--force-sequential",
    }

    i = 1
    while i < len(args):
        arg = args[i]
        if arg.startswith("--") and "=" in arg:
            key, value = arg.split("=", 1)
            if key in ("--out",):
                output = value
            elif key == "--header":
                k, sep, v = value.partition(":")
                if sep:
                    headers[k.strip()] = v.strip()
            elif key == "--user-agent":
                headers["User-Agent"] = value
            elif key == "--referer":
                headers["Referer"] = value
            elif key == "--http-user":
                headers["_aria2_http_user"] = value
            elif key == "--http-passwd":
                headers["_aria2_http_passwd"] = value
            # Other aria2 options are intentionally not translated.
        elif arg in value_options or arg in ignored_value_options:
            option = value_options.get(arg)
            i += 1
            if i >= len(args):
                raise ValueError(f"aria2 参数 {arg} 缺少值")
            value = args[i]
            if option == "output":
                output = value
            elif option == "header":
                k, sep, v = value.partition(":")
                if sep:
                    headers[k.strip()] = v.strip()
            elif option == "user-agent":
                headers["User-Agent"] = value
            elif option == "referer":
                headers["Referer"] = value
            elif option == "http-user":
                headers["_aria2_http_user"] = value
            elif option == "http-passwd":
                headers["_aria2_http_passwd"] = value
        elif arg in ignored_flags or (arg.startswith("-") and not arg.startswith("--")):
            pass
        elif arg.startswith("http://") or arg.startswith("https://"):
            urls.append(arg)
        elif arg.startswith("--"):
            # Unknown long options are rejected rather than accidentally
            # treating their values as download URLs.
            raise ValueError(f"暂不支持的 aria2 参数：{arg}")
        i += 1

    username = headers.pop("_aria2_http_user", None)
    password = headers.pop("_aria2_http_passwd", None)
    if username is not None or password is not None:
        import base64
        credentials = f"{username or ''}:{password or ''}"
        headers["Authorization"] = "Basic " + base64.b64encode(credentials.encode()).decode()

    if not urls:
        raise ValueError("aria2c 命令中未找到 HTTP(S) URL")
    if output and len(urls) > 1:
        raise ValueError("一条 aria2c 命令包含多个 URL 时不能共用 -o/--out；请拆成多条命令。")

    tasks = []
    for url in urls:
        filename = output or _default_output_name(url)
        tasks.append(Task(url, _target_path(outdir, filename), dict(headers)))
    return tasks


def _tokenize_command(line):
    """Tokenize shell-like commands while preserving Windows backslashes."""
    lexer = shlex.shlex(line, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    lexer.escape = ""
    return list(lexer)


def parse_commands(text, outdir):
    """Auto-detect HTTP(S), curl/curl.exe and aria2c; retain multiple URLs."""
    result = []
    for line in _split_command_lines(text):
        line = line.strip()
        if not line or line.upper() in ("END", "EXIT"):
            continue
        try:
            args = _tokenize_command(line)
        except ValueError as exc:
            raise ValueError(f"命令引号格式错误：{exc}") from exc
        if not args:
            continue

        command = Path(args[0]).name.lower()
        if len(args) == 1 and args[0].lower().startswith(("http://", "https://")):
            url = args[0]
            result.append(Task(url, _target_path(outdir, _default_output_name(url))))
            continue

        if command in ("aria2c", "aria2c.exe"):
            result.extend(_parse_aria2(args, outdir, line))
            continue
        if command not in ("curl", "curl.exe"):
            raise ValueError("无法识别输入类型，请输入 HTTP(S) 链接、curl/curl.exe 或 aria2c 命令：" + line[:100])

        urls = []
        output = ""
        remote_name = False
        headers = {}
        value_options = {
            "-o": "output", "--output": "output",
            "-H": "header", "--header": "header",
            "-A": "user-agent", "--user-agent": "user-agent",
            "-e": "referer", "--referer": "referer",
            "-b": "cookie", "--cookie": "cookie",
            "-u": "user", "--user": "user",
            "--url": "url",
            "-C": "continue", "--continue-at": "continue",
            "-x": "proxy", "--proxy": "proxy",
            "--connect-timeout": "connect-timeout", "--max-time": "max-time",
            "--retry": "retry", "--retry-delay": "retry-delay",
        }
        ignored_flags = {
            "-L", "--location", "--location-trusted", "-f", "--fail",
            "-s", "--silent", "-S", "--show-error", "-v", "--verbose",
            "-k", "--insecure", "-g", "--globoff", "--compressed",
            "--http1.1", "--http2", "--http2-prior-knowledge",
            "-J", "--remote-header-name", "--create-dirs",
        }
        i = 1
        while i < len(args):
            arg = args[i]
            if arg in ("-O", "--remote-name"):
                remote_name = True
            elif arg in value_options:
                option = value_options[arg]
                i += 1
                if i >= len(args):
                    raise ValueError(f"curl 参数 {arg} 缺少值")
                value = args[i]
                if option == "output":
                    output = value
                elif option == "header":
                    key, sep, val = value.partition(":")
                    if sep:
                        headers[key.strip()] = val.strip()
                elif option == "user-agent":
                    headers["User-Agent"] = value
                elif option == "referer":
                    headers["Referer"] = value
                elif option == "cookie":
                    headers["Cookie"] = value
                elif option == "user":
                    import base64
                    headers["Authorization"] = "Basic " + base64.b64encode(value.encode()).decode()
                elif option == "url":
                    urls.append(value)
                elif option == "proxy":
                    raise ValueError("当前版本尚不支持 curl 代理参数 -x/--proxy；为避免静默忽略，请移除该参数")
                # FetchFlow owns timeout/retry/resume policy; curl equivalents are consumed.
            elif arg.startswith("--output="):
                output = arg.split("=", 1)[1]
            elif arg.startswith("--url="):
                urls.append(arg.split("=", 1)[1])
            elif arg.startswith("--proxy="):
                raise ValueError("当前版本尚不支持 curl --proxy；为避免静默忽略，请移除该参数")
            elif arg.startswith(("http://", "https://")):
                urls.append(arg)
            elif arg in ignored_flags or arg.startswith("-"):
                # Common curl flags that do not change the HTTP request are accepted.
                # Unknown options are rejected instead of silently changing semantics.
                if arg not in ignored_flags and not re.fullmatch(r"-[0-9A-Za-z]+", arg):
                    raise ValueError(f"无法识别的 curl 参数：{arg}")
                if arg not in ignored_flags and arg not in ("-C",):
                    raise ValueError(f"暂不支持的 curl 参数：{arg}")
            i += 1

        if not urls:
            raise ValueError("curl 命令中未找到 URL")
        if output and len(urls) > 1:
            raise ValueError("一条 curl 命令包含多个 URL 时不能共用 -o/--output；请拆成多条命令。")
        if output and remote_name:
            raise ValueError("curl -O/--remote-name 不能与 -o/--output 同时使用")
        for url in urls:
            filename = output or _default_output_name(url)
            result.append(Task(url, _target_path(outdir, filename), dict(headers)))
    return result

def _safe_error(message):
    # Requests exceptions may include signed URLs; never persist their secrets.
    return re.sub(
        r"(?i)(access_token|refresh_token|token|sign|signature|password|passwd|secret|key)=([^&\s]+)",
        r"\1=[REDACTED]",
        str(message),
    )


def _is_retryable_error(exc):
    """Return True for transient network/server failures, False for permanent errors."""
    if isinstance(exc, requests.exceptions.HTTPError):
        response = exc.response
        return response is not None and (
            response.status_code in (408, 425, 429) or 500 <= response.status_code <= 599
        )
    return isinstance(exc, (
        requests.exceptions.Timeout,
        requests.exceptions.ConnectionError,
        requests.exceptions.ChunkedEncodingError,
        requests.exceptions.ContentDecodingError,
    ))


def _retry_delay(exc, attempt):
    """Honor Retry-After for HTTP throttling; otherwise use jittered exponential backoff."""
    response = getattr(exc, "response", None)
    if response is not None:
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return min(max(float(retry_after), 0.0), 300.0)
            except (TypeError, ValueError):
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=timezone.utc)
                    seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()
                    return min(max(seconds, 0.0), 300.0)
                except (TypeError, ValueError, OverflowError):
                    pass

    base = min(2 ** min(attempt - 1, 6), 60)
    return base + random.uniform(0.0, min(base * 0.2, 5.0))


def _checksum_error(algorithm, expected, actual):
    return "{} 校验失败：期望 {}，实际 {}".format(algorithm.upper(), expected, actual)

def _calculate_checksum(path, algorithm):
    digest = hashlib.new(algorithm)
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()

def _verify_checksum(path, algorithm, expected):
    if not algorithm:
        return True, ""
    actual = _calculate_checksum(path, algorithm)
    if hmac.compare_digest(actual.lower(), expected.lower()):
        return True, actual
    return False, _checksum_error(algorithm, expected, actual)

def load_checksum_file(path):
    """Read md5sum/sha256sum-compatible checksum lines."""
    checksums = {}
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError) as exc:
        raise ValueError("无法读取校验文件：{}".format(exc)) from exc
    for number, line in enumerate(lines, start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or not re.fullmatch(r"([0-9a-fA-F]{32}|[0-9a-fA-F]{64})", parts[0]):
            raise ValueError("校验文件第 {} 行格式无效，应为 MD5/SHA256 摘要和文件名".format(number))
        digest, filename = parts
        filename = filename.lstrip("*").replace(chr(92), "/").rsplit("/", 1)[-1]
        algorithm = "md5" if len(digest) == 32 else "sha256"
        if filename in checksums:
            raise ValueError("校验文件中存在重复文件名：{}".format(filename))
        checksums[filename] = (algorithm, digest.lower())
    if not checksums:
        raise ValueError("校验文件中没有有效的 MD5/SHA256 记录")
    return checksums

def apply_checksums(tasks, checksum_file=None, algorithm=None, expected=None):
    if checksum_file:
        checksums = load_checksum_file(checksum_file)
        for task in tasks:
            filename = Path(task.output).name
            if filename not in checksums:
                raise ValueError("校验文件中找不到任务文件：{}".format(filename))
            task.checksum_algorithm, task.checksum_expected = checksums[filename]
    elif algorithm and expected:
        if len(tasks) != 1:
            raise ValueError("--md5/--sha256 直接校验值一次只能用于一个下载任务；批量任务请使用 --checksum-file")
        tasks[0].checksum_algorithm = algorithm
        tasks[0].checksum_expected = expected.lower()



def _content_disposition_filename(value):
    if not value:
        return ""
    message = Message()
    message["content-disposition"] = value
    filename = message.get_filename() or ""
    return Path(unquote(filename)).name


def _record_preflight_response(task, response):
    headers = response.headers
    content_range = headers.get("Content-Range", "")
    match = re.fullmatch(r"bytes \d+-\d+/(\d+)", content_range.strip())
    content_length = headers.get("Content-Length", "")
    if match:
        task.remote_size = int(match.group(1))
    elif content_length.isdigit():
        task.remote_size = int(content_length)
    task.remote_filename = _content_disposition_filename(
        headers.get("Content-Disposition", "")
    ) or task.remote_filename
    task.content_type = headers.get("Content-Type", "").split(";", 1)[0].strip()
    accept_ranges = headers.get("Accept-Ranges", "").lower()
    if accept_ranges == "bytes":
        task.supports_range = True
    elif accept_ranges == "none":
        task.supports_range = False


def preflight(task, timeout=30):
    """Inspect a URL without downloading its body; transient failures remain eligible."""
    task.preflight_status = "预检中"
    task.status = "预检中"
    headers = dict(task.headers)
    headers["Accept-Encoding"] = "identity"
    response = None
    try:
        try:
            response = requests.head(
                task.url, headers=headers, timeout=timeout, allow_redirects=True
            )
            if response.status_code not in (405, 501, 403, 404):
                response.raise_for_status()
                _record_preflight_response(task, response)
                task.preflight_status = "预检通过"
                task.status = "预检通过"
                return True
        except requests.exceptions.RequestException:
            pass
        finally:
            if response is not None:
                response.close()
                response = None

        probe_headers = dict(headers)
        probe_headers["Range"] = "bytes=0-0"
        response = requests.get(
            task.url, headers=probe_headers, stream=True, timeout=timeout,
            allow_redirects=True,
        )
        if response.status_code >= 400:
            response.raise_for_status()
        if response.status_code == 206:
            task.supports_range = True
        elif response.status_code == 200:
            task.supports_range = False
        _record_preflight_response(task, response)
        task.preflight_status = "预检通过"
        task.status = "预检通过"
        return True
    except requests.exceptions.HTTPError as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (403, 404):
            task.preflight_status = "预检失败"
            task.status = "预检失败"
            task.preflight_error = "HTTP {}：服务器拒绝访问或资源不存在；链接可能过期或需要授权".format(status)
            task.error = task.preflight_error
            return False
        task.preflight_status = "预检未知（继续下载）"
        task.status = "预检未知（继续下载）"
        task.preflight_error = _safe_error(exc)
        return True
    except requests.exceptions.RequestException as exc:
        task.preflight_status = "预检未知（继续下载）"
        task.status = "预检未知（继续下载）"
        task.preflight_error = _safe_error(exc)
        return True
    finally:
        if response is not None:
            response.close()


def preflight_tasks(tasks, jobs=5, timeout=30):
    """Run bounded parallel preflight checks."""
    with ThreadPoolExecutor(max_workers=min(max(1, jobs), 8)) as pool:
        allowed = list(pool.map(lambda task: preflight(task, timeout), tasks))
    return [task for task, ok in zip(tasks, allowed) if ok]

def download(task, retries, timeout, stop_event=None, retry_forever=True):
    target = Path(task.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = Path(str(target) + ".part")
    if target.exists():
        task.downloaded = task.total = target.stat().st_size
        if task.checksum_algorithm:
            valid, detail = _verify_checksum(target, task.checksum_algorithm, task.checksum_expected)
            if not valid:
                task.status = "校验失败"
                task.error = detail
                return
            task.status = "已跳过（校验通过）"
        else:
            task.status = "已跳过"
        return

    attempt = 0
    while True:
        try:
            if stop_event and stop_event.is_set():
                task.status = "已取消"
                return
            task.status = "下载中" if attempt == 0 else "恢复下载中"
            offset = part.stat().st_size if part.exists() else 0
            headers = dict(task.headers)
            headers["Accept-Encoding"] = "identity"
            if offset:
                headers["Range"] = "bytes={}-".format(offset)
            else:
                headers.pop("Range", None)

            with requests.get(task.url, headers=headers, stream=True, timeout=timeout, allow_redirects=True) as resp:
                if offset and resp.status_code == 416:
                    match = re.fullmatch(r"bytes \*/(\d+)", resp.headers.get("Content-Range", "").strip())
                    if match and int(match.group(1)) == offset:
                        valid, detail = _verify_checksum(part, task.checksum_algorithm, task.checksum_expected)
                        if not valid:
                            task.status = "校验失败"
                            task.error = detail
                            task.downloaded = task.total = offset
                            task.speed = 0
                            return
                        os.replace(part, target)
                        task.status = "已完成"
                        task.downloaded = task.total = offset
                        task.speed = 0
                        task.error = ""
                        return
                    part.unlink(missing_ok=True)
                    task.downloaded = 0
                    task.total = 0
                    continue

                if resp.status_code in (408, 425, 429) or 500 <= resp.status_code <= 599:
                    resp.raise_for_status()
                    raise requests.exceptions.HTTPError(
                        "HTTP {}".format(resp.status_code), response=resp
                    )
                resp.raise_for_status()
                append = resp.status_code == 206
                expected_end = None
                expected_total = 0

                if append:
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", resp.headers.get("Content-Range", "").strip())
                    if not match:
                        raise IOError("服务器未提供有效的 Content-Range")
                    range_start, range_end, expected_total = map(int, match.groups())
                    if range_start != offset:
                        raise IOError("服务器续传起始位置错误：期望 {}，实际 {}".format(offset, range_start))
                    if range_end < range_start or range_end >= expected_total:
                        raise IOError("服务器 Content-Range 范围无效")
                    expected_end = range_end
                    content_length = resp.headers.get("Content-Length")
                    if content_length and int(content_length) != range_end - range_start + 1:
                        raise IOError("Content-Length 与 Content-Range 不一致")
                elif resp.status_code == 200:
                    offset = 0
                    content_length = resp.headers.get("Content-Length")
                    expected_total = int(content_length) if content_length else 0
                else:
                    raise IOError("不支持的 HTTP 响应状态：{}".format(resp.status_code))

                task.downloaded = offset
                task.total = expected_total
                with part.open("ab" if append else "wb") as file:
                    for chunk in resp.iter_content(CHUNK):
                        if stop_event and stop_event.is_set():
                            task.status = "已中断"
                            return
                        if chunk:
                            file.write(chunk)
                            task.downloaded += len(chunk)
                            task.sample()

                actual = part.stat().st_size
                if expected_end is not None and actual != expected_end + 1:
                    raise requests.exceptions.ChunkedEncodingError(
                        "续传区间长度不完整：本地 {} 字节，区间结束位置 {}".format(actual, expected_end)
                    )
                if expected_total and actual != expected_total:
                    if append and expected_end is not None and actual == expected_end + 1:
                        raise requests.exceptions.ChunkedEncodingError(
                            "服务器仅返回部分内容：已接收 {}/{} 字节".format(actual, expected_total)
                        )
                    raise requests.exceptions.ChunkedEncodingError(
                        "长度校验失败：{}/{}".format(actual, expected_total)
                    )

                valid, detail = _verify_checksum(part, task.checksum_algorithm, task.checksum_expected)
                if not valid:
                    task.status = "校验失败"
                    task.error = detail
                    task.downloaded = task.total = actual
                    task.speed = 0
                    return
                os.replace(part, target)
                task.downloaded = task.total = actual
                task.status = "已完成"
                task.speed = 0
                task.error = ""
                return
        except Exception as exc:
            task.error = _safe_error(exc)
            retryable = _is_retryable_error(exc)
            if not retryable:
                task.status = "下载失败"
                task.speed = 0
                return
            attempt += 1
            if not retry_forever and attempt > retries:
                task.status = "下载失败"
                task.speed = 0
                return

            delay = _retry_delay(exc, attempt)
            task.status = "网络异常，约{}秒后续传（第{}次）".format(int(delay + 0.999), attempt)
            task.speed = 0
            if stop_event and stop_event.wait(delay):
                task.status = "已中断"
                return
            if not stop_event:
                time.sleep(delay)

def size(n):
    x=float(n)
    for u in ("B","KB","MB","GB","TB"):
        if x<1024 or u=="TB": return f"{x:.1f}{u}" if u!="B" else f"{int(x)}B"
        x/=1024

def progress_bar(task, width=20):
    if not task.total:
        return "[yellow]{} · 总量未知[/yellow]".format(size(task.downloaded)) if task.downloaded else "[dim]等待响应…[/dim]"
    ratio = min(max(task.downloaded / task.total, 0.0), 1.0)
    filled = min(width, int(ratio * width))
    color = "green" if task.status in ("已完成", "已跳过") else "cyan"
    return "[{}]{}[/]{} [bold {}]{:5.1f}%[/]".format(color, "█" * filled, "░" * (width - filled), color, ratio * 100)


def speed_graph(task, width=12):
    """Render a compact sparkline from the latest speed samples."""
    samples = task.speed_history[-width:]
    if not samples:
        return "[dim]—[/dim]"
    glyphs = "▁▂▃▄▅▆▇█"
    peak = max(samples)
    if peak <= 0:
        return "[dim]" + glyphs[0] * len(samples) + "[/dim]"
    points = "".join(glyphs[min(7, int(value / peak * 7))] for value in samples)
    return "[cyan]" + points + "[/cyan]"


def overall_progress(tasks):
    known = [task for task in tasks if task.total > 0]
    if not known:
        return None
    total = sum(task.total for task in known)
    downloaded = sum(min(task.downloaded, task.total) for task in known)
    return downloaded / total * 100 if total else 0.0


def table(tasks, jobs):
    t=Table(title="FetchFlow CLI · 多线程下载",box=box.ROUNDED,expand=True)
    for name,kw in [("ID",{"justify":"right"}),("优先级",{"justify":"right"}),("文件",{"ratio":3}),("状态",{}),("下载进度",{"ratio":3,"min_width":28}),("已下载 / 总量",{"justify":"right"}),("速度趋势",{"justify":"center","min_width":8}),("速度",{"justify":"right"}),("ETA",{"justify":"right"})]: t.add_column(name,**kw)
    for x in tasks:
        t.add_row(str(x.task_id),str(x.priority),Path(x.output).name,x.status,progress_bar(x),f"{size(x.downloaded)} / {size(x.total) if x.total else '未知'}",speed_graph(x),f"{size(int(x.speed))}/s" if x.speed else "—",x.eta)
    overall = overall_progress(tasks)
    overall_label = " · 已知大小任务整体进度 {:.1f}%".format(overall) if overall is not None else ""
    t.caption=f"任务 {len(tasks)} 项 · 并发 {jobs} · 总速度 {size(int(sum(x.speed for x in tasks)))}/s{overall_label}"
    return t

def save_manifest(path, tasks):
    assign_task_ids(tasks)
    data = [
        {"id": task.task_id, "priority": task.priority, "url": task.url, "output": task.output, "headers": task.headers, "checksum_algorithm": task.checksum_algorithm, "checksum_expected": task.checksum_expected, "error": _safe_error(task.error)}
        for task in tasks
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def restore(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("任务清单无法读取或 JSON 已损坏：{}".format(exc)) from exc
    if not isinstance(data, list):
        raise ValueError("任务清单格式错误：根节点必须是任务数组")

    tasks = []
    for index, item in enumerate(data, start=1):
        if not isinstance(item, dict):
            raise ValueError("任务清单第 {} 项不是对象".format(index))
        url, output = item.get("url"), item.get("output")
        headers = item.get("headers", {})
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise ValueError("任务清单第 {} 项 URL 无效".format(index))
        if not isinstance(output, str) or not output.strip():
            raise ValueError("任务清单第 {} 项输出路径无效".format(index))
        if not isinstance(headers, dict) or not all(
            isinstance(key, str) and isinstance(value, str) for key, value in headers.items()
        ):
            raise ValueError("任务清单第 {} 项请求头格式无效".format(index))

        checksum_algorithm = item.get("checksum_algorithm", "")
        checksum_expected = item.get("checksum_expected", "")
        if checksum_algorithm not in ("", "md5", "sha256"):
            raise ValueError("任务清单第 {} 项校验算法无效".format(index))
        if checksum_algorithm:
            digest_length = 32 if checksum_algorithm == "md5" else 64
            if not isinstance(checksum_expected, str) or len(checksum_expected) != digest_length or not re.fullmatch(r"[0-9a-fA-F]+", checksum_expected):
                raise ValueError("任务清单第 {} 项校验摘要无效".format(index))
        elif checksum_expected:
            raise ValueError("任务清单第 {} 项缺少校验算法".format(index))
        task_id = item.get("id", index)
        priority = item.get("priority", 0)
        if not isinstance(task_id, int) or isinstance(task_id, bool) or task_id < 1:
            raise ValueError("任务清单第 {} 项任务 ID 无效".format(index))
        if not isinstance(priority, int) or isinstance(priority, bool) or not -1000 <= priority <= 1000:
            raise ValueError("任务清单第 {} 项优先级无效（范围 -1000 至 1000）".format(index))
        task = Task(url, output, headers, checksum_algorithm=checksum_algorithm, checksum_expected=checksum_expected, task_id=task_id, priority=priority, error=_safe_error(item.get("error", "")))
        target = Path(task.output)
        part = Path(task.output + ".part")
        if target.exists():
            task.status = "已跳过"
            task.downloaded = task.total = target.stat().st_size
        elif part.exists():
            task.downloaded = part.stat().st_size
        tasks.append(task)
    return tasks


def validate_unique_outputs(tasks):
    seen = {}
    for task in tasks:
        normalized = os.path.normcase(str(Path(task.output).expanduser().resolve()))
        if normalized in seen:
            raise ValueError(
                "检测到多个任务指向同一目标文件，已阻止启动以避免覆盖：{}（任务 {} 与当前任务）".format(
                    task.output, seen[normalized]
                )
            )
        seen[normalized] = len(seen) + 1



def assign_task_ids(tasks):
    """Assign stable positive IDs while preserving existing unique IDs."""
    used = set()
    next_id = max((task.task_id for task in tasks if task.task_id > 0), default=0) + 1
    for task in tasks:
        if task.task_id < 1 or task.task_id in used:
            while next_id in used:
                next_id += 1
            task.task_id = next_id
            next_id += 1
        used.add(task.task_id)
    return tasks


def get_task(tasks, task_id):
    for task in tasks:
        if task.task_id == task_id:
            return task
    raise ValueError("找不到任务 ID：{}".format(task_id))


def remove_task(tasks, task_id):
    task = get_task(tasks, task_id)
    tasks.remove(task)
    return task


def set_task_priority(tasks, assignment):
    try:
        raw_id, raw_priority = assignment.split("=", 1)
        task_id, priority = int(raw_id), int(raw_priority)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("优先级格式应为 ID=优先级，例如 --priority 3=10") from exc
    if not -1000 <= priority <= 1000:
        raise ValueError("优先级范围为 -1000 至 1000")
    task = get_task(tasks, task_id)
    task.priority = priority
    return task


def ordered_tasks(tasks):
    """Higher priority runs first; task ID keeps ordering deterministic."""
    return sorted(tasks, key=lambda task: (-task.priority, task.task_id))


def task_exit_code(tasks):
    if any(task.status in ("下载失败", "校验失败", "预检失败") or task.preflight_status == "预检失败" for task in tasks):
        return 1
    if any(task.status in ("已中断", "已取消") for task in tasks):
        return 130
    return 0


def task_list_table(tasks):
    view = Table(title="FetchFlow · 任务清单", box=box.ROUNDED)
    view.add_column("ID", justify="right")
    view.add_column("优先级", justify="right")
    view.add_column("文件")
    view.add_column("状态")
    view.add_column("已下载")
    view.add_column("错误")
    for task in tasks:
        view.add_row(str(task.task_id), str(task.priority), Path(task.output).name,
                     task.status, size(task.downloaded), task.error or "—")
    return view

\ndef run(tasks, jobs, retries, timeout, retry_forever=True):
    stop_event = Event()
    pool = ThreadPoolExecutor(max_workers=jobs)
    eligible = ordered_tasks([task for task in tasks if task.preflight_status != "预检失败"])
    futures = [pool.submit(download, task, retries, timeout, stop_event, retry_forever) for task in eligible]
    try:
        with Live(table(tasks, jobs), console=console, refresh_per_second=4) as live:
            while any(not future.done() for future in futures):
                time.sleep(0.25)
                live.update(table(tasks, jobs))
    except KeyboardInterrupt:
        stop_event.set()
        for future in futures:
            future.cancel()
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        for task, future in zip(eligible, futures):
            if future.cancelled() and task.status == "等待中":
                task.status = "已取消"
    console.print(
        "\n完成 {} · 跳过 {} · 失败 {} · 中断/取消 {}".format(
            sum(task.status == "已完成" for task in tasks),
            sum(task.status == "已跳过" for task in tasks),
            sum(task.status in ("下载失败", "校验失败", "预检失败") or task.preflight_status == "预检失败" for task in tasks),
            sum(task.status in ("已中断", "已取消") for task in tasks),
        )
    )

def main():
    ap = argparse.ArgumentParser(
        description="FetchFlow CLI 2.2.2 - 任务队列管理与下载链接预检的批量命令行下载器"
    )
    ap.add_argument("-o", "--output-dir", default=None, help="下载目录；不指定时启动后手动输入")
    ap.add_argument("-j", "--jobs", type=int, default=5)
    ap.add_argument("-r", "--retries", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=30)
    retry_group = ap.add_mutually_exclusive_group()
    retry_group.add_argument("--retry-forever", dest="retry_forever", action="store_true", default=True, help="临时网络故障时持续重试，默认开启")
    retry_group.add_argument("--no-retry-forever", dest="retry_forever", action="store_false", help="达到 -r 重试次数后停止")
    checksum_group = ap.add_mutually_exclusive_group()
    checksum_group.add_argument("--sha256", help="单个下载任务的预期 SHA256 摘要")
    checksum_group.add_argument("--md5", help="单个下载任务的预期 MD5 摘要")
    checksum_group.add_argument("--checksum-file", help="标准 md5sum/sha256sum 格式校验文件，支持批量任务")
    ap.add_argument("--manifest", default=".fetchflow-tasks.json")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--list-tasks", action="store_true", help="显示任务清单中的任务及 ID")
    ap.add_argument("--remove-task", type=int, metavar="ID", help="从任务清单移除指定任务")
    ap.add_argument("--retry-task", type=int, metavar="ID", help="仅重试任务清单中的指定任务")
    ap.add_argument("--priority", action="append", default=[], metavar="ID=VALUE", help="设置任务优先级，范围 -1000 至 1000，可重复指定")
    ap.add_argument("--no-preflight", action="store_true", help="跳过下载前链接预检，直接进入下载")
    ap.add_argument("--version", action="version", version="FetchFlow CLI 2.2.2")
    a = ap.parse_args()

    if not 1 <= a.jobs <= 64 or a.retries < 0 or a.timeout <= 0:
        ap.error("jobs 范围 1-64，retries 不得为负，timeout 必须大于 0")

    manifest = Path(a.manifest).expanduser().resolve()

    management_mode = a.list_tasks or a.remove_task is not None or a.retry_task is not None or bool(a.priority)
    if management_mode:
        if a.resume or a.sha256 or a.md5 or a.checksum_file:
            ap.error("任务管理参数不能与 --resume 或摘要校验参数组合使用")
        if not manifest.exists():
            console.print("[red]任务清单不存在：{}[/red]".format(manifest))
            return 2
        try:
            managed_tasks = assign_task_ids(restore(manifest))
            if a.remove_task is not None and a.retry_task is not None:
                raise ValueError("--remove-task 与 --retry-task 不能同时使用")
            if a.list_tasks and (a.remove_task is not None or a.retry_task is not None):
                raise ValueError("--list-tasks 不能与 --remove-task / --retry-task 同时使用")
            for assignment in a.priority:
                set_task_priority(managed_tasks, assignment)
            if a.remove_task is not None:
                removed = remove_task(managed_tasks, a.remove_task)
                save_manifest(manifest, managed_tasks)
                console.print("[green]已移除任务 #{}：{}[/green]".format(removed.task_id, Path(removed.output).name))
                return 0
            if a.list_tasks:
                if a.priority:
                    save_manifest(manifest, managed_tasks)
                console.print(task_list_table(managed_tasks))
                return 0
            if a.retry_task is not None:
                selected = get_task(managed_tasks, a.retry_task)
                selected.status = "等待中"
                selected.error = ""
                selected.speed = 0
                selected.speed_history.clear()
                part = Path(selected.output + ".part")
                selected.downloaded = part.stat().st_size if part.exists() else 0
                if not a.no_preflight and not preflight(selected, a.timeout):
                    console.print("[red]任务预检失败：{}[/red]".format(selected.preflight_error))
                    save_manifest(manifest, managed_tasks)
                    return 1
                run([selected], 1, a.retries, a.timeout, a.retry_forever)
                save_manifest(manifest, managed_tasks)
                return task_exit_code([selected])
            if a.priority:
                save_manifest(manifest, managed_tasks)
                console.print("[green]已更新任务优先级。[/green]")
                console.print(task_list_table(managed_tasks))
                return 0
        except ValueError as exc:
            console.print("[red]任务管理失败：{}[/red]".format(exc))
            return 2

    if a.resume:
        if not manifest.exists():
            ap.error(f"任务清单不存在：{manifest}")
        try:
            tasks = assign_task_ids(restore(manifest))
        except ValueError as exc:
            ap.error(str(exc))
        console.print(f"[cyan]恢复 {len(tasks)} 个任务[/cyan]")
    else:
        console.print("[bold cyan]FetchFlow CLI 2.2.2[/bold cyan]")
        if a.output_dir is None:
            while True:
                try:
                    output_input = console.input("[cyan]请输入下载保存目录：[/cyan]").strip()
                except (EOFError, KeyboardInterrupt):
                    console.print("\n[yellow]已取消输入，未启动下载。[/yellow]")
                    return 130
                output_input = output_input.strip('"').strip("\'").strip()
                if not output_input:
                    console.print("[yellow]下载目录不能为空，请重新输入。[/yellow]")
                    continue
                try:
                    out = Path(output_input).expanduser().resolve()
                    out.mkdir(parents=True, exist_ok=True)
                    break
                except OSError as exc:
                    console.print(f"[red]无法创建下载目录：{exc}[/red]")
        else:
            out = Path(a.output_dir).expanduser().resolve()
            try:
                out.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                console.print(f"[bold red]无法创建下载目录：{exc}[/bold red]")
                return 2
        console.print(f"[green]下载目录已设置：[/green][bold]{out}[/bold]")
        console.print("直接粘贴下载 URL，或粘贴完整 curl / curl.exe 命令。")
        console.print("支持连续粘贴多条命令；空行不会结束输入。")
        console.print("输入 [bold green]END[/bold green] 开始下载，输入 [bold red]EXIT[/bold red] 取消。")
        console.print(f"下载目录：[dim]{out}[/dim]\n")

        # Print the input instruction only once. Repainting a Rich prompt for
        # every line makes Windows Terminal multi-line paste look like a wall
        # of duplicated prompts, even though stdin is still receiving lines.
        console.print("[bold green]请在下一行开始粘贴任务；支持一次粘贴多行。[/bold green]")
        console.print("粘贴完成后，另起一行输入 END 并回车开始下载；输入 EXIT 取消。")
        lines = []
        while True:
            try:
                line = input()
            except (EOFError, KeyboardInterrupt):
                console.print("\n[yellow]已取消输入，未启动下载。[/yellow]")
                return 130
            command = line.strip()
            if command.upper() == "END":
                break
            if command.upper() == "EXIT":
                console.print("[yellow]已取消任务。[/yellow]")
                return 130
            lines.append(line)

        try:
            tasks = parse_commands("\n".join(lines), out)
        except ValueError as exc:
            console.print(f"[bold red]输入解析失败：{exc}[/bold red]")
            console.print("[dim]请检查 URL 或 curl 命令格式，然后重新启动程序。[/dim]")
            return 2

    if not tasks:
        console.print("[yellow]没有识别到下载任务。[/yellow]")
        return 2
    assign_task_ids(tasks)

    try:
        if a.sha256:
            if not re.fullmatch(r"[0-9a-fA-F]{64}", a.sha256):
                raise ValueError("--sha256 必须是 64 位十六进制摘要")
            apply_checksums(tasks, algorithm="sha256", expected=a.sha256)
        elif a.md5:
            if not re.fullmatch(r"[0-9a-fA-F]{32}", a.md5):
                raise ValueError("--md5 必须是 32 位十六进制摘要")
            apply_checksums(tasks, algorithm="md5", expected=a.md5)
        elif a.checksum_file:
            apply_checksums(tasks, checksum_file=a.checksum_file)
        validate_unique_outputs(tasks)
    except ValueError as exc:
        console.print(f"[bold red]任务检查失败：{exc}[/bold red]")
        return 2

    console.print(f"[bold green]已识别 {len(tasks)} 个下载任务[/bold green]")
    if not a.no_preflight:
        console.print("[cyan]正在进行下载链接预检（HEAD / 单字节 Range 探测）...[/cyan]")
        preflight_tasks(tasks, a.jobs, a.timeout)
        for task in tasks:
            if task.preflight_status == "预检失败":
                console.print("[red]预检失败：{} · {}[/red]".format(Path(task.output).name, task.preflight_error))
            elif task.preflight_status == "预检未知（继续下载）":
                console.print("[yellow]预检信息暂不可用，仍尝试下载：{}[/yellow]".format(Path(task.output).name))
            else:
                details = []
                if task.remote_size:
                    details.append(size(task.remote_size))
                if task.remote_filename:
                    details.append("远端文件名：" + task.remote_filename)
                if task.supports_range is not None:
                    details.append("支持 Range" if task.supports_range else "不支持 Range")
                if task.content_type:
                    details.append(task.content_type)
                console.print("[green]预检通过：{}{}[/green]".format(Path(task.output).name, " · " + " · ".join(details) if details else ""))
    else:
        for task in tasks:
            task.preflight_status = "预检跳过"
    retry_label = "开启" if a.retry_forever else "关闭"
    console.print(f"并发数：{a.jobs} · 连续重试上限：{a.retries}（持续恢复：{retry_label}）\n")
    interrupted = False
    try:
        run(tasks, a.jobs, a.retries, a.timeout, a.retry_forever)
    except KeyboardInterrupt:
        interrupted = True
        console.print("\n[yellow]收到中断信号；已写入的 .part 文件会保留，可使用 --resume 恢复。[/yellow]")
    finally:
        save_manifest(manifest, tasks)
        console.print(f"[dim]任务清单：{manifest}[/dim]")
    return 130 if interrupted else task_exit_code(tasks)


if __name__ == "__main__":
    raise SystemExit(main())
