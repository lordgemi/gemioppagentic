# NAG-Translate installer for a fresh Windows PC.
#
# One line, in PowerShell:
#   powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/lordgemi/gemioppagentic/main/install.ps1 | iex"
# or download the repo and double-click install.bat.
#
# What it does (every step is skipped when already done, so re-running repairs):
#   1. downloads NAG-Translate into %LOCALAPPDATA%\GemiOppagentic
#   2. finds Python 3.11, or puts a private copy inside the app folder
#   3. installs the Python packages (exact versions in requirements.txt)
#   4. installs Ollama, sets its speed settings, downloads the AI models (~16 GB)
#   5. adds NAG-Translate shortcuts to the Desktop and Start Menu
param(
    [string]$InstallDir = "",
    [string]$Source = "",          # install from a local folder instead of GitHub (testing)
    [switch]$NoShortcut,
    [switch]$SkipModels,
    [switch]$PrivatePython,         # always use a private Python, even if 3.11 is installed
    [switch]$NoPause                # don't wait for Enter after an error (automation)
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"      # Invoke-WebRequest is 10x slower with the bar
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo = "lordgemi/gemioppagentic"
$PyVersion = "3.11.9"

function Step($text) { Write-Host ""; Write-Host "==> $text" -ForegroundColor Cyan }

if (-not $InstallDir) {
    if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot "main.py")) -and -not $Source) {
        $InstallDir = $PSScriptRoot                 # run from a downloaded copy: install in place
    } else {
        $InstallDir = Join-Path $env:LOCALAPPDATA "NAG-Translate"
    }
}
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
try { Start-Transcript -Path (Join-Path $InstallDir "install.log") -Force | Out-Null } catch { }
# Any error: say what failed and keep the window open so it can be read.
trap {
    Write-Host ""
    Write-Host "Install failed: $_" -ForegroundColor Red
    Write-Host "Run it again to resume; finished steps are skipped. Log: $(Join-Path $InstallDir 'install.log')"
    try { Stop-Transcript | Out-Null } catch { }
    if (-not $NoPause) { Read-Host "Press Enter to close" | Out-Null }
    exit 1
}
Write-Host "NAG-Translate will be installed in: $InstallDir"

# ----- 1. app files ---------------------------------------------------------
$keep = @("/XD", ".venv", "runtime", "channels", "__pycache__", "/XF", "settings.json", "review_log.jsonl", "install.log")
if ($Source) {
    Step "Copying NAG-Translate from $Source"
    robocopy $Source $InstallDir /E /NFL /NDL /NJH /NJS /NP @keep | Out-Null
} elseif (-not (Test-Path (Join-Path $InstallDir "main.py")) -or $InstallDir -ne $PSScriptRoot) {
    Step "Downloading NAG-Translate"
    $zip = Join-Path $env:TEMP "gemioppagentic.zip"
    $tmp = Join-Path $env:TEMP "gemioppagentic_src"
    Invoke-WebRequest -UseBasicParsing "https://github.com/$Repo/archive/refs/heads/main.zip" -OutFile $zip
    if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
    Expand-Archive -Force $zip $tmp
    $src = (Get-ChildItem $tmp -Directory | Select-Object -First 1).FullName
    # Never touches settings.json, the learned glossaries or the Python env.
    robocopy $src $InstallDir /E /NFL /NDL /NJH /NJS /NP @keep | Out-Null
    Remove-Item -Recurse -Force $tmp, $zip
    # Record which version this is, so the app's update button knows.
    try {
        $sha = (Invoke-RestMethod -UseBasicParsing "https://api.github.com/repos/$Repo/commits/main").sha
        if ($sha) { "{""sha"": ""$sha""}" | Set-Content -Encoding ascii (Join-Path $InstallDir "installed_version.json") }
    } catch { }
}
if (-not (Test-Path (Join-Path $InstallDir "main.py"))) { throw "download failed: main.py is missing in $InstallDir" }

