# 兼容性与验证

## v0.3.1 · 旧项目接管

接管使用完整导出、旧中文清单、原生快照、Markdown 记录和 App Server 交叉验证。检查通过后创建专用回执、项目标记、当前清单和索引。接管本身保留会话和项目 ID，不能通过普通导入批次删除接管基线。

| 检查 | 结果 |
| --- | --- |
| macOS arm64，Codex CLI 0.180.0-alpha.5.1 | 回归包在 Python 3.11.17、3.12.15、3.14.10、3.15.0 各运行 64 项，63 项通过，跳过 Windows 专属目录联接测试 |
| 13 项接管专项 | 覆盖原 ID 复用、重复执行、错配与篡改拦截、附件保留、重复源、账号隔离、写入中断、刷新和增量回退 |
| 合成批量 | 261 条会话、2,088 条消息重启读回。重导跳过全部会话，撤销后剩余 0 条 |
| 旧项目隔离副本 | 原包重复接管和同步无新增。模拟新导出中的新增、续接和缺席记录，验证旧附件链接、版本切换与撤销后原 ID、原文和文件摘要 |
| 本机真实项目 | 原生历史、分页内容、桌面项目列表与所有旧文件摘要通过核验。原包同步全部跳过，模拟新包仅做只读预览。未控制前台窗口 |
| Windows 11 Pro 26H2 x64 实机 | Python 3.13.16、Codex CLI 0.180.0。64 项全部通过，零跳过，包括目录联接及长路径下两个分支的写入、索引、重导、更新和回退 |
| Windows 批量 | 261 个合成会话、2,088 条消息。重启服务读回完整，重复导入新增 0 条，撤销后再次验证为 0 |

Windows 新建记录使用短目录和编号分支文件，完整会话与分支标识仍在回执中。旧记录继续使用原有路径。实机测试在隔离目录使用临时 Python 和 Codex，通过 Python 入口执行。系统 PowerShell 策略为 Restricted，未更改执行策略，未操作图形界面。

可复测命令为 `python3 -m unittest discover -s tests -v` 和 `python3 tests/batch_smoke.py skills/chatgpt-to-codex/scripts/restore.py`。只跑接管专项可用 `python3 -m unittest discover -s tests -p test_adoption.py -v`。合成用例运行在独立的主目录，宿主交接由另一个隔离 App Server 模拟。

## v0.3.0 · 功能和兼容性验收

构建脚本只使用 Python 标准库。运行 `python3 scripts/package.py` 生成安装包及单独的回归包。两个 ZIP 仅从明确列出的文件构建，校验归档中每个文件与源码的内容。安装包不含测试、会话、历史数据库或用户配置。

### 发布前验证范围

| 检查 | 结果 |
| --- | --- |
| macOS arm64，Codex CLI 0.180.0-alpha.5.1 | Python 3.11.17、3.12.15、3.14.10、3.15.0 各运行 49 项，48 项通过，跳过仅适用于 Windows 的目录联接测试 |
| 合成批量导入 | 261 个会话、2,088 条消息。重启服务后读回通过，重导新增 0 条，撤销 261 条，再验为 0 |
| 完整本地导出 | 在隔离主目录验证嵌套 ZIP、主线与分支、附件、重启重读、重复导入与残留检测。未向线上模型发送原始问题 |
| Mac 桌面 | 使用专属合成项目检查原生会话、公式、引用链接、静态卡片、代码示例、PNG 和安全静态 SVG。核对两轮增量更新及同 ID 刷新后的显示 |
| 回滚 | 验证桌面先恢复旧 ID、再归档新版的交接顺序。最终通过后台读回原 ID、项目、消息数。未对最后一次回滚后的窗口再次截图 |
| Windows 11 x64 26H2 实机 | Windows PowerShell 5.1，Scoop Python 3.14.7，商店版 Codex CLI 0.180.0-alpha.5.1。49 项全部通过，零跳过，含目录联接、会话更新、中断恢复和回滚。用例耗时 86.902 秒，不含批量测试 |
| Windows 批量与补测 | 261 个会话、2,088 条消息全部读回，重复导入跳过 261 条，撤销后会话和消息均为 0。中文和空格路径下另验 PNG、SVG 文件引用、公式、代码保护、同 ID 刷新和追加一轮后的版本回退，回退后原 ID 与正文一致 |

