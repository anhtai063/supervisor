[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [switch]$DryRun,
    [switch]$IncludeVenv
)
$ErrorActionPreference = 'Stop'
if ($env:GIT_DIR -or $env:GIT_WORK_TREE -or $env:GIT_INDEX_FILE -or $env:GIT_COMMON_DIR) {
    throw 'Git checkout overrides are not supported by this cleanup script.'
}
$scriptRoot = (Resolve-Path -LiteralPath $PSScriptRoot).ProviderPath
$gitRoot = & git -C $scriptRoot rev-parse --show-toplevel
if ($LASTEXITCODE -ne 0 -or -not $gitRoot) { throw 'Git repository required.' }
$root = (Resolve-Path -LiteralPath $gitRoot).ProviderPath
$pathComparison = if ([IO.Path]::DirectorySeparatorChar -eq '\') { [StringComparison]::OrdinalIgnoreCase } else { [StringComparison]::Ordinal }
if (-not $root.Equals($scriptRoot, $pathComparison)) { throw 'Run the cleanup script from the Supervisor repository root.' }
$rootPrefix = $root.TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
if (-not (Test-Path -LiteralPath (Join-Path $root 'src/backend') -PathType Container) -or -not (Test-Path -LiteralPath (Join-Path $root 'src/frontend') -PathType Container)) { throw 'Supervisor repository required.' }
# Protect tracked files, including tracked files inside candidate directories.
$tracked = @(& git -C $root -c core.quotepath=false ls-files)
if ($LASTEXITCODE -ne 0) { throw 'Cannot read Git index.' }
$protected = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
foreach ($path in $tracked) {
    if ($path.StartsWith('"')) { throw 'Quoted Git path encountered; aborting cleanup safely.' }
    $p = $path
    while ($p) {
        [void]$protected.Add($p)
        $i = $p.LastIndexOf('/')
        if ($i -lt 0) { break }
        $p = $p.Substring(0, $i)
    }
}
$cacheDirs = @('__pycache__','.pytest_cache','.mypy_cache','.ruff_cache','.hypothesis','htmlcov','.tox','.nox','.eggs','pip-wheel-metadata')
$skipDirs = @('.git','data','live-data','logs','backups','credentials','secrets','worktrees','.pnpm-store','node_modules','.next','.turbo')
$envDirs = @('.venv','venv')
$buildDirs = @('build','dist','src/build','src/dist','src/backend/build','src/backend/dist')
$removed = 0
$failed = 0

function Test-SafeArtifactDirectory([string]$directory) {
    $stack = [Collections.Generic.Stack[string]]::new()
    $stack.Push($directory)
    while ($stack.Count -gt 0) {
        foreach ($child in Get-ChildItem -LiteralPath ($stack.Pop()) -Force) {
            if (($child.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $child.Name -eq '.git' -or ($child.PSIsContainer -and $child.Name -in $skipDirs)) {
                return $false
            }
            if ($child.PSIsContainer) { $stack.Push($child.FullName) }
        }
    }
    return $true
}

function Clear-Artifacts([string]$directory, [string]$prefix) {
    try {
        $items = @(Get-ChildItem -LiteralPath $directory -Force)
    } catch {
        if (-not $prefix) { throw }
        Write-Warning "Could not inspect directory; skipped: $prefix"
        return
    }

    foreach ($item in $items) {
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        $name = $item.Name
        $rel = if ($prefix) { "$prefix/$name" } else { $name }
        $candidate = $false
        if ($item.PSIsContainer) {
            if ($name -in $skipDirs -or (Test-Path -LiteralPath (Join-Path $item.FullName '.git'))) { continue }
            if ($name -in $envDirs) {
                if (-not $IncludeVenv -or -not (Test-Path -LiteralPath (Join-Path $item.FullName 'pyvenv.cfg') -PathType Leaf)) { continue }
                $candidate = $true
            } else {
                $candidate = ($name -in $cacheDirs -or $name -like '*.egg-info' -or $name -eq '.pytest-tmp' -or $name -like '.pytest-tmp-*' -or $rel -in $buildDirs)
            }
        } else {
            $candidate = ($name -like '*.pyc' -or $name -like '*.pyo' -or $name -eq '.coverage' -or $name -like '.coverage.*')
        }
        if ($candidate) {
            if ($protected.Contains($rel)) { Write-Warning "Tracked path skipped: $rel"; continue }

            # Check the resolved target and the entire candidate tree before removing it.
            try {
                $target = (Resolve-Path -LiteralPath $item.FullName).ProviderPath
                if (-not $target.StartsWith($rootPrefix, $pathComparison)) {
                    throw "Path outside repository: $target"
                }
                if ($item.PSIsContainer -and -not (Test-SafeArtifactDirectory $target)) {
                    Write-Warning "Contains linked or protected paths; skipped: $rel"
                    continue
                }
            } catch {
                Write-Warning "Could not inspect artifact; skipped: $rel"
                continue
            }

            if ($DryRun) { Write-Host "[DRY RUN] $rel"; continue }
            if ($PSCmdlet.ShouldProcess($rel, 'Remove generated artifact')) {
                try {
                    Remove-Item -LiteralPath $target -Recurse:$item.PSIsContainer -Force
                    $script:removed++
                    Write-Host "[REMOVED] $rel"
                } catch {
                    $script:failed++
                    Write-Warning "Failed: $rel : $_"
                }
            }
        } elseif ($item.PSIsContainer) { Clear-Artifacts $item.FullName $rel }
    }
}
Clear-Artifacts $root ''
Write-Host "Removed: $removed; Failed: $failed"
if ($failed -gt 0) { throw 'Some artifacts could not be removed. Stop running processes and retry.' }
