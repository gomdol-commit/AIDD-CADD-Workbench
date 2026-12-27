param(
    [string]$Target = "",
    [switch]$NoLaunch
)

$ErrorActionPreference = "Stop"

$src = Split-Path -Parent $PSScriptRoot
$payload = $PSScriptRoot
$exeSrc = Join-Path $src "AIDD_CADD_Workbench.exe"
$zipAidd = Join-Path $payload "aidd_cadd_env.zip"
$zipPymol = Join-Path $payload "pymol_render_env.zip"
$zipMd = Join-Path $payload "md_env.zip"

if ([string]::IsNullOrWhiteSpace($Target)) {
    $Target = Join-Path $env:LOCALAPPDATA "AIDD_CADD"
}
$Target = [IO.Path]::GetFullPath($Target)

Write-Host "============================================================"
Write-Host "  AIDD工作台 - 一键安装"
Write-Host "============================================================"
Write-Host "安装来源：$src"
Write-Host "安装位置：$Target"
Write-Host ""

try {
    # ---- 1. 系统与源文件检查 ----
    if (-not [Environment]::Is64BitOperatingSystem) {
        throw "需要 64 位 Windows 系统。"
    }
    foreach ($f in @($exeSrc, $zipAidd, $zipPymol, $zipMd)) {
        if (-not (Test-Path -LiteralPath $f -PathType Leaf)) {
            throw "安装包缺少必要文件：$f"
        }
    }

    $tar = Join-Path $env:SystemRoot "System32\tar.exe"
    if (Test-Path -LiteralPath $tar -PathType Leaf) {
        Write-Host "解压工具：系统自带 tar.exe"
    } else {
        $tar = $null
        Write-Host "解压工具：PowerShell Expand-Archive（速度较慢）"
    }

    # ---- 2. 准备安装目录与空间检查 ----
    if (-not (Test-Path -LiteralPath $Target)) {
        New-Item -ItemType Directory -Path $Target -Force | Out-Null
    }
    if (-not (Test-Path -LiteralPath $Target -PathType Container)) {
        throw "无法创建安装目录：$Target"
    }

    $root = [IO.Path]::GetPathRoot($Target)
    if ($root -match '^[A-Za-z]:\\$') {
        $drive = Get-PSDrive -Name $root.Substring(0, 1) -ErrorAction SilentlyContinue
        if ($drive -and $drive.Free -ne $null) {
            $freeGB = [math]::Floor($drive.Free / 1GB)
            Write-Host "安装盘可用空间：$freeGB GB"
            if ($freeGB -lt 12) {
                throw "安装盘可用空间不足：当前 $freeGB GB，至少需要 12 GB。"
            }
        }
    }

    # ---- 3. 复制程序与说明 ----
    Write-Host "[1/6] 复制程序文件..."
    try {
        Copy-Item -LiteralPath $exeSrc -Destination (Join-Path $Target "AIDD_CADD_Workbench.exe") -Force
    } catch {
        throw "复制程序失败。若工作台正在运行，请先关闭后再安装。（$($_.Exception.Message)）"
    }
    foreach ($name in @("使用说明.md", "启动_兼容模式.bat")) {
        $from = Join-Path $src $name
        if (Test-Path -LiteralPath $from -PathType Leaf) {
            Copy-Item -LiteralPath $from -Destination (Join-Path $Target $name) -Force
        }
    }

    # ---- 4. 解压两个环境 ----
    function Expand-EnvZip([string]$zipPath, [string]$label) {
        Write-Host "正在解压 $label（文件较多，请稍等）..."
        if ($tar) {
            & $tar -xf $zipPath -C $Target
            if ($LASTEXITCODE -eq 0) { return }
            Write-Host "[提示] tar 解压失败，改用 PowerShell Expand-Archive..."
        }
        try {
            Expand-Archive -LiteralPath $zipPath -DestinationPath $Target -Force
        } catch {
            throw "解压 $label 失败：$($_.Exception.Message)"
        }
    }

    Write-Host "[2/6] 解压受体准备环境 aidd_cadd..."
    Expand-EnvZip $zipAidd "aidd_cadd"
    Write-Host "[3/6] 解压 PyMOL 渲染环境 pymol_render..."
    Expand-EnvZip $zipPymol "pymol_render"
    Write-Host "[4/6] 解压分子动力学环境 md_env..."
    Expand-EnvZip $zipMd "md_env"

    # ---- 5. 关键文件校验 ----
    Write-Host "[5/6] 校验安装文件..."
    $must = @(
        "AIDD_CADD_Workbench.exe",
        "envs\aidd_cadd\python.exe",
        "envs\aidd_cadd\Lib\site-packages\meeko\cli\mk_prepare_receptor.py",
        "envs\pymol_render\python.exe",
        "envs\pymol_render\Scripts\pymol.bat",
        "envs\md_env\python.exe"
    )
    foreach ($rel in $must) {
        $p = Join-Path $Target $rel
        if (-not (Test-Path -LiteralPath $p -PathType Leaf)) {
            throw "解压后缺少关键文件：$rel"
        }
    }

    # ---- 6. 安装后自检 ----
    Write-Host "[6/6] 运行安装后自检（约 20-60 秒）..."
    $report = Join-Path $env:APPDATA "AIDD_CADD_Workbench\selftest.txt"
    if (Test-Path -LiteralPath $report) {
        Remove-Item -LiteralPath $report -Force -ErrorAction SilentlyContinue
    }
    $exeDst = Join-Path $Target "AIDD_CADD_Workbench.exe"
    $proc = Start-Process -FilePath $exeDst -ArgumentList "--selftest" -Wait -PassThru
    if ($proc.ExitCode -ne 0) {
        throw "安装后自检进程返回错误码：$($proc.ExitCode)"
    }
    if (-not (Test-Path -LiteralPath $report -PathType Leaf)) {
        throw "未找到自检报告：$report"
    }
    $text = Get-Content -LiteralPath $report -Raw -Encoding UTF8
    if ($text -notmatch "EXE SELFTEST OK") { throw "自检报告末尾不是 EXE SELFTEST OK。" }
    if ($text -match "\[FAIL\]") { throw "自检报告存在 [FAIL] 项。" }
    if ($text -notmatch "receptor CLI ready \(portable python -m meeko\)") {
        throw "自检未确认可移植的受体准备入口。"
    }
    if ($text -notmatch ([regex]::Escape($Target) + "[\\/]envs[\\/]aidd_cadd[\\/]python\.exe")) {
        throw "自检显示受体准备未使用安装目录里的环境：$report"
    }
    if ($text -notmatch "md env packages import") {
        throw "自检未确认分子动力学环境（envs\md_env）。"
    }

    # ---- 7. 桌面快捷方式 ----
    try {
        $desktop = [Environment]::GetFolderPath("Desktop")
        $shortcutName = "AIDD工作台.lnk"
        $shortcutPath = Join-Path $desktop $shortcutName
        $ws = New-Object -ComObject WScript.Shell
        $sc = $ws.CreateShortcut($shortcutPath)
        $sc.TargetPath = $exeDst
        $sc.WorkingDirectory = $Target
        $sc.IconLocation = $exeDst + ",0"
        $sc.Description = "AIDD工作台"
        $sc.Save()
        Write-Host "桌面快捷方式已创建：$shortcutName"
        $oldShortcut = Join-Path $desktop "AIDD分子对接工作台.lnk"
        if (Test-Path -LiteralPath $oldShortcut) {
            Remove-Item -LiteralPath $oldShortcut -Force -ErrorAction SilentlyContinue
            Write-Host "已移除旧快捷方式：AIDD分子对接工作台.lnk"
        }
    } catch {
        Write-Host "[提示] 桌面快捷方式创建失败，可直接运行：$exeDst"
    }

    $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    @(
        "installed_at=$stamp",
        "install_dir=$Target",
        "package_src=$src",
        "selftest_report=$report"
    ) | Set-Content -LiteralPath (Join-Path $Target "install_info.txt") -Encoding UTF8

    Write-Host ""
    Write-Host "============================================================"
    Write-Host "  安装完成！"
    Write-Host "  安装位置：$Target"
    Write-Host "  桌面快捷方式：AIDD工作台"
    Write-Host "  自检结果：$report"
    Write-Host "============================================================"
    Write-Host ""

    if ($NoLaunch) {
        Write-Host "已按参数跳过自动启动。"
        exit 0
    }
    Write-Host "3 秒后启动工作台..."
    Start-Sleep -Seconds 3
    Start-Process -FilePath $exeDst -WorkingDirectory $Target
    exit 0
} catch {
    Write-Host ""
    Write-Host "[错误] $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "安装未完成；修复后请重新双击 一键安装.bat。"
    exit 1
}
