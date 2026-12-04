param([int]$Port = 8000)

$ErrorActionPreference = 'Stop'
$base = "http://localhost:$Port"

Write-Host 'Lab 6 acceptance test: authentication, priced order, RAG explanation, 401 and 404.'
$credential = Get-Credential -Message 'Enter an existing Lab 5 Orders API account'
$login = Invoke-RestMethod `
    -Uri "$base/auth/login" `
    -Method Post `
    -ContentType 'application/x-www-form-urlencoded' `
    -Body @{
        username = $credential.UserName
        password = $credential.GetNetworkCredential().Password
    }

$headers = @{ Authorization = "Bearer $($login.access_token)" }
$payload = @{
    client_name = 'Lab6 Basic RAG verification'
    gr_liv_area = 1938
    total_bsmt_sf = 1000
    garage_area = 500
    year_built = 2005
    overall_qual = 8
    ms_zoning = 'RL'
} | ConvertTo-Json

$order = Invoke-RestMethod `
    -Uri "$base/orders" `
    -Method Post `
    -Headers $headers `
    -ContentType 'application/json' `
    -Body $payload

$orderId = [int]$order.id
Write-Host "Created order ID=$orderId; initial status=$($order.status)"

for ($i = 0; $i -lt 90; $i++) {
    $order = Invoke-RestMethod -Uri "$base/orders/$orderId" -Headers $headers
    if ($order.status -eq 'priced') { break }
    if ($order.status -eq 'failed') {
        throw 'The order received status=failed. Inspect orders-worker and forecast-api logs.'
    }
    Start-Sleep -Seconds 2
}
if ($order.status -ne 'priced') {
    throw 'The order was not priced within 180 seconds.'
}
Write-Host "PASS: order $orderId is priced; model_version=$($order.model_version)"

$explanation = Invoke-RestMethod `
    -Uri "$base/orders/$orderId/explanation" `
    -Headers $headers `
    -TimeoutSec 420

if ($explanation.status -ne 'ok') {
    throw "Expected status=ok, received status=$($explanation.status)"
}
if (-not $explanation.explanation -or $explanation.sources.Count -lt 1) {
    throw 'The explanation or source list is empty.'
}
$citations = [regex]::Matches($explanation.explanation, '\[(\d+)\]')
if ($citations.Count -lt 1) {
    throw 'The explanation contains no numbered citations.'
}
foreach ($citation in $citations) {
    $number = [int]$citation.Groups[1].Value
    if ($number -lt 1 -or $number -gt $explanation.sources.Count) {
        throw "Citation [$number] does not refer to a returned source."
    }
}
if (
    $explanation.model_version -eq $order.model_version -and
    [math]::Abs([double]$explanation.predicted_price - [double]$order.predicted_price) -gt 0.01
) {
    throw 'The explanation price differs from the order price for the same model version.'
}

Write-Host 'Explanation response:'
$explanation | ConvertTo-Json -Depth 10
Write-Host 'PASS: explanation contains numbered citations and returned source passages.'

# Verify that the new endpoint is protected by the existing JWT dependency.
try {
    Invoke-RestMethod -Uri "$base/orders/$orderId/explanation" -ErrorAction Stop | Out-Null
    throw 'An unauthenticated explanation request unexpectedly succeeded.'
}
catch {
    if (-not $_.Exception.Response -or [int]$_.Exception.Response.StatusCode -ne 401) {
        throw
    }
    Write-Host 'PASS: unauthenticated request returns HTTP 401.'
}

# A high, practically unused ID verifies the existing 404 behaviour.
try {
    Invoke-RestMethod -Uri "$base/orders/2147483647/explanation" -Headers $headers -ErrorAction Stop | Out-Null
    throw 'The missing-order request unexpectedly succeeded.'
}
catch {
    if (-not $_.Exception.Response -or [int]$_.Exception.Response.StatusCode -ne 404) {
        throw
    }
    Write-Host 'PASS: missing order returns HTTP 404.'
}

Write-Host "ALL LAB 6 CHECKS PASSED. Test order ID=$orderId"
