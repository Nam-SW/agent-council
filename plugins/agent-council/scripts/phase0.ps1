$ErrorActionPreference = 'Stop'
$probeArgs = $args
$runtime = & (Join-Path $PSScriptRoot 'runtime.ps1')
$exe = $runtime.Executable
$options = $runtime.Options
if ($probeArgs.Count -eq 1 -and $probeArgs[0] -eq '--test') {
    Push-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
    try {
        & $exe @options -X utf8 -B -m unittest discover -s tests
        exit $LASTEXITCODE
    } finally {
        Pop-Location
    }
}
& $exe @options -X utf8 (Join-Path $PSScriptRoot 'phase0.py') @probeArgs
exit $LASTEXITCODE