# ----- 2. Python 3.11 -------------------------------------------------------
Step "Checking Python $PyVersion"
$python = $null
if (-not $PrivatePython) {
    try {
        $found = & py -3.11 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $found) { $python = $found.Trim() }
    } catch { }
}
$private = Join-Path $InstallDir "runtime\python.exe"
if (-not $python -and (Test-Path $private)) { $python = $private }
if (-not $python) {
    # The official CPython build from NuGet: a plain zip with pip and venv,
    # no installer, no PATH or registry changes, nothing to clash with.
    Write-Host "Downloading a private Python $PyVersion (about 15 MB)..."
    $nupkg = Join-Path $env:TEMP "python-$PyVersion.zip"
    $tmp = Join-Path $env:TEMP "python-$PyVersion"
    Invoke-WebRequest -UseBasicParsing "https://www.nuget.org/api/v2/package/python/$PyVersion" -OutFile $nupkg
    if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
    Expand-Archive -Force $nupkg $tmp
    $rt = Join-Path $InstallDir "runtime"
    if (Test-Path $rt) { Remove-Item -Recurse -Force $rt }
    Move-Item (Join-Path $tmp "tools") $rt
    Remove-Item -Recurse -Force $tmp, $nupkg
    $python = $private
}
Write-Host "Using Python: $python"

# ----- 3. packages ----------------------------------------------------------
$venvPy = Join-Path $InstallDir ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Step "Creating the Python environment"
    & $python -m venv (Join-Path $InstallDir ".venv")
    if ($LASTEXITCODE -ne 0) { throw "could not create the Python environment" }
}
Step "Installing Python packages (about 1.5 GB the first time)"
& $venvPy -m pip install --disable-pip-version-check -q --upgrade pip
& $venvPy -m pip install --disable-pip-version-check -q -r (Join-Path $InstallDir "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "package install failed (see the messages above)" }

# ----- 4. Ollama, its settings and the models -------------------------------
if (-not $SkipModels) {
    Step "Installing Ollama and downloading the AI models (about 16 GB, the first time only)"
    Push-Location $InstallDir
    try {
        & $venvPy -c "import sys; sys.path.insert(0, '.'); import bootstrap; bootstrap.run(lambda m: print('   ' + m, flush=True))"
        if ($LASTEXITCODE -ne 0) { throw "Ollama/model setup failed (see above). Re-run the installer to resume." }
    } finally { Pop-Location }
}

# ----- 5. shortcuts ---------------------------------------------------------
if (-not $NoShortcut) {
    Step "Adding shortcuts"
    $shell = New-Object -ComObject WScript.Shell
    $targets = @([Environment]::GetFolderPath("Desktop"),
                 (Join-Path ([Environment]::GetFolderPath("Programs")) ""))
    foreach ($dir in $targets) {
        $lnk = $shell.CreateShortcut((Join-Path $dir "NAG-Translate.lnk"))
        $lnk.TargetPath = Join-Path $InstallDir ".venv\Scripts\pythonw.exe"
        $lnk.Arguments = "`"$(Join-Path $InstallDir 'main.py')`""
        $lnk.WorkingDirectory = $InstallDir
        $lnk.Description = "NAG-Translate - agentic live-chat translator"
        $ico = Join-Path $InstallDir "assets\nag.ico"
        if (Test-Path $ico) { $lnk.IconLocation = "$ico,0" }
        $lnk.Save()
        # Same app ID as the running app: one taskbar button for pin + window.
        try { & (Join-Path $InstallDir "set_shortcut_appid.ps1") -Shortcut (Join-Path $dir "NAG-Translate.lnk") | Out-Null } catch { }
    }
}

try { Stop-Transcript | Out-Null } catch { }
Step "Done. Start NAG-Translate from the Desktop or Start Menu shortcut."
Write-Host "   (or run: `"$(Join-Path $InstallDir '.venv\Scripts\python.exe')`" `"$(Join-Path $InstallDir 'main.py')`")"
