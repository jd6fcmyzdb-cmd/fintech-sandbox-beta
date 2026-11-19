param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8773
)

$ErrorActionPreference = 'Stop'
$previous = @{}
$settings = @{ MARKET_PROVIDER = 'yahoo'; SANDBOX_PORT = [string]$Port }
try {
    $python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
    if (!(Test-Path -LiteralPath $python)) { throw 'Create .venv and install requirements.txt first.' }
    foreach ($name in $settings.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $settings[$name], 'Process')
    }
    & $python (Join-Path $PSScriptRoot 'app/server.py')
    if ($LASTEXITCODE -ne 0) { throw "Server exited with code $LASTEXITCODE." }
}
finally {
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
    }
}
