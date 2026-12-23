# Find Python without launching the Microsoft Store execution aliases.
$ErrorActionPreference = 'Stop'

$interpreters = @()
foreach ($name in 'py.exe', 'python.exe', 'python3.exe') {
    foreach ($command in (Get-Command $name -CommandType Application -All -ErrorAction SilentlyContinue)) {
        if ($command.Source -notlike '*\Microsoft\WindowsApps\python*.exe') {
            $interpreters += $command.Source
        }
    }
}
$bundled = Join-Path $HOME '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
if (Test-Path -LiteralPath $bundled -PathType Leaf) {
    $interpreters += $bundled
}
foreach ($exe in $interpreters) {
    $options = @()
    if ([IO.Path]::GetFileName($exe) -eq 'py.exe') { $options += '-3' }
    & $exe @options -c 'import sys; sys.exit(sys.version_info < (3, 11))'
    if ($LASTEXITCODE -eq 0) {
        return @{ Executable = $exe; Options = $options }
    }
}
throw 'Python 3.11 or newer is required.'
