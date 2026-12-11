# FetchFlow CLI 2.1.1

Python 多线程命令行下载器：支持直接输入下载 URL 或粘贴 curl 命令，支持批量并发、Rich 实时进度、HTTP Range 断点续传、失败重试和 JSON 任务恢复。

## 环境
Python 3.10+（包括 Python 3.14），Windows / Linux / macOS。

## Windows 安装
```powershell
cd fetchflow-cli
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
python -m fetchflow_cli.main --help
```

## 开始下载
```powershell
$env:PYTHONPATH = "src"
python -m fetchflow_cli.main -o "D:\Downloads" -j 5
``

启动后可直接粘贴 URL（程序根据 URL 路径自动生成文件名）：
```text
https://example.com/files/photo.jpg
https://example.com/files/archive.zip
END
```

也可以粘贴完整 curl 命令：
```bash
curl.exe -L "https://example.com/file-a.zip" -H "User-Agent: Mozilla/5.0" -o "file-a.zip"
curl.exe "https://example.com/file-b.zip" -H "Referer: https://example.com/" -o "file-b.zip"
END
```

输入说明：
- 可以混合输入独立 URL 和 curl 命令。
- 空行不会结束输入；输入 END 才会开始下载。
- 输入 EXIT 取消当前输入。
- 解析完成后会显示识别出的任务数量。
- curl 的 `-u` / `--user` 会转换为 Basic Authorization 请求头。

## 中断与恢复
按 Ctrl+C 停止。已写入的 .part 临时文件保留。恢复上次任务：
```powershell
python -m fetchflow_cli.main -o "D:\Downloads" --resume
```
任务清单默认是当前目录的 .fetchflow-tasks.json，也可通过 --manifest 指定。

## 参数
| 参数 | 默认值 | 说明 |
|---|---:|---|
| -o, --output-dir | downloads | 下载目录 |
| -j, --jobs | 5 | 并发数，1–64 |
| -r, --retries | 3 | 失败重试次数 |
| --timeout | 30 | 请求超时秒数 |
| --manifest | .fetchflow-tasks.json | 任务清单 |
| --resume | 关闭 | 恢复任务 |

## curl 支持
支持 curl / curl.exe、URL、-o/--output、-H/--header、-A、-e、-b、-u/--user、--url，支持多行命令及 CMD ^ / Shell \\ 续行。不是完整 curl 兼容实现；上传、复杂认证和所有 curl 选项尚未覆盖。

## 安全提醒
任务清单会保存完整 URL 和请求头。Cookie、Authorization、带令牌的下载 URL 可能含有账号凭据，请勿公开或提交 .fetchflow-tasks.json。分享日志前也应先移除 URL 中的 access_token、sign 等参数。

## 当前限制与后续计划
断点续传依赖服务端 Range 支持；若服务器忽略 Range 会从头下载。当前按 Content-Length 做基础长度检查，尚未加入 MD5/SHA256。后续 2.2 完整性校验与网络健壮性、2.3 任务管理、2.4 限速、2.5 SQLite 历史记录。后续版本以 CLI 为唯一开发主线。
