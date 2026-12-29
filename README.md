# ChatGPT to Codex · v0.3.1

将本地 ChatGPT 导出包恢复为 Codex 桌面项目。每个会话单独显示，可以从原来的问答继续聊。支持 ZIP、解压目录和 `conversations.json`，保留附件、分支文本和语音转写。

**Windows · macOS · Codex CLI · MIT**　[English guide](docs/english.md) · [测试记录](docs/validation.md)

这是社区维护的实验性 Skill，依赖本地 Codex 的分页历史格式。正式导入会在当前账号新增本地会话。请保留原始导出，升级 Codex 后先运行兼容性检查。

## 环境要求

| 系统 | Python | Codex |
| --- | --- | --- |
| Windows x64 | 3.13 或更高版本 | Windows 原生 Codex CLI 和桌面端 |
| macOS | 3.11 或更高版本 | macOS Codex CLI 和桌面端 |

Windows 使用本机 PowerShell 和本地磁盘路径。首次恢复请让工具创建新目录，以便设置私有权限。不要把 WSL 的会话目录和 Windows 的会话目录混用。

## 安装

把以下一行发给 Codex，安装固定版本 **v0.3.1**。

```text
$skill-installer 请安装 https://github.com/Shallow-dusty/chatgpt-to-codex/tree/v0.3.1/skills/chatgpt-to-codex
```

