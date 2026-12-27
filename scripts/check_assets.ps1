# Check AIDD_CADD_Workbench.exe (and optional payload env zips) against SHA256SUMS.txt
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$sums = Join-Path $root "SHA256SUMS.txt"
if (-not (Test-Path -LiteralPath $sums -PathType Leaf)) {
    Write-Host "[ERROR] SHA256SUMS.txt not found in $root"
    exit 1
}
$lines = Get-Content -LiteralPath $sums -Encoding UTF8 | Where-Object { $_ -match "^\s*[0-9a-fA-F]{64}\s+" }
$ok = $true
$absent = 0
Write-Host "Repo root: $root"
foreach ($ln in $lines) {
    if ($ln -match "^\s*([0-9a-fA-F]{64})\s+(.+?)\s*$") {
        $want = $Matches[1].ToLower()
        $rel = $Matches[2]
        $path = Join-Path $root ($rel -replace "/", "\")
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            $got = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLower()
            $mb = (Get-Item -LiteralPath $path).Length / 1MB
            if ($got -eq $want) {
                Write-Host ("[OK]       {0}  ({1:N1} MB)" -f $rel, $mb)
            } else {
                Write-Host ("[MISMATCH] {0}" -f $rel)
                Write-Host ("           expected {0}" -f $want)
                Write-Host ("           got      {0}" -f $got)
                $ok = $false
            }
        } elseif ($rel -like "payload/*") {
            Write-Host ("[ABSENT]   {0}  (optional env zip; not published in this repo)" -f $rel)
            $absent++
        } else {
            Write-Host ("[MISSING]  {0}" -f $rel)
            Write-Host "           Download AIDD_CADD_Workbench.exe from the GitHub Release page and put it in the repo root."
            $ok = $false
        }
    }
}
Write-Host ""
if ($ok) {
    Write-Host "Main exe check PASSED."
} else {
    Write-Host "Check FAILED. Fix the files above and run again."
}
if ($absent -gt 0) {
    Write-Host ("Note: {0} env zip(s) not present in payload\ - environments are NOT uploaded to GitHub." -f $absent)
    Write-Host "      Full install needs the 3 env zips in payload\ (then run the one-click installer bat),"
    Write-Host "      or existing env folders under %LOCALAPPDATA%\AIDD_CADD\envs\ (aidd_cadd / pymol_render / md_env)."
}
if ($ok) { exit 0 } else { exit 1 }
