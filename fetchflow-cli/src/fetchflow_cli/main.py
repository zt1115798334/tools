from __future__ import annotations
import argparse, json, os, re, shlex, time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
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
    status: str = "等待中"
    downloaded: int = 0
    total: int = 0
    speed: float = 0.0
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
            self._sample_bytes,self._sample_time=self.downloaded,now

def _default_output_name(url):
    name = unquote(Path(urlparse(url).path).name)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "download"


def parse_commands(text, outdir):
    """Parse pasted curl commands and standalone HTTP(S) URLs."""
    result = []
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

    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.upper() == "END":
            break

        # A standalone URL is a valid task; infer its filename from the URL path.
        try:
            direct_args = shlex.split(line, posix=True)
        except ValueError as exc:
            raise ValueError(f"命令引号格式错误：{exc}") from exc
        if len(direct_args) == 1 and direct_args[0].lower().startswith(("http://", "https://")):
            url = direct_args[0]
            output = _default_output_name(url)
            target = Path(output)
            target = target if target.is_absolute() else Path(outdir) / target
            result.append(Task(url, str(target)))
            continue

        try:
            args = shlex.split(line, posix=True)
        except ValueError as exc:
            raise ValueError(f"curl 命令引号格式错误：{exc}") from exc
        if not args or Path(args[0]).name.lower() not in ("curl", "curl.exe"):
            raise ValueError("请输入完整的 HTTP(S) URL 或 curl / curl.exe 命令：" + line[:100])

        url = ""
        output = ""
        headers = {}
        i = 1
        value_options = ("-o", "--output", "-H", "--header", "-A", "--user-agent",
                         "-e", "--referer", "-b", "--cookie", "-u", "--user", "--url")
        while i < len(args):
            arg = args[i]
            if arg in value_options:
                i += 1
                if i >= len(args):
                    raise ValueError(f"参数 {arg} 缺少值")
                value = args[i]
                if arg in ("-o", "--output"):
                    output = value
                elif arg in ("-H", "--header"):
                    key, sep, val = value.partition(":")
                    if sep:
                        headers[key.strip()] = val.strip()
                elif arg in ("-A", "--user-agent"):
                    headers["User-Agent"] = value
                elif arg in ("-e", "--referer"):
                    headers["Referer"] = value
                elif arg in ("-b", "--cookie"):
                    headers["Cookie"] = value
                elif arg in ("-u", "--user"):
                    import base64
                    headers["Authorization"] = "Basic " + base64.b64encode(value.encode()).decode()
                elif arg == "--url":
                    url = value
            elif arg.startswith("--output="):
                output = arg.split("=", 1)[1]
            elif arg.startswith("--url="):
                url = arg.split("=", 1)[1]
            elif arg.lower().startswith(("http://", "https://")):
                url = arg
            i += 1

        if not url:
            raise ValueError("curl 命令中未找到 URL")
        if not output:
            output = _default_output_name(url)
        target = Path(output)
        target = target if target.is_absolute() else Path(outdir) / target
        result.append(Task(url, str(target), headers))
    return result

def download(task, retries, timeout):
    target=Path(task.output); target.parent.mkdir(parents=True,exist_ok=True)
    part=Path(str(target)+".part")
    if target.exists():
        task.status="已跳过"; task.downloaded=task.total=target.stat().st_size; return
    for attempt in range(retries+1):
        try:
            task.status="下载中" if attempt==0 else f"重试中 {attempt}/{retries}"
            offset=part.stat().st_size if part.exists() else 0
            headers=dict(task.headers)
            if offset: headers["Range"]=f"bytes={offset}-"
            with requests.get(task.url,headers=headers,stream=True,timeout=timeout,allow_redirects=True) as resp:
                if offset and resp.status_code==416:
                    total=int(resp.headers.get("Content-Range","bytes */0").split("/")[-1])
                    if total==offset: os.replace(part,target); task.status="已完成"; task.downloaded=task.total=offset; return
                    part.unlink(missing_ok=True); continue
                resp.raise_for_status()
                append=offset>0 and resp.status_code==206
                if offset and not append: offset=0
                if append:
                    cr=resp.headers.get("Content-Range","")
                    if cr and not cr.startswith(f"bytes {offset}-"): raise IOError("服务器 Content-Range 不匹配")
                length=int(resp.headers.get("Content-Length","0") or 0)
                task.downloaded=offset; task.total=offset+length if length else 0
                with part.open("ab" if append else "wb") as f:
                    for chunk in resp.iter_content(CHUNK):
                        if chunk:
                            f.write(chunk); task.downloaded+=len(chunk); task.sample()
                actual=part.stat().st_size
                if task.total and actual!=task.total: raise IOError(f"长度校验失败：{actual}/{task.total}")
                os.replace(part,target); task.downloaded=task.total=actual; task.status="已完成"; task.speed=0; return
        except Exception as exc:
            task.error=str(exc); task.status="重试中" if attempt<retries else "下载失败"
            if attempt<retries: time.sleep(min(2**attempt,8))
    task.speed=0

def size(n):
    x=float(n)
    for u in ("B","KB","MB","GB","TB"):
        if x<1024 or u=="TB": return f"{x:.1f}{u}" if u!="B" else f"{int(x)}B"
        x/=1024

