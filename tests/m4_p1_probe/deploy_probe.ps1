<#
.SYNOPSIS
    部署或卸载 M4-P1 独立 BNW 寻路探针 Mod（MODS/Civ5M4P1Probe）。
.DESCRIPTION
    默认在游戏 MODS 目录创建指向 tests/m4_p1_probe/probe_mod 的 NTFS 目录联接；
    传入 -ForceCopy 时改为物理拷贝；传入 -ClearCache 时清理 cache/Civ5*.db；
    传入 -Clean 时一键卸载 MODS/Civ5M4P1Probe，确保零污染回滚。
#>
param(
    [switch]$ForceCopy,
    [switch]$ClearCache,
    [switch]$Clean
)

$ErrorActionPreference = "Stop"

# 计算探针源码目录与游戏 MODS 目标目录
$ProbeRoot = $PSScriptRoot
$RepoRoot = Split-Path -Parent (Split-Path -Parent $ProbeRoot)
$Civ5UserRoot = Split-Path -Parent $RepoRoot
$SourceModDir = Join-Path $ProbeRoot "probe_mod"
$TargetModDir = Join-Path $Civ5UserRoot "MODS\Civ5M4P1Probe"

function Test-IsReparsePoint {
    param([string]$Path)
    if (-not (Test-Path $Path)) {
        return $false
    }
    $item = Get-Item -LiteralPath $Path -Force
    return [bool]($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)
}

function Clear-Civ5ModCache {
    param([string]$UserRoot)
    $cacheDir = Join-Path $UserRoot "cache"
    if (-not (Test-Path $cacheDir)) {
        return
    }
    $dbFiles = Get-ChildItem -Path $cacheDir -Filter "Civ5*.db" -File -ErrorAction SilentlyContinue
    foreach ($file in $dbFiles) {
        Remove-Item -LiteralPath $file.FullName -Force
        Write-Host "[Cache] 已清理缓存: $($file.Name)"
    }
}

if ($Clean) {
    if (Test-IsReparsePoint -Path $TargetModDir) {
        (Get-Item -LiteralPath $TargetModDir -Force).Delete()
        Write-Host "[Clean] 已移除探针目录联接: $TargetModDir"
    }
    elseif (Test-Path $TargetModDir) {
        Remove-Item -LiteralPath $TargetModDir -Recurse -Force
        Write-Host "[Clean] 已删除探针实体目录: $TargetModDir"
    }
    else {
        Write-Host "[Clean] 目标探针目录不存在，无需清理: $TargetModDir"
    }
    if ($ClearCache) {
        Clear-Civ5ModCache -UserRoot $Civ5UserRoot
    }
    exit 0
}

if (-not (Test-Path $SourceModDir)) {
    throw "未找到探针 Mod 源码目录: $SourceModDir"
}

if ($ForceCopy) {
    if (Test-IsReparsePoint -Path $TargetModDir) {
        (Get-Item -LiteralPath $TargetModDir -Force).Delete()
        Write-Host "[Deploy] 已移除原有目录联接: $TargetModDir"
    }
    if (-not (Test-Path $TargetModDir)) {
        New-Item -ItemType Directory -Path $TargetModDir -Force | Out-Null
    }
    & robocopy $SourceModDir $TargetModDir /MIR /R:2 /W:1 /NFL /NDL /NJH /NJS | Out-Null
    if ($LASTEXITCODE -ge 8) {
        throw "robocopy 同步失败，退出码: $LASTEXITCODE"
    }
    Write-Host "[Deploy] 已镜像同步探针 Mod 到: $TargetModDir"
}
else {
    if (Test-IsReparsePoint -Path $TargetModDir) {
        Write-Host "[Deploy] 探针目录联接已就绪: $TargetModDir -> $SourceModDir"
    }
    elseif (Test-Path $TargetModDir) {
        Write-Warning "[Deploy] 目标路径已是普通实体目录。如需覆盖同步请使用 -ForceCopy。"
    }
    else {
        New-Item -ItemType Junction -Path $TargetModDir -Target $SourceModDir | Out-Null
        Write-Host "[Deploy] 已建立探针目录联接: $TargetModDir -> $SourceModDir"
    }
}

if ($ClearCache) {
    Clear-Civ5ModCache -UserRoot $Civ5UserRoot
}
