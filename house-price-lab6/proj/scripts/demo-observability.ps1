<##
Practice 5 acceptance experiment (Windows PowerShell 5.1 / 7).
Run from proj: powershell -ExecutionPolicy Bypass -File .\scripts\demo-observability.ps1 -Phase Baseline
Phases: Baseline, Failure, Recovery. Failure intentionally stops Forecast API;
Recovery restarts it. Does NOT remove database volumes and never prints a JWT.
#>
param(
  [ValidateSet('Baseline','Failure','Recovery')]
  [string]$Phase = 'Baseline',
  [string]$ProjectName = 'proj',
  [string]$BaseUrl = 'http://localhost:8000'
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path $PSScriptRoot -Parent)

function DC([string[]]$Commands) {
  & docker compose -p $ProjectName @Commands
  if ($LASTEXITCODE -ne 0) { throw "docker compose $($Commands -join ' ') failed" }
}
function Assert-True([bool]$Condition, [string]$Message) {
  if (-not $Condition) { throw "FAIL: $Message" }
  Write-Host "PASS: $Message"
}
function PromQuery([string]$Query) {
  $encoded = [uri]::EscapeDataString($Query)
  $response = Invoke-RestMethod -Uri "http://localhost:9090/api/v1/query?query=$encoded" -TimeoutSec 15
  $output = @($response.data.result | ForEach-Object {
    [pscustomobject]@{ Job=$_.metric.job; Status=$_.metric.status; Value=$_.value[1] }
  })
  Write-Host "PromQL: $Query"
  if ($output.Count -eq 0) { Write-Host '  (no samples yet)' }
  else { $output | Format-Table -AutoSize | Out-String | Write-Host }
}
function Show-JsonEvents([string]$Service, [string]$EventName) {
  Write-Host "Structured events: $Service / $EventName"
  $raw = & docker compose -p $ProjectName logs --no-log-prefix --tail=200 $Service
  $events = @($raw | Where-Object { $_ -match '^\s*\{' } | ForEach-Object {
    try { $_ | ConvertFrom-Json } catch { $null }
  } | Where-Object { $null -ne $_ -and $_.event -eq $EventName })
  if ($events.Count -gt 0) {
    $events | Select-Object -Last 3 | ConvertTo-Json -Depth 5 -Compress | Write-Host
  } else { Write-Host '  No matching events (check worker logs and command status)' }
}
function Login {
  $credential = Get-Credential -Message 'Existing Lab 2 account for Orders API. The token is never displayed.'
  if ($null -eq $credential) { throw 'No credentials supplied' }
  $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($credential.Password)
  try { $password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
  finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
  $body = 'username=' + [uri]::EscapeDataString($credential.UserName) + '&password=' + [uri]::EscapeDataString($password)
  try { $response = Invoke-RestMethod -Uri "$BaseUrl/auth/login" -Method POST -ContentType 'application/x-www-form-urlencoded' -Body $body -TimeoutSec 20 }
  finally { $password = $null; $body = $null }
  Assert-True ($response.token_type -eq 'bearer') 'JWT login successful'
  return @{ Authorization = "Bearer $($response.access_token)" }
}
function Create-And-Poll([hashtable]$Auth, [string]$Name, [string]$Expected) {
  $payload = @{
    client_name=$Name; gr_liv_area=1800; total_bsmt_sf=1000;
    garage_area=500; year_built=2005; overall_qual=7; ms_zoning='RL'
  } | ConvertTo-Json -Compress
  $created = Invoke-WebRequest -Uri "$BaseUrl/orders" -Method POST -Headers $Auth -ContentType 'application/json' -Body $payload -UseBasicParsing -TimeoutSec 20
  $order = $created.Content | ConvertFrom-Json
  Assert-True ($created.StatusCode -eq 202 -and $order.status -eq 'pending') 'POST /orders returned 202 + pending'
  Write-Host "Created order_id=$($order.id), Location=$($created.Headers['Location'])"
  $last = $null
  for ($i=0; $i -lt 80; $i++) {
    $last = Invoke-RestMethod -Uri "$BaseUrl/orders/$($order.id)" -Headers $Auth -TimeoutSec 20
    if ($last.status -ne 'pending') { break }
    Start-Sleep -Seconds 1
  }
  Write-Host "order_id=$($last.id) status=$($last.status) predicted_price=$($last.predicted_price) model_version=$($last.model_version)"
  Assert-True ($last.status -eq $Expected) "Order reached terminal status $Expected"
  return $last
}

Write-Host "=== Practice 5: $Phase ==="
DC -Commands @('ps','-a')
if ($Phase -eq 'Baseline') {
  $auth = Login
  $result = Create-And-Poll $auth 'Lab5 Baseline' 'priced'
  Start-Sleep -Seconds 12
  Show-JsonEvents 'orders-worker' 'pricing_started'
  Show-JsonEvents 'orders-worker' 'pricing_succeeded'
  Show-JsonEvents 'forecast-api' 'predict'
  PromQuery 'orders_total{status="priced"}'
  PromQuery 'histogram_quantile(0.95, sum by (le) (rate(pricing_seconds_bucket[5m])))'
  Write-Host "Prometheus: http://localhost:9090/targets  Grafana: http://localhost:3000"
  Write-Host 'Take BASELINE screenshots before proceeding to Failure.'
}
elseif ($Phase -eq 'Failure') {
  Write-Host 'WARNING: intentionally stopping Forecast API. Recovery phase will restart it.'
  DC -Commands @('stop','forecast-api')
  $auth = Login
  $result = Create-And-Poll $auth 'Lab5 Failure Experiment' 'failed'
  Start-Sleep -Seconds 12
  Show-JsonEvents 'orders-worker' 'pricing_failed'
  PromQuery 'orders_total{status="failed"}'
  $alert = Invoke-RestMethod -Uri 'http://localhost:9090/api/v1/alerts'
  @($alert.data.alerts | Select-Object -Property @{Name='name';Expression={$_.labels.alertname}},state) | Format-Table | Out-String | Write-Host
  Write-Host 'Save screenshots of Grafana (failed series) and Prometheus /alerts (PricingFailures firing).'
  Write-Host 'Next run -Phase Recovery to restart Forecast API.'
}
elseif ($Phase -eq 'Recovery') {
  DC -Commands @('start','forecast-api')
  Write-Host 'Waiting for Forecast API startup...'
  for ($i=0; $i -lt 40; $i++) {
    $health = & docker inspect --format '{{.State.Health.Status}}' "${ProjectName}-forecast-api-1"
    if ($health -eq 'healthy') { break }
    Start-Sleep -Seconds 3
  }
  Assert-True ($health -eq 'healthy') 'Forecast API restarted and healthy'
  $auth = Login
  $result = Create-And-Poll $auth 'Lab5 Recovery' 'priced'
  Show-JsonEvents 'orders-worker' 'pricing_succeeded'
  PromQuery 'orders_total{status="priced"}'
  Write-Host 'IMPORTANT: exact PricingFailures alert expr uses increase(...[5m]) > 0.'
  Write-Host 'It stays FIRING while the old failure remains within that five-minute window.'
  Write-Host 'Wait about five minutes after the failed event; then recheck http://localhost:9090/alerts.'
  Write-Host 'Save Grafana RECOVERY dashboard screenshot.'
}
