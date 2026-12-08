param(
    [switch]$IncludeVenv,
    [switch]$DryRun
)

$Root = $PSScriptRoot

# Generated directories
$Directories = @(
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".hypothesis",
    ".tox",
    ".nox",
    ".eggs",
    "build",
    "dist",
    "htmlcov",
    "pip-wheel-metadata",
    "*.egg-info"
)

# Generated files
$Files = @(
    "*.pyc",
    "*.pyo",
    "*.pyd",
    "*.whl",
    ".coverage",
    ".coverage.*",
    "coverage.xml"
)

# Optionally remove virtual environments
if ($IncludeVenv) {
    $Directories += @(".venv", "venv")
}

$Count = 0

function Clear-PythonArtifacts {
    param([string]$Path)

    foreach ($Item in Get-ChildItem -LiteralPath $Path -Force) {

        # Skip symbolic links and junctions
        if ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            continue
        }

        if ($Item.PSIsContainer) {

            # Protect unrelated directories
            if ($Item.Name -in @(
                ".git",
                "node_modules",
                ".next",
                "data",
                "logs"
            )) {
                continue
            }

            $Matched = $false

            foreach ($Pattern in $Directories) {
                if ($Item.Name -like $Pattern) {
                    $Matched = $true
                    break
                }
            }

            if ($Matched) {
                Write-Host "[DIR] $($Item.FullName)" -ForegroundColor Yellow

                if (-not $DryRun) {
                    Remove-Item -LiteralPath $Item.FullName `
                        -Recurse -Force -ErrorAction Stop
                }

                $script:Count++
            }
            elseif ($Item.Name -notin @(".venv", "venv")) {
                Clear-PythonArtifacts -Path $Item.FullName
            }
        }
        else {
            foreach ($Pattern in $Files) {
                if ($Item.Name -like $Pattern) {
                    Write-Host "[FILE] $($Item.FullName)" -ForegroundColor Cyan

                    if (-not $DryRun) {
                        Remove-Item -LiteralPath $Item.FullName `
                            -Force -ErrorAction Stop
                    }

                    $script:Count++
                    break
                }
            }
        }
    }
}

Write-Host "Cleaning: $Root" -ForegroundColor Green

Clear-PythonArtifacts -Path $Root

Write-Host "`nTotal artifacts: $Count" -ForegroundColor Green

if ($DryRun) {
    Write-Host "Dry run: No files were deleted."
}