2026-12-29 的 Windows 实机验证使用原生 PowerShell 在独立临时目录中运行。该轮 49 项用例对应的候选回归包 SHA-256 为 `8fd86e9a558bd6e549499b84d0abb7aa3d889add557029439a057475c2f3cac0`。只用合成数据和本机回环模拟续聊。已清理临时文件。桌面交接在测试中由第二个原生服务模拟，未操作 Windows 图形界面。

发布包另增加了嵌套卡片中的 SVG 图片路径回归用例，共 50 项。该用例核对带空格的完整 Markdown 路径，防止卡片解析器把图片地址误识别为标签。发布包的校验值见对应 Release 的 `SHA256SUMS`。

执行 `python3 -m unittest discover -s tests -v` 和 `python3 tests/batch_smoke.py skills/chatgpt-to-codex/scripts/restore.py` 可复现自动化测试。Windows 使用解压后的回归包，在原生 PowerShell 中运行 `& .\tests\windows-regression.ps1`。脚本不安装依赖，不更改执行策略，先检查版本，再执行隔离探测、用例和批量回归。

### 需要区分的三种状态

1. `verify` 核对模型历史、原生显示与文件摘要。`inspect` 按消息排查已知残留标记。两者都没有窗口可视信息。
2. `desktop` 对照桌面项目和会话清单。新项目归属有时要等桌面载入会话后再核实。仅操作精确匹配且已授权的目标。
3. 桌面上已经打开的对话可能保留旧内容，单纯切换窗口不能保证失效。真实视觉检查应由获准的独立环境或用户主动展示的窗口完成。收到 `host_actions` 时按 Skill 所列顺序执行，绝不绕过活动写锁。

### 实现参考

- [Inkstone 引用解析](https://github.com/ZhenHuangLab/inkstone/blob/main/src/convert/citations.ts)、[代码范围处理](https://github.com/ZhenHuangLab/inkstone/blob/main/src/convert/codeaware.ts)、[公式](https://github.com/ZhenHuangLab/inkstone/blob/main/src/convert/math.ts)和[沙箱链接](https://github.com/ZhenHuangLab/inkstone/blob/main/src/sites/chatgpt/sandbox.ts)提供了边界用例。这里独立实现 Python 转换，只有精确标记或同条消息的明确编号可以关联来源，不按搜索顺序推断。
- [Baton](https://github.com/tylergibbs1/agent-baton) 用于对照幂等写入和撤销保护，[Panagent](https://github.com/abhimanyupallavisudhir/panagent) 用于对照会话重建和告警，[ChatGPT Extract Markdown](https://github.com/martinfrancois/chatgpt-extract-markdown) 用于对照分支及异常标记检查。

## v0.2.1 · Windows 环境自动发现

新入口 `scripts/restore.ps1` 先实际执行候选 Python，再用 `--version` 验证 Codex 命令。找不到可用的 PATH 命令时会检查当前用户注册的微软商店版 Codex。

| 环境 | 自动选中的程序 | 测试 |
| --- | --- | --- |
| 中文 Windows 11 x64，默认 Python 入口失效，PATH 中没有 Codex | Scoop 版本目录的 Python 3.14.7，商店版 Codex 自带的 CLI 0.180.0-alpha.5.1 | 23 项通过，零跳过 |
| [GitHub Windows Server 2025](https://github.com/Shallow-dusty/chatgpt-to-codex/actions/runs/52325986176) | Python 3.13.17，npm Codex CLI 0.180.0 | 23 项通过，零跳过 |
| macOS arm64 | Python 3.15.0，Codex CLI 0.180.0-alpha.5.1 | 22 项通过，跳过 Windows 目录联接测试 |

两套 Windows 环境都用合成 ZIP 测试了 PowerShell 入口，包含内嵌备份、中文路径和 261 条会话。恢复和重启核对通过，共 2,088 条消息。重跑跳过 261 条，新增为零。两组均撤销了全部 261 条测试会话，再次核对为零。测试使用独立的 Codex 目录。用户登录后的桌面侧栏仍需通过宿主单独核验。

```powershell
$Restore = '.\skills\chatgpt-to-codex\scripts\restore.ps1'
& $Restore doctor
& $Restore probe
```

从仓库运行测试时，可使用 doctor 找到的 Python 解释器，不依赖 py 启动器。

```powershell
$Runtime = & $Restore doctor | ConvertFrom-Json
& $Runtime.python_executable -m unittest discover -s tests -v
& $Runtime.python_executable tests/batch_smoke.py $Restore
```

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
