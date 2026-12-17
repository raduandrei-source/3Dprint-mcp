# 3Dprint mcp - installer for Windows.
#
# Installs whatever is missing: Git, Python 3.11, OrcaSlicer 2.5.4 and Claude Code (through winget),
# then downloads the MCP, creates its Python environment, fetches the Bambu profiles that match the
# OrcaSlicer version, registers it with Claude Code and runs the smoke test.
#
# In one command, in PowerShell:
#     irm https://raw.githubusercontent.com/raduandrei-source/3Dprint-mcp/main/install.ps1 | iex
#
# Into a folder other than %USERPROFILE%\3Dprint-mcp:
#     & ([scriptblock]::Create((irm https://raw.githubusercontent.com/raduandrei-source/3Dprint-mcp/main/install.ps1))) -Folder "D:\3Dprint-mcp"
#
# From a repository already downloaded:
#     powershell -ExecutionPolicy Bypass -File install.ps1
#
# It can be run again at any time: it skips what is already installed.
param(
    [string]$Folder = "",
    [switch]$NoTest,
    [switch]$NoClaude
)

$OldEap = $ErrorActionPreference
$ErrorActionPreference = "Stop"
try {
$Repo = "https://github.com/raduandrei-source/3Dprint-mcp.git"
$DefaultOrca = "2.5.4"

function Write-Step([string]$t) { Write-Host "`n== $t" -ForegroundColor Cyan }
function Write-Ok([string]$t) { Write-Host "   $t" -ForegroundColor Green }
function Write-Info([string]$t) { Write-Host "   $t" }

function Update-SystemPath {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User") + ";" +
                (Join-Path $env:USERPROFILE ".local\bin")
}

function Invoke-Native([string]$what, [scriptblock]$cmd) {
    & $cmd
    if ($LASTEXITCODE -ne 0) { throw "$what failed (code $LASTEXITCODE)." }
}

function Install-Winget([string]$id, [string[]]$extra = @()) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "winget is missing. Install 'App Installer' from the Microsoft Store, then run this again."
    }
    Write-Info "installing $id through winget..."
    Invoke-Native "Installing $id" { winget install --id $id -e --silent --accept-package-agreements --accept-source-agreements @extra }
    Update-SystemPath
}

function Get-OrcaVersion {
    $keys = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
            'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
            'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*'
    $o = Get-ItemProperty $keys -ErrorAction SilentlyContinue |
         Where-Object { $_.DisplayName -eq "OrcaSlicer" } | Select-Object -First 1
    if ($o -and $o.DisplayVersion -match '^\d+\.\d+\.\d+') { return $Matches[0] }
    return $null
}

function Get-OrcaPath {
    foreach ($c in @("$env:ProgramFiles\OrcaSlicer\orca-slicer.exe", "${env:ProgramFiles(x86)}\OrcaSlicer\orca-slicer.exe",
                     "$env:LOCALAPPDATA\Programs\OrcaSlicer\orca-slicer.exe")) {
        if ($c -and (Test-Path $c)) { return $c }
    }
    return $null
}

if ($env:OS -ne "Windows_NT") { throw "3Dprint mcp runs only on Windows." }
Update-SystemPath

# ------------------------------------------------------------------ programs
Write-Step "Git"
if (Get-Command git -ErrorAction SilentlyContinue) { Write-Ok "present" } else { Install-Winget "Git.Git" }

Write-Step "Python 3.11"
$py = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    $py = (& py -3.11 -c "import sys; print(sys.executable)" 2>$null)
    if ($LASTEXITCODE -ne 0) { $py = $null }
}
if (-not $py) {
    Install-Winget "Python.Python.3.11"
    $py = (& py -3.11 -c "import sys; print(sys.executable)")
    if ($LASTEXITCODE -ne 0 -or -not $py) { throw "Python 3.11 was installed but cannot be found. Open a new terminal and run this again." }
}
Write-Ok $py

Write-Step "OrcaSlicer"
$orca = Get-OrcaPath
if (-not $orca) {
    Install-Winget "SoftFever.OrcaSlicer" @("--version", $DefaultOrca)
    $orca = Get-OrcaPath
    if (-not $orca) { throw "OrcaSlicer was installed but orca-slicer.exe cannot be found." }
}
$orcaVer = Get-OrcaVersion
if (-not $orcaVer) { $orcaVer = $DefaultOrca; Write-Info "version not found in the registry, assuming $orcaVer" }
Write-Ok "$orca (version $orcaVer)"
if ($orcaVer -ne $DefaultOrca) {
    Write-Host "   Note: the MCP was tested with OrcaSlicer $DefaultOrca; fetching the profiles of version $orcaVer." -ForegroundColor Yellow
}