def table(tasks, jobs):
    t=Table(title="FetchFlow CLI · 多线程下载",box=box.ROUNDED,expand=True)
    for name,kw in [("文件",{"ratio":3}),("状态",{}),("进度",{"ratio":2}),("已下载 / 总量",{"justify":"right"}),("速度",{"justify":"right"}),("ETA",{"justify":"right"})]: t.add_column(name,**kw)
    for x in tasks:
        pct=x.percent
        bar="—" if not x.total else f"{pct:5.1f}%"
        t.add_row(Path(x.output).name,x.status,bar,f"{size(x.downloaded)} / {size(x.total) if x.total else '未知'}",f"{size(int(x.speed))}/s" if x.speed else "—",x.eta)
    t.caption=f"任务 {len(tasks)} 项 · 并发 {jobs} · 总速度 {size(int(sum(x.speed for x in tasks)))}/s"
    return t

def save_manifest(path,tasks):
    data=[{"url":x.url,"output":x.output,"headers":x.headers,"error":x.error} for x in tasks]
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")

def restore(path):
    data=json.loads(path.read_text(encoding="utf-8"))
    tasks=[]
    for x in data:
        t=Task(x["url"],x["output"],x.get("headers",{}),error=x.get("error",""))
        target=Path(t.output); part=Path(t.output+".part")
        if target.exists(): t.status="已跳过"; t.downloaded=t.total=target.stat().st_size
        elif part.exists(): t.downloaded=part.stat().st_size
        tasks.append(t)
    return tasks

def run(tasks,jobs,retries,timeout):
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures=[pool.submit(download,t,retries,timeout) for t in tasks]
        with Live(table(tasks,jobs),console=console,refresh_per_second=4) as live:
            while any(not f.done() for f in futures):
                time.sleep(.25); live.update(table(tasks,jobs))
    console.print(f"\n完成 {sum(t.status=='已完成' for t in tasks)} · 跳过 {sum(t.status=='已跳过' for t in tasks)} · 失败 {sum(t.status=='下载失败' for t in tasks)}")

def main():
    ap = argparse.ArgumentParser(
        description="FetchFlow CLI 2.1.2 - 手动指定下载目录，直接输入 URL 或粘贴 curl 命令"
    )
    ap.add_argument("-o", "--output-dir", default=None, help="下载目录；不指定时启动后手动输入")
    ap.add_argument("-j", "--jobs", type=int, default=5)
    ap.add_argument("-r", "--retries", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=30)
    ap.add_argument("--manifest", default=".fetchflow-tasks.json")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--version", action="version", version="FetchFlow CLI 2.1.2")
    a = ap.parse_args()

    if not 1 <= a.jobs <= 64 or a.retries < 0 or a.timeout <= 0:
        ap.error("jobs 范围 1-64，retries 不得为负，timeout 必须大于 0")

    manifest = Path(a.manifest).expanduser().resolve()

    if a.resume:
        if not manifest.exists():
            ap.error(f"任务清单不存在：{manifest}")
        tasks = restore(manifest)
        console.print(f"[cyan]恢复 {len(tasks)} 个任务[/cyan]")
    else:
        console.print("[bold cyan]FetchFlow CLI 2.1.2[/bold cyan]")
        if a.output_dir is None:
            while True:
                try:
                    output_input = console.input("[cyan]请输入下载保存目录：[/cyan]").strip()
                except (EOFError, KeyboardInterrupt):
                    console.print("\\n[yellow]已取消输入，未启动下载。[/yellow]")
                    return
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
                return
        console.print(f"[green]下载目录已设置：[/green][bold]{out}[/bold]")
        console.print("直接粘贴下载 URL，或粘贴完整 curl / curl.exe 命令。")
        console.print("支持连续粘贴多条命令；空行不会结束输入。")
        console.print("输入 [bold green]END[/bold green] 开始下载，输入 [bold red]EXIT[/bold red] 取消。")
        console.print(f"下载目录：[dim]{out}[/dim]\n")

        lines = []
        while True:
            try:
                line = console.input("[green]FetchFlow > [/green]")
            except (EOFError, KeyboardInterrupt):
                console.print("\n[yellow]已取消输入，未启动下载。[/yellow]")
                return
            command = line.strip()
            if command.upper() == "END":
                break
            if command.upper() == "EXIT":
                console.print("[yellow]已取消任务。[/yellow]")
                return
            lines.append(line)

        try:
            tasks = parse_commands("\n".join(lines), out)
        except ValueError as exc:
            console.print(f"[bold red]输入解析失败：{exc}[/bold red]")
            console.print("[dim]请检查 URL 或 curl 命令格式，然后重新启动程序。[/dim]")
            return

    if not tasks:
        console.print("[yellow]没有识别到下载任务。[/yellow]")
        return

    console.print(f"[bold green]已识别 {len(tasks)} 个下载任务[/bold green]")
    console.print(f"并发数：{a.jobs} · 重试次数：{a.retries}\n")
    try:
        run(tasks, a.jobs, a.retries, a.timeout)
    except KeyboardInterrupt:
        console.print("\n[yellow]收到中断信号；已写入的 .part 文件会保留，可使用 --resume 恢复。[/yellow]")
    finally:
        save_manifest(manifest, tasks)
        console.print(f"[dim]任务清单：{manifest}[/dim]")


if __name__ == "__main__":
    main()
