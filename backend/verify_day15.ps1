param([string]$TestDatabase)
$ErrorActionPreference = 'Stop'
$script:verificationExit = 0
if ($TestDatabase -notmatch '^day12_test_[a-zA-Z0-9_]+$') {
    Write-Output 'BLOCKED: explicit isolated database required'
    exit 2
}
$python = Join-Path (Split-Path $PSScriptRoot) '.venv/Scripts/python.exe'
$owned = @()
$temporary = @()
$savedEnvironment = @{}
foreach ($key in @('POSTGRES_HOST','POSTGRES_PORT','POSTGRES_USER','POSTGRES_DB','POSTGRES_PASSWORD',
    'RABBITMQ_HOST','RABBITMQ_PORT','RABBITMQ_USER','RABBITMQ_VHOST','RABBITMQ_PASSWORD','DAY12_TEST_BROKER')) {
    $savedEnvironment[$key]=[Environment]::GetEnvironmentVariable($key,'Process')
}
function Forward-Day15([int]$Port,[string]$Target,[int]$RemotePort) {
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
        if ($process.HasExited -or (Get-Date) -gt $deadline) { throw 'BLOCKED: port-forward failed or timed out' }
        Start-Sleep -Milliseconds 200
    }
}
Push-Location $PSScriptRoot
$checkName='Preflight'
try {
    if ((kubectl config current-context) -ne 'kind-aegis') { throw 'Wrong Kubernetes context' }
    $checkName='Git whitespace'
    git diff HEAD --check
    if ($LASTEXITCODE) {throw 'Whitespace check failed'}
    $checkName='Port-forward prerequisites'
    Forward-Day15 15432 'pod/postgres-0' 5432
    Forward-Day15 25672 'pod/rabbitmq-0' 5672
    Forward-Day15 18081 'svc/aegis-backend' 8000
    $env:POSTGRES_HOST='127.0.0.1'
    $env:POSTGRES_PORT='15432'
    $env:POSTGRES_USER='aegis'
    $env:POSTGRES_DB='aegis_sre'
    $encoded=kubectl --context kind-aegis -n aegis-system get secret aegis-postgres-secret -o jsonpath='{.data.POSTGRES_PASSWORD}'
    if ($LASTEXITCODE) {throw 'BLOCKED: database credentials unavailable'}
    $env:POSTGRES_PASSWORD=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($encoded))
    $checkName='Migration baseline and schema'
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
    if ($LASTEXITCODE) {throw 'BLOCKED: broker credentials unavailable'}
    $env:RABBITMQ_PASSWORD=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($encoded))
    Remove-Variable encoded
    $checkName='Full isolated PostgreSQL and RabbitMQ suite'
    $junit=[IO.Path]::GetTempFileName()
    $temporary += $junit
    & $python -m pytest -q -p no:cacheprovider --junitxml=$junit
    if ($LASTEXITCODE) {throw 'Regression failed'}
    [xml]$testReport=Get-Content -Raw -LiteralPath $junit
    $suites=@($testReport.testsuites.testsuite)
    $skips=($suites | Measure-Object -Property skipped -Sum).Sum
    $failures=($suites | Measure-Object -Property failures -Sum).Sum
    $errors=($suites | Measure-Object -Property errors -Sum).Sum
    $count=($suites | Measure-Object -Property tests -Sum).Sum
    if ($skips -gt 0) {throw 'BLOCKED: skipped integration prerequisites'}
    if ($failures -gt 0 -or $errors -gt 0) {throw 'FAIL: test report errors'}
    Write-Output "PASS full suite: $count tests, zero skipped"
    $checkName='Live API planning and ownership'
    $base='http://127.0.0.1:18081'
    if ((Invoke-RestMethod "$base/" -TimeoutSec 10).version -ne '0.9.0') {throw 'Wrong deployed version'}
    if ((Invoke-RestMethod "$base/openapi.json" -TimeoutSec 10).info.version -ne '0.9.0') {throw 'Wrong OpenAPI version'}
    $incident='80ee1082-cb44-45ed-b918-284f4bc1eb32'
    $diagnosis='622f0c80-ef26-4938-91e0-d00f3a2818f6'
    $source="$base/api/v1/incidents/$incident/diagnoses/$diagnosis"
    $before=Invoke-RestMethod $source -TimeoutSec 10 | ConvertTo-Json -Depth 30 -Compress
    $url="$source/remediation-plans"
    # The valid POST intentionally persists one historical review plan.
    $first=Invoke-WebRequest -UseBasicParsing -Method Post $url -TimeoutSec 30
    $second=Invoke-WebRequest -UseBasicParsing -Method Post $url -TimeoutSec 30
    $plan=$first.Content | ConvertFrom-Json
    $repeat=$second.Content | ConvertFrom-Json
    $read=Invoke-RestMethod "$base/api/v1/incidents/$incident/remediation-plans/$($plan.id)" -TimeoutSec 10
    if ($first.StatusCode -notin @(200,201) -or $second.StatusCode -ne 200 -or
        $plan.id -ne $repeat.id -or $read.id -ne $plan.id) {throw 'Plan persistence mismatch'}
    if ($plan.status -ne 'review_only' -or $plan.target.service -ne 'payment-service' -or
        $plan.requires_approval -or ($plan.steps | Where-Object { $_.executable -or $_.kind -eq 'conditional_mutation' })) {
        throw 'Unexpected historical plan semantics'
    }
    if ($before -ne (Invoke-RestMethod $source -TimeoutSec 10 | ConvertTo-Json -Depth 30 -Compress)) {throw 'Source changed'}
    foreach ($badUrl in @($url.Replace($incident,[guid]::NewGuid().ToString()),$url.Replace($diagnosis,'bad'))) {
        $expected=if ($badUrl.Contains('/bad/')) {422} else {404}
        try {
            Invoke-WebRequest -UseBasicParsing -Method Post $badUrl -TimeoutSec 10 | Out-Null
            throw 'Bad ownership or UUID accepted'
        } catch {if ($_.Exception.Response.StatusCode.value__ -ne $expected) {throw}}
    }
    $checkName='Database plan uniqueness'
    $verifiedDiagnosis=[guid]::Parse($diagnosis).ToString()
    if ($plan.fingerprint -notmatch '^[a-f0-9]{64}$') {throw 'Invalid plan digest'}
    $sql="SELECT count(*) FROM remediation_plans WHERE diagnosis_id='$verifiedDiagnosis' AND fingerprint='$($plan.fingerprint)'"
    $rows=kubectl --context kind-aegis -n aegis-system exec postgres-0 -- psql -X -U aegis -d aegis_sre -At -v ON_ERROR_STOP=1 -c $sql
    if ($LASTEXITCODE -or $rows.Trim() -ne '1') {throw 'Plan uniqueness check failed'}
    $checkName='Deployed source hashes'
    $hashes=@{}
    foreach ($file in Get-ChildItem app -Recurse -Filter *.py) {
        $path=$file.FullName.Substring((Get-Location).Path.Length+1).Replace('\','/')
        $hashes[$path]=(Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLower()
    }
    $checkSource="import json,sys,hashlib; expected=json.load(sys.stdin); assert all(hashlib.sha256(open(p,'rb').read()).hexdigest()==h for p,h in expected.items()); print('PASS source hashes',len(expected))"
    foreach ($role in @('backend','publisher','worker')) {
        $hashes | ConvertTo-Json -Compress | kubectl --context kind-aegis -n aegis-system exec -i "deploy/aegis-$role" -- python -c $checkSource
        if ($LASTEXITCODE) {throw "Source mismatch: $role"}
    }
    $checkName='RabbitMQ consumer and backlog'
    $queues=kubectl --context kind-aegis -n aegis-system exec rabbitmq-0 -- rabbitmqctl list_queues -p /aegis name messages_ready messages_unacknowledged consumers
    if ($LASTEXITCODE) {throw 'BLOCKED: broker health unavailable'}
    if (-not ($queues | Where-Object {$_ -match '^aegis\.investigation\.jobs\s+0\s+0\s+1\s*$'})) {
        throw 'BLOCKED: investigation queue is not idle with one consumer'
    }
    Write-Output 'PASS broker: zero ready, zero unacknowledged, one investigation consumer'
    Invoke-RestMethod "$base/ready" -TimeoutSec 10 | Select-Object status,database
    Write-Output "PASS API: HTTP $($first.StatusCode), $($second.StatusCode); plan $($plan.id); $($plan.status)"
    Write-Output 'PASS ownership, uniqueness, source immutability and review-only semantics'
} catch {
    $message=$_.Exception.Message
    if ($message.StartsWith('BLOCKED:')) {Write-Output $message; $script:verificationExit=2}
    else {Write-Output "FAIL $checkName. Inspect that check without printing credentials."; $script:verificationExit=1}
} finally {
    foreach ($process in $owned) { if (-not $process.HasExited) {Stop-Process -Id $process.Id} }
    foreach ($path in $temporary) {Remove-Item -LiteralPath $path -ErrorAction SilentlyContinue}
    foreach ($key in $savedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($key,$savedEnvironment[$key],'Process')
    }
    Pop-Location
}
if ($script:verificationExit) {exit $script:verificationExit}