if (-not $NoClaude) {
    Write-Step "Claude Code"
    if (Get-Command claude -ErrorAction SilentlyContinue) { Write-Ok "present" }
    else {
        Install-Winget "Anthropic.ClaudeCode"
        if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
            throw "Claude Code was installed but the 'claude' command is not visible yet. Open a new terminal and run this again."
        }
    }
}

# ------------------------------------------------------------------ the MCP
Write-Step "3Dprint mcp"
if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot "server.py"))) {
    $root = $PSScriptRoot
    Write-Ok "using the repository in $root"
} else {
    $root = if ($Folder) { $Folder } else { Join-Path $env:USERPROFILE "3Dprint-mcp" }
    if (Test-Path (Join-Path $root ".git")) {
        Invoke-Native "Updating the repository" { git -C $root pull --ff-only }
        Write-Ok "updated in $root"
    } elseif ((Test-Path $root) -and (Get-ChildItem $root -Force | Select-Object -First 1)) {
        throw "The folder $root exists and is not empty. Choose another one with -Folder."
    } else {
        Invoke-Native "Downloading the repository" { git clone $Repo $root }
        Write-Ok "downloaded to $root"
    }
}
Set-Location $root

Write-Step "Python environment and libraries"
$vpy = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $vpy)) { Invoke-Native "Creating the Python environment" { & $py -m venv (Join-Path $root ".venv") } }
Invoke-Native "Installing the libraries" { & $vpy -m pip install --disable-pip-version-check -q -r (Join-Path $root "requirements.txt") }
Write-Ok "done"

Write-Step "Bambu profiles from OrcaSlicer $orcaVer"
$source = Join-Path $root "profiles\_source"
$tag = "v$orcaVer"
if (Test-Path (Join-Path $source ".git")) {
    Invoke-Native "Fetching the profiles" { git -C $source fetch --depth 1 origin tag $tag }
    Invoke-Native "Switching the profile version" { git -c advice.detachedHead=false -C $source checkout -q $tag }
} else {
    Invoke-Native "Downloading the profiles" { git -c advice.detachedHead=false clone -q --depth 1 --branch $tag --filter=blob:none --sparse https://github.com/OrcaSlicer/OrcaSlicer.git $source }
    Invoke-Native "Selecting the Bambu profiles" { git -C $source sparse-checkout set --no-cone /resources/profiles/BBL/ /resources/profiles/BBL.json }
}
Write-Ok $source

Write-Step "Configuration"
$cfg = Join-Path $root "config.json"
if (-not (Test-Path $cfg)) { Copy-Item (Join-Path $root "config.example.json") $cfg; Write-Ok "config.json created from config.example.json" }
else { Write-Ok "config.json exists, keeping it" }
$c = Get-Content $cfg -Raw -Encoding UTF8 | ConvertFrom-Json
if ($c.orca_path -ne $orca) {
    $text = (Get-Content $cfg -Raw -Encoding UTF8) -replace '("orca_path"\s*:\s*)"[^"]*"', ('$1' + ($orca | ConvertTo-Json))
    [IO.File]::WriteAllText($cfg, $text, (New-Object Text.UTF8Encoding $false))
    Write-Ok "orca_path = $orca"
}

if (-not $NoClaude) {
    Write-Step "Registering with Claude Code"
    $server = Join-Path $root "server.py"
    & claude mcp get print *> $null
    if ($LASTEXITCODE -eq 0) { & claude mcp remove print -s user *> $null }
    Invoke-Native "Registering the MCP" { claude mcp add print -s user -- $vpy $server }
    Write-Ok "the 'print' MCP is registered"
}

if (-not $NoTest) {
    Write-Step "Smoke test (a test arch through every tool except the printer)"
    $env:PYTHONIOENCODING = "utf-8"
    & $vpy (Join-Path $root "tests\smoke_test.py") *> (Join-Path $env:TEMP "3dprint-mcp-test.txt")
    if ($LASTEXITCODE -ne 0) { throw "The smoke test failed. See $env:TEMP\3dprint-mcp-test.txt" }
    Write-Ok "passed"
}

Write-Host "`nDone. Open a new Claude Code session and give it the path to an STL." -ForegroundColor Green
Write-Host "For the printer on the network: put its IP, serial number and access code in $cfg (under 'bambu')."
Write-Host "Guide: https://raduandrei-source.github.io/3Dprint-mcp/"
} finally {
    $ErrorActionPreference = $OldEap
}
