# Shared Windows reparse/config helpers for kit scripts.
# Dot-source: . (Join-Path $PSScriptRoot '_win-reparse.ps1')

# Raw target of a reparse point (junction/symlink), or $null. Works in
# PS 5.1 where Get-Item exposes .Target (LinkTarget is PS 6+).
function Get-KitReparseTarget([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
    if (-not $item) { return $null }
    if (-not ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { return $null }
    if ($item.PSObject.Properties['Target'] -and $item.Target) { return @($item.Target)[0] }
    if ($item.PSObject.Properties['LinkTarget'] -and $item.LinkTarget) { return @($item.LinkTarget)[0] }
    return $null
}

# True when the reparse target lies outside the consumer root (link created in
# another namespace or the consumer tree was moved).
function Test-KitForeignLink([string]$Root, [string]$Path) {
    $target = Get-KitReparseTarget $Path
    if (-not $target) { return $false }
    $full = $target
    if (-not [System.IO.Path]::IsPathRooted($full)) {
        $full = Join-Path (Split-Path $Path -Parent) $full
    }
    $rootFull = $Root.TrimEnd('\', '/') + '\'
    $full = $full.TrimEnd('\', '/') + '\'
    return -not $full.StartsWith($rootFull, [System.StringComparison]::OrdinalIgnoreCase)
}

# -- .kit.json / stacks --------------------------------------------------
# The single .kit.json parser is kit_layout.py print-config --json.
# Scripts never read .kit.json themselves.

# Returns effective stacks as a string array ("*" = all), or $null when no
# .kit.json exists (core-only default). Throws when .kit.json exists
# but cannot be read (no python / print-config failure) - explicit refusal.
function Get-KitEffectiveStacks([string]$Root, [string]$HarnessRel = "harness") {
    if ($env:KIT_LEGACY -eq "1") {
        Write-Host "WARN: KIT_LEGACY=1 - effective stacks = all (env beats .kit.json)"
        return @("*")
    }
    if (-not (Test-Path -LiteralPath (Join-Path $Root ".kit.json"))) { return }
    $py = Get-Command python -ErrorAction SilentlyContinue
    if (-not $py) { $py = Get-Command python3 -ErrorAction SilentlyContinue }
    if (-not $py) {
        throw ".kit.json found but python not on PATH - cannot read stacks (install python or remove .kit.json)"
    }
    $kl = Join-Path $Root "$HarnessRel\tools\kit-layout\kit_layout.py"
    $cfgText = & $py.Source $kl print-config $Root --harness-rel $HarnessRel --json
    if ($LASTEXITCODE -ne 0) { throw "kit_layout.py print-config failed ($Root)" }
    $cfg = ($cfgText | Out-String) | ConvertFrom-Json
    $s = $cfg.stacks
    if ($null -eq $s) { $s = $cfg.effective_stacks }
    # enumerated output: caller's @() collects flat list or empty -
    # ,@($s) would nest and yield phantom "stacks\\stack.json" entries.
    return @($s)
}
