# 兼容性与验证

## v0.2.0 · Windows 与 macOS

- Windows x64 使用 GitHub 托管的 Windows Server 2025、原生 PowerShell、Python 3.13 和 npm 安装的 Codex CLI 0.180.0。测试在独立目录中执行，不使用 WSL、个人账号或私人导出。[Windows 验证日志](https://github.com/Shallow-dusty/chatgpt-to-codex/actions/runs/52322005143)
- macOS arm64 使用 Codex CLI 0.180.0 及 0.180.0-alpha.5.1。本机另用完整导出做隔离回归，重复运行没有新增记录，撤销后再次验证项目已清空。
- 合成数据包含一个内嵌 ZIP，共 261 个会话、2,088 条消息。测试会在独立的 CODEX_HOME 中恢复、关闭重开服务、核对消息、重复导入、预演撤销、执行撤销、再次核对。批量测试不发送模型请求。
- 另有 21 项用例，覆盖中文和空格路径、命令入口、进程锁、目录联接、损坏的分支、附件、断点续跑、撤销保护，以及仅连接本机回环地址的模拟续聊。目录联接用例仅在 Windows 运行。
- 测试使用真实 Codex App Server。桌面项目归属通过合成的宿主快照验证，未在 Windows 图形界面登录个人账号点击侧栏，也未对在线模型发起真实续聊。

Windows 下在仓库根目录运行以下命令，Python 版本按本机调整。macOS 将 `py -3.13` 换为 `python3`。

```powershell
py -3.13 skills/chatgpt-to-codex/scripts/restore.py probe
py -3.13 -m unittest discover -s tests -v
py -3.13 tests/batch_smoke.py skills/chatgpt-to-codex/scripts/restore.py
```

## v0.1.0 · macOS

首版使用 macOS arm64、Python 3.15.0 和 Codex CLI 0.180.0-alpha.5.1 验证。Codex 的分页历史和项目接口会变化，安装或升级后请先运行 `probe`。

### 完整导出测试

使用同一份 ChatGPT 导出的 ZIP 和解压目录，分别在两个全新、隔离的 Codex 主目录中测试，均启用一层嵌套导入。每组运行预览、导入、重启服务回读、重复导入和撤销预演。两组的会话角色、正文和顺序一致，附件按文件摘要核对。重复导入新增零条。另在其中一组执行整批撤销，核对测试会话清零并保留备份。

原始导出和测试产生的私人文件不随仓库分发。隔离测试使用真实 Codex App Server。桌面归属测试使用合成宿主快照，不依赖在线账号或真实模型请求。

### 可复现的回归测试

在仓库根目录执行 `python3 -m unittest discover -s tests -v`。首版通过 15 项测试，覆盖主链和分支、隐藏消息、语音转写、嵌套 ZIP、分片、异常路径、重复导入、中断恢复、变更保护、撤销及宿主项目核对。

模拟续聊只向本机回环地址发送合成历史，并检查新增一轮后重启仍可读回。此测试不验证在线提供商、其他 Codex 版本或其他操作系统。
