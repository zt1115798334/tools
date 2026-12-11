# FetchFlow CLI 2.2.2

Python 多线程命令行下载器：启动时手动指定保存目录，自动识别 HTTP(S) 链接、curl/curl.exe 和 aria2c 命令，支持批量并发、实时进度、断点续传、临时网络故障持续重试和任务恢复。2.1.6 完善 Windows 命令解析与 curl 多 URL 支持；2.1.5 增加重复目标检测、严格 Range 校验、原子任务清单写入及中断协作处理。

## Windows 安装
```powershell
cd fetchflow-cli
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

## 启动
```powershell
fetchflow
# 或者：python -m fetchflow_cli.main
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

## 下载链接预检（2.2.1）

默认在正式下载前执行链接预检：优先发送 HEAD 请求；服务器不支持 HEAD（405/501）或拒绝 HEAD 时，回退到带 `Range: bytes=0-0` 的流式 GET 探测。探测响应立即关闭，不会下载整个文件。预检尽可能提取远端文件名、文件大小、Content-Type 和 Range 支持情况。

- HTTP 403/404 在预检阶段被视为明确失败，不进入下载队列；提示表示服务器拒绝访问/资源不存在，链接可能过期或需要授权，不会武断断言一定过期。
- 网络超时、连接异常或其他暂时无法判断的情况标记为“预检未知”，仍会尝试正式下载，避免预检服务不可用导致任务被误拦截。
- Range 支持情况以实际 206 探测或服务器响应头为依据；无法确认时显示未知。
- 使用 `--no-preflight` 可跳过预检，直接下载。

```powershell
fetchflow --no-preflight
```

## 任务队列管理（2.2.2）

任务 ID 会写入任务清单并保持稳定；优先级也会持久化。优先级数值越大，越先提交到下载线程池；相同优先级按任务 ID 排序。优先级范围为 -1000 至 1000，默认 0。

```powershell
# 查看任务 ID、优先级、状态、已下载量和错误
fetchflow --manifest .\.fetchflow-tasks.json --list-tasks

# 设置任务优先级（可重复指定多个任务）
fetchflow --manifest .\.fetchflow-tasks.json --priority 3=100 --priority 5=-10

# 仅重试指定任务；如果存在 .part 文件，会按原有断点续传逻辑继续
fetchflow --manifest .\.fetchflow-tasks.json --retry-task 3

# 从任务清单移除指定任务
fetchflow --manifest .\.fetchflow-tasks.json --remove-task 5
```

`--remove-task` 只移除任务清单记录，不会删除磁盘上的目标文件或 `.part` 临时文件。`--retry-task` 仅启动所选任务，不会重新执行清单中的其他任务。优先级只影响新一轮任务提交顺序，不会抢占已经开始的下载线程。

### 退出码

| 退出码 | 含义 |
|---|---|
| `0` | 所有任务成功完成或跳过 |
| `1` | 存在下载失败、校验失败或预检失败任务 |
| `2` | 参数、输入或任务清单配置错误 |
| `130` | 用户取消或按下 Ctrl+C 中断 |

这使 FetchFlow 可以在 PowerShell、CMD 和其他自动化脚本中根据 `$LASTEXITCODE` / `%ERRORLEVEL%` 判断结果。
## 文件完整性校验（2.2.0）
单个任务可提供预期摘要，下载完成后 FetchFlow 会先校验临时文件，再将其移动为最终文件：

```powershell
fetchflow --sha256 2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824
fetchflow --md5 5d41402abc4b2a76b9719d911017c592
```

以上摘要是字符串 `hello` 的示例值，实际使用时请替换成下载文件可信来源提供的摘要。Windows 可用 `Get-FileHash .\文件名 -Algorithm SHA256` 或 `Get-FileHash .\文件名 -Algorithm MD5` 计算本地文件摘要。直接摘要参数仅适用于单个任务。批量下载请准备标准 md5sum/sha256sum 格式的校验文件，每行包含摘要和文件名，可混用 MD5 与 SHA256：

```text
5d41402abc4b2a76b9719d911017c592  a.bin
2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824 *b.bin
```

```powershell
fetchflow --checksum-file .\checksums.txt
```

校验失败会标记为“校验失败”，不会把不匹配的临时文件发布为最终文件；`.part` 会保留供排查。任务清单会保存算法和预期摘要，使用 `--resume` 时继续执行同一校验。已有目标文件也会先校验，通过才标记为跳过。

## 参数
| 参数 | 默认值 | 说明 |
|---|---|---|
| `-o`, `--output-dir` | 启动时询问 | 下载目录；指定后跳过询问 |
| `-j`, `--jobs` | 5 | 并发数，1–64 |
| `-r`, `--retries` | 3 | 关闭持续重试时的最大连续重试次数 |
| `--retry-forever` | 开启 | 临时网络故障持续重试，默认开启 |
| `--no-retry-forever` | 关闭 | 达到 `-r` 次重试后停止 |
| `--timeout` | 30 | 请求超时秒数 |
| `--sha256` | 无 | 单任务预期 SHA256 摘要 |
| `--md5` | 无 | 单任务预期 MD5 摘要 |
| `--checksum-file` | 无 | 批量任务校验文件（MD5/SHA256） |
| `--no-preflight` | 关闭 | 跳过下载前链接预检 |
| `--list-tasks` | 关闭 | 查看任务清单 |
| `--remove-task ID` | 无 | 从任务清单移除指定任务，不删除本地文件 |
| `--retry-task ID` | 无 | 仅重试指定任务并尝试续传 |
| `--priority ID=VALUE` | 0 | 设置任务优先级，可重复指定；范围 -1000 至 1000 |
| `--manifest` | `.fetchflow-tasks.json` | 任务清单 |
| `--resume` | 关闭 | 恢复任务 |

