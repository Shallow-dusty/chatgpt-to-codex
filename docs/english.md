# ChatGPT to Codex

Restore a ChatGPT export into a local Codex desktop project, with a separate resumable thread for each conversation. This experimental community skill requires the native Codex CLI and either Windows x64 with Python 3.13+ or macOS with Python 3.11+. Python dependencies are limited to the standard library.

## Install

Paste this line into Codex to install the pinned release.

```text
$skill-installer Install https://github.com/Shallow-dusty/chatgpt-to-codex/tree/v0.3.1/skills/chatgpt-to-codex
```

For a manual installation, download the [v0.3.1 ZIP](https://github.com/Shallow-dusty/chatgpt-to-codex/releases/download/v0.3.1/chatgpt-to-codex-v0.3.1.zip), verify its checksum against [SHA256SUMS](https://github.com/Shallow-dusty/chatgpt-to-codex/releases/download/v0.3.1/SHA256SUMS) and extract it into the skills folder in your Codex home. Back up any previous installation first. Check that doctor reports skill version 0.3.1.

Start a new chat after installation. Restart Codex if the skill is missing. Check compatibility with a synthetic local import before using a personal archive.

On Windows, use native PowerShell and a new local folder. The PowerShell entrypoint probes Python 3.13+ installations, skips broken launchers and falls back to the registered Microsoft Store Codex package if the CLI is missing from PATH. Avoid mixing WSL and Windows paths.

```powershell
$CodexHome = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $HOME '.codex' }
$Restore = Join-Path $CodexHome 'skills\chatgpt-to-codex\scripts\restore.ps1'
& $Restore doctor
& $Restore probe
```

The doctor output includes local paths. Redact them before sharing. Discovery does not install software or change PATH. If script execution is restricted, run `scripts/restore.py` with a known Python 3.13+ executable. Codex discovery still works.

On macOS run the following command.

```sh
python3 "${CODEX_HOME:-$HOME/.codex}/skills/chatgpt-to-codex/scripts/restore.py" probe
```

## Adopt an existing project

For projects with the legacy Chinese manifest, snapshots and transcripts, use the original complete export with `adopt --source EXPORT --target PROJECT --live`. Include `--nested` for a nested backup. After checking the preview, repeat with `--execute --expect PLAN`. All original IDs and files remain in place. Adoption cannot authorize deletion of pre-existing threads.

Verify the IDs and replay `plan --sync` on the same archive before switching to future exports. Later changes receive new version IDs. Retain the original files, project path and the receipt database under CODEX_HOME. A missing source conversation does not delete its local history.

## Updates and recovery

Use `--strict` on both plan and apply to reject recognized leftover markers. Review the complete local report under `reports/`. Formulas and code are handled separately, images reference local files and interactive cards become static text. Keep the restored project in its original location.

Use `plan --sync` and `apply --sync` with the same source, destination and mode. Changed records receive new IDs and previous versions are archived. Local edits are protected. Rollback restores prior IDs for updates. Use `inspect` to compare saved and displayed histories. A single `--repair-display ID` with sync allows a checked replacement. Use `refresh --thread ID` only for a stale desktop view after checking the underlying history.

For live transitions, the host must process authorized `host_actions` in order. Run `recover --execute` after each stage, including while the refreshed thread is archived. Recheck ID, project and visible contents. An exit code of 1 can mean pending host actions. The CLI cannot attest to a visible window.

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
