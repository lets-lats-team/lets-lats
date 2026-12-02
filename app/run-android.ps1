[CmdletBinding()]
param([string]$Avd = 'Medium_Phone')

$ErrorActionPreference = 'Stop'
$webDir = Join-Path (Split-Path -Parent $PSScriptRoot) 'web'
$sdkDir = $env:ANDROID_HOME
if (!$sdkDir) { $sdkDir = $env:ANDROID_SDK_ROOT }
if (!$sdkDir) { $sdkDir = Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
$adb = Join-Path $sdkDir 'platform-tools\adb.exe'

function Get-AvdSerial {
    foreach ($line in (& $adb devices)) {
        if ($line -match '^(emulator-\d+)\s+device\s*$') {
            $serial = $Matches[1]
            $name = & $adb -s $serial emu avd name | Select-Object -First 1
            if ($name -and $name.Trim() -eq $Avd) { return $serial }
        }
    }
}

$server = $null
$emulator = $null
$device = $null
Push-Location $PSScriptRoot
try {
    Write-Host '[1/3] Starting the local web server on port 8080...'
    if (Get-NetTCPConnection -State Listen -LocalPort 8080 -ErrorAction SilentlyContinue) {
        throw 'Port 8080 is in use. Stop the existing web server and try again.'
    }
    $node = (Get-Command node.exe).Source
    $server = Start-Process -FilePath $node -WorkingDirectory $webDir -PassThru -WindowStyle Hidden -ArgumentList @(
        'node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '8080', '--strictPort'
    )
    $deadline = (Get-Date).AddSeconds(30)
    do {
        if ($server.HasExited) { throw 'Vite failed to start. Check the web dependencies and port 8080.' }
        try {
            $response = Invoke-WebRequest 'http://127.0.0.1:8080/' -UseBasicParsing -TimeoutSec 2
            if ($response.StatusCode -eq 200) { break }
        } catch [System.Net.WebException] {}
        if ((Get-Date) -ge $deadline) { throw 'Vite did not respond on port 8080.' }
        Start-Sleep -Milliseconds 500
    } while ($true)

    $device = Get-AvdSerial
    if (!$device) {
        Write-Host "[2/3] Opening $Avd and starting Android (cold boot)..."
        $logPath = Join-Path $env:TEMP ("lets-lats-emulator-{0}.log" -f $PID)
        $emulator = Start-Process -FilePath (Join-Path $sdkDir 'emulator\emulator.exe') -PassThru -NoNewWindow `
            -ArgumentList '-avd', $Avd, '-no-snapshot-load' `
            -RedirectStandardOutput $logPath -RedirectStandardError "$logPath.err"
    } else {
        Write-Host "[2/3] Connecting to $Avd ($device)..."
    }
    $deadline = (Get-Date).AddMinutes(5)
    $nextUpdate = (Get-Date).AddSeconds(10)
    do {
        if ($emulator -and $emulator.HasExited) {
            throw "Emulator exited (code $($emulator.ExitCode)). See $logPath and $logPath.err."
        }
        if (!$device) { $device = Get-AvdSerial }
        if ($device -and ((& $adb -s $device shell getprop sys.boot_completed) -eq '1')) { break }
        if ((Get-Date) -ge $deadline) { throw "$Avd did not finish booting." }
        if ((Get-Date) -ge $nextUpdate) {
            if ($device) { Write-Host "Android is booting on $device..." }
            else { Write-Host "Waiting for $Avd to connect to ADB..." }
            $nextUpdate = (Get-Date).AddSeconds(15)
        }
        Start-Sleep -Seconds 1
    } while ($true)

    Write-Host "[3/3] Starting LET'S LATS on $Avd ($device). Press q in Flutter to finish."
    & flutter run -d $device --dart-define=WEB_URL=http://10.0.2.2:8080/
    if ($LASTEXITCODE -ne 0) { throw 'Flutter run failed.' }
} finally {
    if ($server -and !$server.HasExited) { $server.Kill() }
    if ($emulator -and !$emulator.HasExited) {
        if ($device) { & $adb -s $device emu kill | Out-Null }
        else { & taskkill.exe /PID $emulator.Id /T | Out-Null }
    }
    Pop-Location
}
