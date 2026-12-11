# FetchFlow CLI 2.1.4

Python 多线程命令行下载器：启动时手动指定保存目录，自动识别 HTTP(S) 链接、curl/curl.exe 和 aria2c 命令、批量并发、实时进度、断点续传、失败重试和任务恢复。

## Windows 安装
```powershell
cd fetchflow-cli
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
```

## 启动
```powershell
python -m fetchflow_cli.main
```
默认先提示输入下载目录，例如 `D:\Downloads\BaiduFiles`。目录不存在时自动创建。输入目录后，再进入 URL / curl / aria2c 粘贴界面。

也可以通过 `-o` 直接指定目录并跳过询问：
```powershell
python -m fetchflow_cli.main -o "D:\Downloads" -j 5
```

## 输入任务
可直接粘贴一个或多个 HTTP(S) URL，也可粘贴 curl/curl.exe 或 aria2c 命令，三种输入可以混合。FetchFlow 会自动识别类型，无需切换模式。支持一次粘贴多行。程序只显示一次输入说明，不会为每一行重复打印提示符，避免 Windows 终端多行粘贴时提示符堆叠。粘贴完成后，另起一行输入 `END` 并回车开始下载，输入 `EXIT` 取消。空行不会结束输入。URL 自动根据路径生成文件名；curl 使用 `-o/--output` 指定文件名；aria2c 支持常见的 `-o/--out`、`-H/--header`、`-U/--user-agent`、`--referer`、`--http-user/--http-passwd` 参数。aria2c 的连接数、分片数等调度参数由 FetchFlow 自身的并发设置接管；下载目录以启动时输入的目录为准。单条 aria2c 命令含多个 URL 时会拆分为多个任务；此时不能共用 `-o`，否则会提示错误。

```text
https://example.com/files/photo.jpg
https://example.com/files/archive.zip
END
```

## 恢复任务
```powershell
python -m fetchflow_cli.main --resume
```

## 参数
| 参数 | 默认值 | 说明 |
|---|---|---|
| `-o`, `--output-dir` | 启动时询问 | 下载目录；指定后跳过询问 |
| `-j`, `--jobs` | 5 | 并发数，1–64 |
| `-r`, `--retries` | 3 | 失败重试次数 |
| `--timeout` | 30 | 请求超时秒数 |
| `--manifest` | `.fetchflow-tasks.json` | 任务清单 |
| `--resume` | 关闭 | 恢复任务 |

## 安全提醒
任务清单会保存完整 URL 和请求头。Cookie、Authorization、带令牌的下载 URL 可能含有账号凭据，请勿公开或提交 `.fetchflow-tasks.json`。分享日志前应移除 `access_token`、`sign` 等参数。

## 当前限制
断点续传依赖服务端 Range 支持；当前有 Content-Length 基础长度检查，尚未加入 MD5/SHA256。后续版本继续以 CLI 为唯一开发主线。
