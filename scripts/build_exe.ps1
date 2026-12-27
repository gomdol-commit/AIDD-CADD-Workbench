<#
Rebuild desktop_app\dist\AIDD_CADD_Workbench.exe (slim v0.12.0 build).

Same recipe as the round-39 build: temporarily hide the conda env's
PySide6/shiboken6 packages and Qt DLLs, point qt6.conf at desktop_app\_vendor,
run PyInstaller with PYTHONPATH=_vendor, then restore everything.

Requires:
  - envs\aidd_cadd       (Python 3.11 + PyInstaller)  [-EnvDir]
  - desktop_app\_vendor  (PySide6 6.8.1 runtime + bin\vina.exe; not in git)

Usage (from the repo root):
  scripts\build_exe.ps1
  scripts\build_exe.ps1 -EnvDir "D:\some\envs\aidd_cadd"
#>
param(
    [string]$EnvDir = "",
    [string]$AppDir = ""
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
if ([string]::IsNullOrWhiteSpace($AppDir)) { $AppDir = Join-Path $repo "desktop_app" }
if ([string]::IsNullOrWhiteSpace($EnvDir)) { $EnvDir = Join-Path $env:LOCALAPPDATA "AIDD_CADD\envs\aidd_cadd" }

if (-not (Test-Path -LiteralPath $AppDir -PathType Container)) { throw "App directory not found: $AppDir" }
$AppDir = (Resolve-Path -LiteralPath $AppDir).Path
if (-not (Test-Path -LiteralPath $EnvDir -PathType Container)) { throw "Build env not found: $EnvDir" }
$EnvDir = (Resolve-Path -LiteralPath $EnvDir).Path

$vendor = Join-Path $AppDir "_vendor"
if (-not (Test-Path -LiteralPath (Join-Path $vendor "PySide6") -PathType Container)) {
    throw "Missing $vendor\PySide6 (PySide6 6.8.1 runtime, not in git). See the packaging notes doc."
}
if (-not (Test-Path -LiteralPath (Join-Path $vendor "bin\vina.exe") -PathType Leaf)) {
    throw "Missing $vendor\bin\vina.exe (AutoDock Vina, not in git). See the packaging notes doc."
}
$python = Join-Path $EnvDir "python.exe"
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Missing $python" }

$site = Join-Path $EnvDir "Lib\site-packages"
$binDir = Join-Path $EnvDir "Library\bin"
$movedDirs = New-Object System.Collections.ArrayList
$movedDlls = New-Object System.Collections.ArrayList
$confFiles = @((Join-Path $EnvDir "qt6.conf"), (Join-Path $binDir "qt6.conf"))
$confBackup = @{}
foreach ($cf in $confFiles) {
    if (Test-Path -LiteralPath $cf -PathType Leaf) { $confBackup[$cf] = [IO.File]::ReadAllBytes($cf) }
}
$oldPythonPath = $env:PYTHONPATH
$oldNoUserSite = $env:PYTHONNOUSERSITE
$logPath = Join-Path $env:TEMP ("aidd_build_" + (Get-Date -Format "yyyyMMdd_HHmmss") + ".log")
$exitCode = 1
$failed = $false
try {
    foreach ($name in @("PySide6", "shiboken6")) {
        $src = Join-Path $site $name
        $dst = $src + "_condaorig"
        if ((Test-Path -LiteralPath $src -PathType Container) -and -not (Test-Path -LiteralPath $dst)) {
            Rename-Item -LiteralPath $src -NewName ($name + "_condaorig")
            [void]$movedDirs.Add(@($src, $dst))
        }
    }
    foreach ($dll in (Get-ChildItem -LiteralPath $binDir -Filter "*.dll" -File | Sort-Object Name)) {
        $low = $dll.Name.ToLower()
        if ($low.StartsWith("qt6") -or $low.StartsWith("pyside6") -or $low.StartsWith("shiboken6")) {
            $bak = $dll.FullName + ".aiddbak"
            if (-not (Test-Path -LiteralPath $bak)) {
                Rename-Item -LiteralPath $dll.FullName -NewName ($dll.Name + ".aiddbak")
                [void]$movedDlls.Add(@($dll.FullName, $bak))
            }
        }
    }
    $vendorPosix = ($vendor -replace "\\", "/") + "/PySide6"
    $qtConf = "[Paths]`nPrefix = $vendorPosix`nPlugins = $vendorPosix/plugins`nTranslations = $vendorPosix/translations`nQmlImports = $vendorPosix/qml`n"
    foreach ($cf in $confFiles) {
        [IO.File]::WriteAllText($cf, $qtConf, (New-Object System.Text.UTF8Encoding($false)))
    }
    Write-Host ("Hidden dirs: {0}, DLLs: {1}. Building..." -f $movedDirs.Count, $movedDlls.Count)
    $env:PYTHONPATH = $vendor
    $env:PYTHONNOUSERSITE = "1"
    Push-Location -LiteralPath $AppDir
    try {
        & $python -m PyInstaller "build.spec" --noconfirm *> $logPath
        $exitCode = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    Write-Host ("PyInstaller exit code: {0} (log: {1})" -f $exitCode, $logPath)
    if ($exitCode -ne 0) {
        Write-Host "---- Last 20 log lines ----"
        Get-Content -LiteralPath $logPath -Tail 20 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host $_ }
        throw "PyInstaller failed, see full log: $logPath"
    }
    $exe = Join-Path $AppDir "dist\AIDD_CADD_Workbench.exe"
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Build output not found: $exe" }
    $fi = Get-Item -LiteralPath $exe
    $sha = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLower()
    Write-Host ""
    Write-Host "Built: $exe"
    Write-Host ("Size : {0} bytes ({1:N1} MB)" -f $fi.Length, ($fi.Length / 1MB))
    Write-Host "SHA256: $sha"
    Write-Host "Next: copy it over AIDD_CADD_Workbench.exe in the repo root, then run --selftest (expect 80/80 PASS)."
} catch {
    $failed = $true
    Write-Host ("[ERROR] " + $_.Exception.Message)
} finally {
    foreach ($pair in $movedDlls) {
        $src = $pair[0]; $bak = $pair[1]
        if ((Test-Path -LiteralPath $bak) -and -not (Test-Path -LiteralPath $src)) {
            Rename-Item -LiteralPath $bak -NewName (Split-Path -Leaf $src)
        }
    }
    foreach ($pair in $movedDirs) {
        $src = $pair[0]; $bak = $pair[1]
        if ((Test-Path -LiteralPath $bak) -and -not (Test-Path -LiteralPath $src)) {
            Rename-Item -LiteralPath $bak -NewName (Split-Path -Leaf $src)
        }
    }
    foreach ($cf in $confFiles) {
        if ($confBackup.ContainsKey($cf)) { [IO.File]::WriteAllBytes($cf, $confBackup[$cf]) }
        elseif (Test-Path -LiteralPath $cf -PathType Leaf) { Remove-Item -LiteralPath $cf -Force }
    }
    $env:PYTHONPATH = $oldPythonPath
    $env:PYTHONNOUSERSITE = $oldNoUserSite
    $leftover = 0
    if (Test-Path -LiteralPath $site) { $leftover += @(Get-ChildItem -LiteralPath $site -Directory -Filter "*_condaorig" -ErrorAction SilentlyContinue).Count }
    if (Test-Path -LiteralPath $binDir) { $leftover += @(Get-ChildItem -LiteralPath $binDir -Filter "*.aiddbak" -ErrorAction SilentlyContinue).Count }
    Write-Host ("Restored env (leftover backups: {0})" -f $leftover)
}
if ($failed) { exit 1 }
exit 0
