param([Parameter(Mandatory=$true)][string]$TestDatabase)
$ErrorActionPreference = 'Stop'
if ($TestDatabase -notmatch '^day12_test_[a-zA-Z0-9_]+$') { throw 'Explicit isolated database required' }
$python = Join-Path (Split-Path $PSScriptRoot) '.venv/Scripts/python.exe'
$owned = @()
$temporary = @()
$savedEnvironment = @{}
foreach ($key in @('POSTGRES_HOST','POSTGRES_PORT','POSTGRES_USER','POSTGRES_DB','POSTGRES_PASSWORD',
    'RABBITMQ_HOST','RABBITMQ_PORT','RABBITMQ_USER','RABBITMQ_VHOST','RABBITMQ_PASSWORD','DAY12_TEST_BROKER')) {
    $savedEnvironment[$key]=[Environment]::GetEnvironmentVariable($key,'Process')
}
function Forward-Day14([int]$Port,[string]$Target,[int]$RemotePort) {
    if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) { return }
    $output = [IO.Path]::GetTempFileName()
    $errorFile = [IO.Path]::GetTempFileName()
    $script:temporary += $output,$errorFile
    $process = Start-Process kubectl -WindowStyle Hidden -PassThru -ArgumentList @(
        '--context','kind-aegis','-n','aegis-system','port-forward','--address','127.0.0.1',
        $Target,("${Port}:${RemotePort}")) -RedirectStandardOutput $output -RedirectStandardError $errorFile
    $script:owned += $process
    $deadline = (Get-Date).AddSeconds(30)
    while (-not (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)) {
        if ($process.HasExited -or (Get-Date) -gt $deadline) { throw 'Port-forward failed or timed out' }
        Start-Sleep -Milliseconds 200
    }
}
Push-Location $PSScriptRoot
try {
    if ((kubectl config current-context) -ne 'kind-aegis') { throw 'Wrong Kubernetes context' }
    Forward-Day14 15432 'pod/postgres-0' 5432
    Forward-Day14 25672 'pod/rabbitmq-0' 5672
    Forward-Day14 18081 'svc/aegis-backend' 8000
    $env:POSTGRES_HOST='127.0.0.1'
    $env:POSTGRES_PORT='15432'
    $env:POSTGRES_USER='aegis'
    $env:POSTGRES_DB='aegis_sre'
    $encoded=kubectl --context kind-aegis -n aegis-system get secret aegis-postgres-secret -o jsonpath='{.data.POSTGRES_PASSWORD}'
    if ($LASTEXITCODE) {throw 'Secret lookup failed'}
    $env:POSTGRES_PASSWORD=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($encoded))
    & $python -m alembic current
    if ($LASTEXITCODE) {throw 'Migration baseline failed'}
    & $python -m alembic check
    if ($LASTEXITCODE) {throw 'Schema drift'}
    $env:POSTGRES_DB=$TestDatabase
    $env:RABBITMQ_HOST='127.0.0.1'
    $env:RABBITMQ_PORT='25672'
    $env:RABBITMQ_USER='aegis'
    $env:RABBITMQ_VHOST='/aegis'
    $env:DAY12_TEST_BROKER='1'
    $encoded=kubectl --context kind-aegis -n aegis-system get secret aegis-rabbitmq-secret -o jsonpath='{.data.RABBITMQ_DEFAULT_PASS}'
    if ($LASTEXITCODE) {throw 'Secret lookup failed'}
    $env:RABBITMQ_PASSWORD=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($encoded))
    Remove-Variable encoded
    & $python -m pytest -q -p no:cacheprovider
    if ($LASTEXITCODE) {throw 'Regression failed'}
    $base='http://127.0.0.1:18081'
    if ((Invoke-RestMethod "$base/").version -ne '0.8.0') {throw 'Wrong deployed version'}
    if ((Invoke-RestMethod "$base/openapi.json").info.version -ne '0.8.0') {throw 'Wrong OpenAPI version'}
    $incident='80ee1082-cb44-45ed-b918-284f4bc1eb32'
    $diagnosis='622f0c80-ef26-4938-91e0-d00f3a2818f6'
    $source="$base/api/v1/incidents/$incident/diagnoses/$diagnosis"
    $before=Invoke-RestMethod $source | ConvertTo-Json -Depth 30 -Compress
    $first=Invoke-RestMethod -Method Post "$source/ai-analysis" -TimeoutSec 65
    $second=Invoke-RestMethod -Method Post "$source/ai-analysis" -TimeoutSec 65
    if ($first.mode -eq 'ai_assisted') {
        if ($first.id -ne $second.id) {throw 'Cache mismatch'}
        $read=Invoke-RestMethod "$base/api/v1/incidents/$incident/ai-diagnoses/$($first.id)"
        if ($read.id -ne $first.id) {throw 'Readback mismatch'}
        Write-Output 'Live AI PASS'
    } else { Write-Output "Live AI BLOCKED/fallback: $($first.reason)" }
    $after=Invoke-RestMethod $source | ConvertTo-Json -Depth 30 -Compress
    if ($before -ne $after) {throw 'Source changed'}
    try {
        Invoke-RestMethod -Method Post ($source.Replace($incident,[guid]::NewGuid().ToString())+'/ai-analysis') | Out-Null
        throw 'Ownership check failed'
    } catch {
        if ($_.Exception.Response.StatusCode.value__ -ne 404) {throw}
    }
    Invoke-RestMethod "$base/ready" | Select-Object status,database
    # Compare the deployed adapter to the working copy without exposing content.
    $localHash=(Get-FileHash app/integrations/ollama.py -Algorithm SHA256).Hash.ToLower()
    $remoteHash=kubectl --context kind-aegis -n aegis-system exec deploy/aegis-backend -- python -c "import hashlib;print(hashlib.sha256(open('app/integrations/ollama.py','rb').read()).hexdigest())"
    if ($remoteHash.Trim() -ne $localHash) {throw 'Deployed source mismatch'}
    Write-Output 'Source, fallback/cache and ownership checks passed'
} finally {
    foreach ($process in $owned) { if (-not $process.HasExited) {Stop-Process -Id $process.Id} }
    foreach ($path in $temporary) {Remove-Item -LiteralPath $path -ErrorAction SilentlyContinue}
    foreach ($key in $savedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($key,$savedEnvironment[$key],'Process')
    }
    Pop-Location
}
