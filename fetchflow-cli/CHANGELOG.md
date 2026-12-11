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