手动安装可从 [GitHub Releases](https://github.com/Shallow-dusty/chatgpt-to-codex/releases/tag/v0.3.1) 下载 [Skill 安装包](https://github.com/Shallow-dusty/chatgpt-to-codex/releases/download/v0.3.1/chatgpt-to-codex-v0.3.1.zip)，使用同页的 `SHA256SUMS` 校验。取出其中的 `chatgpt-to-codex` 目录，放进 Codex 主目录下的 `skills/`。若已有旧版，请先备份，避免混合两版脚本。也可以从当前项目内直接使用。脚本只依赖 Python 标准库。

在新对话输入 `$chatgpt-to-codex`。运行 `doctor` 核对 skill 字段为 `0.3.1`。

### Windows 安装检查

在 **Windows PowerShell 5.1 或 PowerShell 7** 运行以下命令。脚本会选择能启动的 Python 3.13+ 和 Codex CLI，无需手填两个程序的安装位置。

```powershell
$CodexHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
$Restore = Join-Path $CodexHome 'skills\chatgpt-to-codex\scripts\restore.ps1'
& $Restore doctor
& $Restore probe
```

- `doctor` 输出所选 Python 和 Codex 的版本及路径。分享日志前请遮盖用户名和本机路径。
- 优先尝试 PATH，跳过失效入口和 Python 商店占位符。Python 还会检查启动器、注册信息、Scoop 版本目录、python.org 和 uv 的常见安装位置。Codex 会回退到当前用户注册的微软商店版 OpenAI.Codex。
- 不安装软件，不修改注册表、系统 PATH 或执行策略。若 PowerShell 执行策略阻止脚本，已知 Python 路径时可直接执行 `py -3.13 "$CodexHome\skills\chatgpt-to-codex\scripts\restore.py" probe`。此方式仍能发现 Codex。

看到 `"probe":"ok"` 后，先把这句发给 Codex，将路径替换为你的实际路径。

```text
$chatgpt-to-codex 请预览 D:\下载\chatgpt-export.zip，目标为 D:\资料\ChatGPT-History。只查看数量与异常，暂不导入。
```

### macOS 安装检查

```sh
R="${CODEX_HOME:-$HOME/.codex}/skills/chatgpt-to-codex/scripts/restore.py"
python3 "$R" doctor
python3 "$R" probe
```

`probe` 在临时目录写入合成对话并重启服务回读，不导入个人历史。

## 第一次使用

在目标账号的 Codex 桌面端打开新对话，将示例路径换成本机路径。请使用导出文件的本地路径，避免上传私人资料。

**先预览**，检查会话、嵌套备份、附件和异常数量。

```text
$chatgpt-to-codex 请预览 ~/Downloads/chatgpt-export.zip，目标目录是 ~/Documents/ChatGPT-History。只统计，不写入。
```

**正式恢复**，指定一个尚不存在的私有目录。目录名会作为新项目名。若客户端不支持自动打开目录，在桌面端手动添加准备好的目录，随后继续相同的恢复任务。

```text
$chatgpt-to-codex 将 ~/Downloads/chatgpt-export.zip 恢复到 ~/Documents/ChatGPT-History。按原问答逐轮恢复，完成后核对桌面项目归属并告诉我批次 ID。
```

如需先试导，可改成“只在隔离环境测试，不改日常工作区”。完整试导也会在本地生成包含私人资料的副本。导入脚本不向模型重发历史问题，之后主动续聊时，历史内容会进入你使用的模型上下文。

## 兼容性与撤销

- Python 和 Codex CLI 版本见上表。已测试版本见[测试记录](docs/validation.md)。Codex 内部格式可能随版本变化。
- 正式导入需要桌面端提供本地项目管理工具和当前账号信息。独立 CLI 可执行隔离导入及验证。桌面归属单独核对。
- 重跑时跳过相同记录。要撤销时，把目标路径和导入时的批次 ID 告诉 Skill，先预览。已发生变化的会话会受保护，撤销保留项目目录和备份。
- 反馈问题时请提供系统版本、Codex 版本和脱敏报错，请勿提交导出文件、会话原文、邮箱、密钥或本地数据库。

### 引用、公式和本地图片

助手消息中的网页引用会优先还原为可点击的域名，依据来自该消息的原始标记和明确的来源编号。导出只有搜索结果、没有对应关系时，在答复末尾提示缺少来源。文件引用尽量保留文件名和行号。写作块保留正文，交互卡片和动态图表尽量提取静态文字，不执行历史脚本。完整内容仍可查原导出。

预览中的 `web_citations` 统计已恢复的网页引用标记，`web_refs_unmapped` 和 `file_citations_unmapped` 分别统计未匹配的网页编号或标记、未找到文件名的文件引用。附件缺失另计。升级后重复导入不会自动修改旧会话，正文变化会标为 `source_changed`。

公式在代码之外转为 Markdown 数学格式。常用位图在签名检查后以内嵌图片显示。静态 SVG 只输出允许的图形元素和属性，脚本及动态模板不执行。复杂图表尽量保留标签。缺失或歧义附件保留说明，原始导出不变。桌面图片使用当前项目的绝对路径，移动目录会影响链接。

## 旧项目无损接管

已有 `清单.json` 和 `Codex JSONL/` 的项目，可以用原始完整导出建立管理回执。接管验证会话身份、归属、模型和原生显示内容、主线与分支记录以及本地附件。只新增管理文件，不重导会话。缺失、重复或有冲突时整批停止。仅有新导出时请先找回与旧清单匹配的原包。

```text
$chatgpt-to-codex 用原导出 ~/Downloads/original.zip 接管 ~/Documents/ChatGPT-History，保留所有原 ID。完成后用原包预览增量，确认没有重复。
```

接管后可在同一项目直接使用新导出。相同来源账号的其他旧会话即使没有出现在这次导出中，仍会保留。

```text
$chatgpt-to-codex 将 ~/Downloads/latest.zip 增量同步到当前已接管项目。先核对新增、变化和冲突，保护我已续聊的记录。
```

目录里的中文清单和记录保留为接管时的快照，`manifest.json` 和 `index.html` 跟踪后续版本。管理标记为 `.chatgpt-restore`，回执位于 `CODEX_HOME/chatgpt-to-codex/`。保留原目录及回执，回滚新增批次不能删除接管基线。

## 增量更新与恢复

| 目标 | 用法 |
| --- | --- |
| 检查质量 | `plan` 检查主线和分支，`--strict` 阻止仍有已知组件标记的导入。导入后查 `reports/` 完整警告。 |
| 同步新导出 | 在同一目标的 plan、apply 上都加 `--sync`。查看预览差异和保护项后再应用。 |
| 处理显示差异 | `inspect` 对比模型与显示历史。用 `--sync --repair-display ID` 为指定的未编辑会话生成版本。 |
| 刷新窗口 | 当索引正确而页面仍旧时，用 `refresh --thread ID` 预演，确认后再加 `--execute`。保留 ID，最近列表排序可能变化。 |
| 从中断恢复 | `recover` 预览待办，`recover --execute` 在核验后推进。未完成的草稿需同一来源重试。 |
| 撤销更新 | `rollback --batch ID` 预览。新增项按回执撤销，更新项恢复先前 ID 并归档新版。 |

上述命令均需目标及原模式。更新使用可回退版本，变化的会话获得新 ID，通过验证后才归档旧版。没有出现在新导出中的会话原样保留。不会自动合并本地续聊。正式模式出现 `host_actions` 时依照 [Skill 的交接流程](skills/chatgpt-to-codex/SKILL.md) 在桌面端执行并核验。

## 从源码测试

在仓库根目录运行以下命令。Windows 可执行 `py -3.13 -m unittest discover -s tests -v`，也可将 py -3.13 替换成 doctor 检测到的解释器。测试使用临时工作区和合成消息，模拟续聊只连接本机回环地址。

```sh
R=skills/chatgpt-to-codex/scripts/restore.py
python3 "$R" probe
python3 -m unittest discover -s tests -v
```

## 数据位置与边界

- 项目内有 `index.html`、`manifest.json`、`records/`、`source/`、`attachments/` 和 `attachments.json`。原始 JSON 每份只存一次，附件按内容摘要和清理后的文件名落盘。同一文件的不同引用保留映射。目录中的历史文件只作为资料，切勿执行未知附件。
- 本地原生会话由 App Server 恢复并注册。脚本只读查询本机账号、归属和旧版分页索引，自己的 SQLite 回执位于对应 CODEX_HOME/chatgpt-to-codex/。不将聊天正文或账号数据写入代码仓库。
- 通过 `current_node` 和 `parent` 选择主线并检查环和断链。可见问答和有转写文字的音频进入历史，缺失媒体以引用标记保留。群聊沿用导出角色。没有实现语音识别、在线附件回源、云端同步、旧账号记忆写入或自动合并两端新增对话。
- 按账号、会话 ID 和主线类型识别已导入记录。相同内容复用，不覆盖标题或内容已经改变的会话。已续聊或无法验证的记录会受保护。原先归档的会话仍可见，索引标明原状态。
- ZIP 按目录索引读取，拒绝符号链接、加密项、重复路径和路径穿越。每包上限 5 万项、声明总大小 16 GiB、单 JSON 256 MiB、单附件 4 GiB。可选嵌套 ZIP 限一层、1 GiB。短名 `conversations.json`、编号分片、文件库 .dat 和按导出命名的嵌套备份属于首版范围。其他格式先看 plan，保留原始导出。
- CLI 返回 0 表示本步骤通过，1 表示发现差异，2 表示运行失败。正式桌面归属需要单独验收。重新打开、改名或移动后的会话应保留，撤销按批次预演并跳过发生变化的记录。

[测试说明](docs/validation.md) · [Skill 操作流程](skills/chatgpt-to-codex/SKILL.md)

## 许可证

[MIT](LICENSE) © 2026 Shallow-dusty
