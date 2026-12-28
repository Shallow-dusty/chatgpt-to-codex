# ChatGPT to Codex

Restore a ChatGPT export into a local Codex desktop project, with a separate resumable thread for each conversation. This experimental community skill requires the native Codex CLI and either Windows x64 with Python 3.13+ or macOS with Python 3.11+. Python dependencies are limited to the standard library.

## Install

Paste this into Codex.

```text
$skill-installer Install https://github.com/Shallow-dusty/chatgpt-to-codex/tree/v0.2.0/skills/chatgpt-to-codex
```

Start a new chat after installation. Restart Codex if the skill is missing. Check compatibility with a synthetic local import before using a personal archive.

On Windows, use native PowerShell and a new local folder. Use the Python launcher for your installed version. Avoid mixing WSL and Windows paths.

```powershell
$CodexHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
py -3.13 "$CodexHome\skills\chatgpt-to-codex\scripts\restore.py" probe
```

On macOS run the following command.

```sh
python3 "${CODEX_HOME:-$HOME/.codex}/skills/chatgpt-to-codex/scripts/restore.py" probe
```

Alternatively, extract the [standalone skill ZIP](https://github.com/Shallow-dusty/chatgpt-to-codex/releases/tag/v0.2.0) under the skills folder in your Codex home. Check that `skills/chatgpt-to-codex/SKILL.md` exists. Back up a previous installation before replacing it.

## Use

Use the desktop app in the intended account. Replace the paths in these examples. Keep the original export and use a new private destination. The folder name becomes the project name.

```text
$chatgpt-to-codex Preview ~/Downloads/chatgpt-export.zip with ~/Documents/ChatGPT-History as the destination. Show counts and issues only. Do not import yet.
```

```text
$chatgpt-to-codex Restore ~/Downloads/chatgpt-export.zip into ~/Documents/ChatGPT-History. Verify project membership in the desktop app and report the batch ID.
```

The skill also accepts extracted folders and conversations.json. A standalone JSON file may lack attachments. Alternate branches are saved locally as text. Ask for an isolated import to test without adding any threads to the active account. A full test still writes private copies to disk.

The importer uses local Codex history internals. Desktop project assignment needs the host's project tools. Recheck compatibility after upgrading Codex. Importing does not start model turns. Resuming a thread can send its history to the selected model. Keep exports, transcripts, local databases and secrets out of public issues.

To undo a batch, ask the skill to preview rollback for the destination and batch ID first. Changed threads are protected. Rollback retains the project folder and its backup files.

[MIT license](../LICENSE) · [简体中文](../README.md)
