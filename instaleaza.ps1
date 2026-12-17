# 3Dprint mcp - instalare pe Windows.
#
# Pune tot ce lipseste: Git, Python 3.11, OrcaSlicer 2.5.4 si Claude Code (prin winget), apoi
# descarca MCP-ul, ii face mediul Python, aduce profilurile Bambu potrivite versiunii OrcaSlicer,
# il inregistreaza la Claude Code si ruleaza proba.
#
# Dintr-o singura comanda, in PowerShell:
#     irm https://raw.githubusercontent.com/raduandrei-source/3Dprint-mcp/main/instaleaza.ps1 | iex
#
# Cu alt folder decat %USERPROFILE%\3Dprint-mcp:
#     & ([scriptblock]::Create((irm https://raw.githubusercontent.com/raduandrei-source/3Dprint-mcp/main/instaleaza.ps1))) -Folder "D:\3Dprint-mcp"
#
# Din depozitul deja descarcat:
#     powershell -ExecutionPolicy Bypass -File instaleaza.ps1
#
# Se poate rula din nou oricand: sare peste ce e deja instalat.
param(
    [string]$Folder = "",
    [switch]$FaraProba,
    [switch]$FaraClaude
)

$EapVechi = $ErrorActionPreference
$ErrorActionPreference = "Stop"
try {
$Depozit = "https://github.com/raduandrei-source/3Dprint-mcp.git"
$OrcaImplicit = "2.5.4"

function Write-Pas([string]$t) { Write-Host "`n== $t" -ForegroundColor Cyan }
function Write-Ok([string]$t) { Write-Host "   $t" -ForegroundColor Green }
function Write-Info([string]$t) { Write-Host "   $t" }

function Update-CaleSistem {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User") + ";" +
                (Join-Path $env:USERPROFILE ".local\bin")
}

function Invoke-Nativ([string]$ce, [scriptblock]$cmd) {
    & $cmd
    if ($LASTEXITCODE -ne 0) { throw "$ce a esuat (cod $LASTEXITCODE)." }
}

function Install-Winget([string]$id, [string[]]$extra = @()) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "Lipseste winget. Instaleaza 'App Installer' din Microsoft Store, apoi ruleaza din nou."
    }
    Write-Info "instalez $id prin winget..."
    Invoke-Nativ "Instalarea $id" { winget install --id $id -e --silent --accept-package-agreements --accept-source-agreements @extra }
    Update-CaleSistem
}

function Get-VersiuneOrca {
    $chei = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
            'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
            'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*'
    $o = Get-ItemProperty $chei -ErrorAction SilentlyContinue |
         Where-Object { $_.DisplayName -eq "OrcaSlicer" } | Select-Object -First 1
    if ($o -and $o.DisplayVersion -match '^\d+\.\d+\.\d+') { return $Matches[0] }
    return $null
}

function Get-CaleOrca {
    foreach ($c in @("$env:ProgramFiles\OrcaSlicer\orca-slicer.exe", "${env:ProgramFiles(x86)}\OrcaSlicer\orca-slicer.exe",
                     "$env:LOCALAPPDATA\Programs\OrcaSlicer\orca-slicer.exe")) {
        if ($c -and (Test-Path $c)) { return $c }
    }
    return $null
}

if ($env:OS -ne "Windows_NT") { throw "3Dprint mcp merge doar pe Windows." }
Update-CaleSistem

# ------------------------------------------------------------------ programele
Write-Pas "Git"
if (Get-Command git -ErrorAction SilentlyContinue) { Write-Ok "exista" } else { Install-Winget "Git.Git" }

Write-Pas "Python 3.11"
$py = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    $py = (& py -3.11 -c "import sys; print(sys.executable)" 2>$null)
    if ($LASTEXITCODE -ne 0) { $py = $null }
}
if (-not $py) {
    Install-Winget "Python.Python.3.11"
    $py = (& py -3.11 -c "import sys; print(sys.executable)")
    if ($LASTEXITCODE -ne 0 -or -not $py) { throw "Python 3.11 s-a instalat, dar nu il gasesc. Deschide un terminal nou si ruleaza din nou." }
}
Write-Ok $py

Write-Pas "OrcaSlicer"
$orca = Get-CaleOrca
if (-not $orca) {
    Install-Winget "SoftFever.OrcaSlicer" @("--version", $OrcaImplicit)
    $orca = Get-CaleOrca
    if (-not $orca) { throw "OrcaSlicer s-a instalat, dar nu gasesc orca-slicer.exe." }
}
$orcaVer = Get-VersiuneOrca
if (-not $orcaVer) { $orcaVer = $OrcaImplicit; Write-Info "nu gasesc versiunea in registru, presupun $orcaVer" }
Write-Ok "$orca (versiunea $orcaVer)"
if ($orcaVer -ne $OrcaImplicit) {
    Write-Host "   Atentie: MCP-ul a fost incercat cu OrcaSlicer $OrcaImplicit; aduc profilurile versiunii $orcaVer." -ForegroundColor Yellow
}

