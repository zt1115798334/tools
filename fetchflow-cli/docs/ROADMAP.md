# FetchFlow CLI 路线图

## 当前版本：2.1.8
2.1.8 增强重试等待策略：支持服务端 Retry-After（秒数/HTTP 日期），等待上限 300 秒；无有效提示时使用带随机抖动的指数退避。Windows 真实断网恢复验收仍待用户环境验证。

## 产品决策
FetchFlow 以 CLI 为唯一产品主线，不再继续 PySide6 桌面客户端。

## 版本路线
- **2.1.0**：Rich Live 终端面板、多任务并发、HTTP Range 续传、.part 临时文件、JSON 任务恢复。
- **2.1.5**：目标路径冲突检测、严格 Range 校验、identity 编码、协作式 Ctrl+C、原子任务清单与恢复校验。
- **2.1.6**：Windows 路径分词、curl 多 URL、curl -O、明确拒绝未支持的代理参数。
- **2.1.7**：临时网络异常持续重试；重新读取 .part 大小并通过 Range 续传；永久 HTTP 错误停止重试。
- **2.1.8**：遵循 Retry-After，加入随机抖动，修正版本显示；补充 HTTP 429 自动恢复测试。

## 2.1.8 验收记录
- [x] Retry-After 秒数解析。
- [x] Retry-After HTTP 日期解析。
- [x] Retry-After 等待限制 0–300 秒。
- [x] 无有效 Retry-After 时使用带随机抖动的指数退避。
- [x] 增加 HTTP 429 Retry-After 后成功恢复的单元测试。
- [ ] GitHub Actions 对 2.1.8 最新提交的验证。
- [ ] Windows 实际断网、恢复网络后观察多任务自动续传。
- [ ] Windows PowerShell / CMD 多行粘贴与 Ctrl+C 人工验收。

## 后续规划
### 2.2 完整性与网络健壮性
MD5/SHA256 校验、链接预检、代理配置、可配置文件冲突策略。

### 2.3 任务管理
任务列表、移除、指定任务重试、优先级、清晰退出码。

### 2.4 速度控制
全局/单任务限速、并发调优、Rich/plain 输出模式。

### 2.5 历史记录
SQLite 历史库、统计和检索。

## 迭代要求
每次更新必须同步 README、CHANGELOG、docs；新增解析器、下载器和恢复逻辑测试；如实记录单元测试、HTTP 集成测试和人工验收状态。
