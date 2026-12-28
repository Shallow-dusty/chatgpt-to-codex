# Windows PowerShell 5.1 and PowerShell 7. No profile, PATH or registry writes.
$ErrorActionPreference = 'Stop'
$seen = @{}
function Test-Interpreter([string]$File, [string]$Selector = '') {
    if (-not $File -or -not [IO.Path]::IsPathRooted($File) -or
        $File -match '\\Microsoft\\WindowsApps\\python(3)?\.exe$' -or
        -not [IO.File]::Exists($File)) { return }
    $key = "$File|$Selector"
    if ($seen.ContainsKey($key)) { return }
    $seen[$key] = $true
    $proc = New-Object System.Diagnostics.Process
    try {
        # Probe the real interpreter. A broken shim may exist and return exit code 0.
        $proc.StartInfo.FileName = $File
        $proc.StartInfo.Arguments = $Selector + ' -I -B -c "import sys,json;print(json.dumps([sys.version_info.major,sys.version_info.minor,sys.executable]))"'
        $proc.StartInfo.UseShellExecute = $false
        $proc.StartInfo.CreateNoWindow = $true
        $proc.StartInfo.RedirectStandardOutput = $true
        $proc.StartInfo.RedirectStandardError = $true
        $proc.StartInfo.EnvironmentVariables['PYTHON_MANAGER_AUTOMATIC_INSTALL'] = 'false'
        $proc.StartInfo.EnvironmentVariables.Remove('PYLAUNCHER_ALLOW_INSTALL')
        [void]$proc.Start()
        $stdout = $proc.StandardOutput.ReadToEndAsync()
        $stderr = $proc.StandardError.ReadToEndAsync()
        if (-not $proc.WaitForExit(5000)) { $proc.Kill(); return }
        if ($proc.ExitCode -ne 0 -or -not $stdout.Wait(1500)) { return }
        $info = ConvertFrom-Json -InputObject $stdout.Result
        if ($info.Count -eq 3 -and $info[0] -eq 3 -and $info[1] -ge 13 -and
            [IO.Path]::IsPathRooted($info[2]) -and [IO.File]::Exists($info[2])) {
            return [string]$info[2]
        }
    } catch {
        # Move on without logging raw shim output or environment data.
        return
    } finally { $proc.Dispose() }
}

function Find-Python {
    foreach ($name in 'python.exe','python3.exe','py.exe') {
        foreach ($candidate in @(Get-Command -Name $name -CommandType Application -All -ErrorAction SilentlyContinue)) {
            if (-not $candidate) { continue }
            if ($name -eq 'py.exe') {
                $found = Test-Interpreter $candidate.Source '-3'
            } else {
                $found = Test-Interpreter $candidate.Source
            }
            if ($found) { return $found }
        }
    }
    # PEP 514 registrations, including per-user python.org installs.
    foreach ($key in 'HKCU:\Software\Python\PythonCore','HKLM:\Software\Python\PythonCore') {
        foreach ($version in (Get-ChildItem -LiteralPath $key -ErrorAction SilentlyContinue | Sort-Object PSChildName -Descending)) {
            $install = Get-Item -LiteralPath ($version.PSPath + '\InstallPath') -ErrorAction SilentlyContinue
            if ($install) {
                $exe = $install.GetValue('ExecutablePath')
                if (-not $exe -and $install.GetValue('')) { $exe = Join-Path $install.GetValue('') 'python.exe' }
                $found = Test-Interpreter $exe
                if ($found) { return $found }
            }
        }
    }
    # Scoop may be installed on any drive. Look next to its shims, not at a fixed drive.
    $roots = @($env:SCOOP, $env:SCOOP_GLOBAL, "$HOME\scoop", "$env:ProgramData\scoop")
    foreach ($entry in ($env:PATH -split ';')) {
        $entry = $entry.Trim('"').TrimEnd('\')
        if ($entry -match '^[a-zA-Z]:\\.+\\shims$') { $roots += [IO.Path]::GetDirectoryName($entry) }
    }
    $patterns = @()
    foreach ($base in $roots) {
        if ($base -and [IO.Path]::IsPathRooted($base)) {
            $patterns += [System.Management.Automation.WildcardPattern]::Escape($base) + '\apps\python*\*\python.exe'
        }
    }
    $patterns += @("$env:LOCALAPPDATA\Programs\Python\Python*\python.exe",
                   "$env:LOCALAPPDATA\Python\pythoncore-*\python.exe",
                   "$env:ProgramFiles\Python*\python.exe",
                   "$env:APPDATA\uv\python\cpython-*-windows-*\python.exe")
    if ($env:UV_PYTHON_INSTALL_DIR) { $patterns += [System.Management.Automation.WildcardPattern]::Escape($env:UV_PYTHON_INSTALL_DIR) + '\cpython-*-windows-*\python.exe' }
    foreach ($pattern in $patterns) {
        foreach ($exe in (Get-ChildItem -Path $pattern -File -ErrorAction SilentlyContinue | Sort-Object FullName -Descending)) {
            $found = Test-Interpreter $exe.FullName
            if ($found) { return $found }
        }
    }
}

$interpreter = Find-Python
if (-not $interpreter) {
    [Console]::Error.WriteLine('No usable Python 3.13+ found. Install Python for Windows, or run restore.py with a known Python 3.13+ interpreter.')
    exit 2
}
& $interpreter -E -s -B (Join-Path $PSScriptRoot 'restore.py') @args
exit $LASTEXITCODE
