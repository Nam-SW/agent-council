$ErrorActionPreference = 'Stop'
$runnerArgs = $args
$runtime = & (Join-Path $PSScriptRoot 'runtime.ps1')
$exe = $runtime.Executable
$options = $runtime.Options
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$input | & $exe @options -X utf8 -B (Join-Path $PSScriptRoot 'main.py') @runnerArgs
exit $LASTEXITCODE
