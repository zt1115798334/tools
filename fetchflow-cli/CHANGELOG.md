# Changelog

## 2.1.0
- 建立 Rich Live 终端固定进度面板。
- curl 命令批量解析。
- 多任务并发下载，默认 5 并发。
- HTTP Range 断点续传、.part 临时文件、失败重试。
- JSON 任务清单与 --resume 恢复。
- Ctrl+C 后保留已下载部分数据。

## Direction
后续以 CLI 为唯一产品主线，不再继续 PySide6 桌面客户端。

## 2.1.1
- 修复交互输入没有提示符、容易误以为程序未等待输入的问题。
- 空行不再提前终止批量输入；仅输入 END 才启动下载。
- 支持直接粘贴 HTTP(S) URL，并根据 URL 路径自动生成文件名。
- 支持 URL 与 curl 命令混合批量输入。
- 增加 EXIT 取消输入、解析错误提示和任务数量确认。
- 修正 curl -u / --user 被错误当作 URL 参数的问题，转换为 Basic Authorization 请求头。
- 补充直接 URL、空行、多任务和 curl 用户认证参数测试。

## 2.1.2
- 默认启动流程增加下载目录交互输入，路径为空时要求重新输入。
- 自动创建用户指定的下载目录，并对目录创建失败给出明确错误。
- 显式传入 -o / --output-dir 时跳过目录询问，兼容脚本化启动。
- 更新 README 使用说明。


## 2.1.3
- 增加输入类型自动识别：HTTP(S) 直链、curl/curl.exe、aria2c 命令可混合粘贴。
- 增加 aria2c 常见参数解析：输出文件名、请求头、User-Agent、Referer、HTTP Basic 认证及多 URL 拆分。
- aria2c 的并发/分片调度交由 FetchFlow 统一管理，避免与内部任务调度冲突。
- 多 URL 与单一输出文件名冲突时明确报错，防止文件覆盖。
- 补充 aria2c 与三种输入混合场景的单元测试。