if (-not $FaraClaude) {
    Write-Pas "Claude Code"
    if (Get-Command claude -ErrorAction SilentlyContinue) { Write-Ok "exista" }
    else {
        Install-Winget "Anthropic.ClaudeCode"
        if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
            throw "Claude Code s-a instalat, dar comanda 'claude' nu e inca vizibila. Deschide un terminal nou si ruleaza din nou."
        }
    }
}

# ------------------------------------------------------------------ MCP-ul
Write-Pas "3Dprint mcp"
if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot "server.py"))) {
    $rad = $PSScriptRoot
    Write-Ok "folosesc depozitul din $rad"
} else {
    $rad = if ($Folder) { $Folder } else { Join-Path $env:USERPROFILE "3Dprint-mcp" }
    if (Test-Path (Join-Path $rad ".git")) {
        Invoke-Nativ "Actualizarea depozitului" { git -C $rad pull --ff-only }
        Write-Ok "actualizat in $rad"
    } elseif ((Test-Path $rad) -and (Get-ChildItem $rad -Force | Select-Object -First 1)) {
        throw "Folderul $rad exista si nu e gol. Alege altul cu -Folder."
    } else {
        Invoke-Nativ "Descarcarea depozitului" { git clone $Depozit $rad }
        Write-Ok "descarcat in $rad"
    }
}
Set-Location $rad

Write-Pas "Mediul Python si bibliotecile"
$vpy = Join-Path $rad ".venv\Scripts\python.exe"
if (-not (Test-Path $vpy)) { Invoke-Nativ "Crearea mediului Python" { & $py -m venv (Join-Path $rad ".venv") } }
Invoke-Nativ "Instalarea bibliotecilor" { & $vpy -m pip install --disable-pip-version-check -q -r (Join-Path $rad "requirements.txt") }
Write-Ok "gata"

Write-Pas "Profilurile Bambu din OrcaSlicer $orcaVer"
$sursa = Join-Path $rad "profile\_sursa"
$eticheta = "v$orcaVer"
if (Test-Path (Join-Path $sursa ".git")) {
    Invoke-Nativ "Aducerea profilurilor" { git -C $sursa fetch --depth 1 origin tag $eticheta }
    Invoke-Nativ "Schimbarea versiunii profilurilor" { git -c advice.detachedHead=false -C $sursa checkout -q $eticheta }
} else {
    Invoke-Nativ "Descarcarea profilurilor" { git -c advice.detachedHead=false clone -q --depth 1 --branch $eticheta --filter=blob:none --sparse https://github.com/OrcaSlicer/OrcaSlicer.git $sursa }
    Invoke-Nativ "Alegerea profilurilor Bambu" { git -C $sursa sparse-checkout set --no-cone /resources/profiles/BBL/ /resources/profiles/BBL.json }
}
Write-Ok $sursa

Write-Pas "Configurarea"
$cfg = Join-Path $rad "config.json"
if (-not (Test-Path $cfg)) { Copy-Item (Join-Path $rad "config.exemplu.json") $cfg; Write-Ok "config.json creat din config.exemplu.json" }
else { Write-Ok "config.json exista, il pastrez" }
$c = Get-Content $cfg -Raw -Encoding UTF8 | ConvertFrom-Json
if ($c.orca_cale -ne $orca) {
    $text = (Get-Content $cfg -Raw -Encoding UTF8) -replace '("orca_cale"\s*:\s*)"[^"]*"', ('$1' + ($orca | ConvertTo-Json))
    [IO.File]::WriteAllText($cfg, $text, (New-Object Text.UTF8Encoding $false))
    Write-Ok "orca_cale = $orca"
}

if (-not $FaraClaude) {
    Write-Pas "Inregistrarea la Claude Code"
    $server = Join-Path $rad "server.py"
    & claude mcp get print *> $null
    if ($LASTEXITCODE -eq 0) { & claude mcp remove print -s user *> $null }
    Invoke-Nativ "Inregistrarea MCP-ului" { claude mcp add print -s user -- $vpy $server }
    Write-Ok "MCP-ul 'print' e inregistrat"
}

if (-not $FaraProba) {
    Write-Pas "Proba (o arcada de test trecuta prin toate uneltele, mai putin imprimanta)"
    $env:PYTHONIOENCODING = "utf-8"
    & $vpy (Join-Path $rad "teste\proba.py") *> (Join-Path $env:TEMP "3dprint-mcp-proba.txt")
    if ($LASTEXITCODE -ne 0) { throw "Proba a esuat. Vezi $env:TEMP\3dprint-mcp-proba.txt" }
    Write-Ok "a trecut"
}

Write-Host "`nGata. Deschide o sesiune noua de Claude Code si da-i calea spre un STL." -ForegroundColor Green
Write-Host "Pentru imprimanta in retea: trece IP-ul, numarul de serie si codul de acces in $cfg (la 'bambu')."
Write-Host "Ghidul: https://raduandrei-source.github.io/3Dprint-mcp/"
} finally {
    $ErrorActionPreference = $EapVechi
}