## 安全提醒
任务清单会保存完整 URL 和请求头，以便恢复下载。Cookie、Authorization、带令牌的下载 URL 可能含有账号凭据，请勿公开或提交 `.fetchflow-tasks.json`。分享日志前应移除 `access_token`、`sign` 等参数。任务清单采用临时文件写入后原子替换，避免程序意外退出时留下半截 JSON；这不是加密，文件仍可能包含可用凭据。错误信息会对常见 Token、签名和密码参数进行脱敏。

## 2.1.5 稳定性改进
- 同一批任务若指向相同目标路径，会在启动前被拒绝，避免并发覆盖。
- 续传响应必须提供有效的 Content-Range，且起始位置、区间长度和文件总长度必须匹配。
- 请求默认使用 `Accept-Encoding: identity`，避免透明解压导致 Content-Length 与落盘字节数不一致。
- 服务器忽略 Range 并返回 200 时，会从头写入临时文件，不会把新内容追加到旧分片。
- Ctrl+C 会通知下载线程停止；正在进行的网络读取仍受请求超时约束。
- 任务清单使用临时文件原子替换，恢复时校验 JSON 和任务字段。

## 当前限制
断点续传依赖服务端正确支持 Range；服务器只返回部分区间时会尝试重试续传。任务清单仍以明文保存恢复所需的 URL 和请求头，不提供加密。尚未加入暂停/继续单任务和代理配置。后续版本继续以 CLI 为唯一开发主线。


## 2.1.6 输入兼容性改进
- 命令分词改为保留 Windows 路径中的反斜杠，并继续支持带空格的引号参数。
- curl 单条命令可包含多个 URL；如果同时指定单一 -o/--output，会明确拒绝以避免目标文件冲突。
- 支持 curl -O/--remote-name，根据 URL 路径生成文件名。
- 识别并消费常见跳转、静默、失败处理、压缩、超时和重试参数；超时与重试策略仍由 FetchFlow 统一管理。
- 对 curl 代理参数明确报错，不再静默忽略导致用户误以为代理生效。
- 增加 Windows 路径、多 URL、远程文件名和代理参数回归测试。

### 当前边界
本版不是完整替代 curl/aria2。curl 的代理、上传、POST、复杂配置文件等能力尚未映射到 FetchFlow；aria2 的输入文件、代理和 Cookie 文件也尚未实现。遇到不支持的参数应拆除或改用 FetchFlow 原生选项，不能假设原命令全部语义均已复现。


## 2.1.7 网络恢复与自动续传
- 默认对连接失败、连接重置、读取超时、分块传输中断、HTTP 408/425/429 和 HTTP 5xx 持续重试。
- 每次重试重新读取 `.part` 文件长度，并在服务器支持 Range 时从已有字节位置继续。
- 重试等待采用指数退避，间隔逐步增加，最长 60 秒；Ctrl+C 可打断等待并保留分片。
- HTTP 4xx（除 408、425、429）等永久性错误不会无限重试，例如 403/404 会标记为下载失败。
- `--no-retry-forever` 可关闭持续重试，此时 `-r` 控制连续重试次数。
- 如果下载地址过期、权限失效或服务器不支持 Range，仍需要更新链接或重新发起任务。


## 2.2.0 文件完整性校验
- 支持单任务 `--sha256` / `--md5` 预期摘要校验。
- 支持 `--checksum-file` 批量校验文件，按输出文件名匹配，允许 MD5 与 SHA256 混用。
- 下载完成后先校验 `.part`，通过后才原子移动为最终文件；失败保留 `.part` 并标记校验失败。
- 已存在的目标文件也会先校验；任务清单保存算法与摘要，恢复时继续校验。

## 2.1.10 下载速度趋势图
- 每个任务增加最近 12 个速度采样点的迷你趋势图，直观看到速度波动、下降和恢复。
- 趋势图与当前速度、进度百分比、已下载量和 ETA 分开显示；无采样数据时显示占位符。
- 速度采样历史仅保存在运行内存中，不写入任务清单，不影响断点续传。

## 2.1.9 实时进度条
- 每个并发任务独立显示彩色字符进度条与百分比，Rich Live 每 0.25 秒刷新。
- 同时显示已下载/总大小、实时速度、预计剩余时间（ETA）和任务状态。
- 文件总大小暂不可知时显示“等待响应”或已下载字节数，不伪造百分比。
- 表格底部增加已知文件大小任务的整体进度概览。

## 2.1.8 重试策略增强
- 收到 HTTP 429/503 等可重试响应时，优先遵循服务器提供的 Retry-After。
- Retry-After 同时支持秒数和 HTTP 日期格式；等待时间限制在 0–300 秒，避免异常响应导致无限期挂起。
- 服务器未提供有效 Retry-After 时，采用带随机抖动的指数退避，降低多个并发任务同时重试造成的请求尖峰。
- 修正启动横幅与 --version 显示，统一为当前版本。
