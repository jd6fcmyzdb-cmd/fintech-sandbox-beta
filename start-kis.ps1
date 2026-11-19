param(
    [ValidateSet('real', 'paper')]
    [string]$Mode = 'real',
    [ValidateRange(1, 65535)]
    [int]$Port = 8772
)

$ErrorActionPreference = 'Stop'
$settings = @{
    MARKET_PROVIDER = 'kis'
    KIS_MODE = $Mode
    SANDBOX_PORT = [string]$Port
}
$previous = @{}
try {
    $settings.KIS_APP_KEY = (Read-Host 'KIS App Key' -AsSecureString)
    $settings.KIS_APP_SECRET = (Read-Host 'KIS App Secret' -AsSecureString)
    if (!$settings.KIS_APP_KEY.Length -or !$settings.KIS_APP_SECRET.Length) {
        throw 'Both KIS credentials are required.'
    }
    foreach ($name in $settings.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        $value = $settings[$name]
        if ($value -is [System.Security.SecureString]) {
            $value = [System.Net.NetworkCredential]::new('', $value).Password
        }
        [Environment]::SetEnvironmentVariable($name, $value, 'Process')
    }
    $python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
    if (!(Test-Path -LiteralPath $python)) { $python = 'python' }
    & $python (Join-Path $PSScriptRoot 'app/server.py')
    if ($LASTEXITCODE -ne 0) { throw "Server exited with code $LASTEXITCODE." }
}
finally {
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
    }
}
