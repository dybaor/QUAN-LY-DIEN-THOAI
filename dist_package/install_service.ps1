$ErrorActionPreference = 'Stop'
$serviceName = 'OGKChildAgent'
$success = $false
$restartOnFailure = $false

function Set-FilePermissions {
    param([string]$Path, [string[]]$Arguments)
    & icacls.exe $Path @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Could not set permissions for $Path." }
}

try {
    $principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Right-click install_service.bat and select Run as administrator.'
    }
    $files = @('agent_service.exe', 'ogk_tray.exe', 'uninstall_service.bat')
    foreach ($file in $files) {
        if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $file) -PathType Leaf)) {
            throw "Missing $file. Extract the complete OGK release before installing."
        }
    }
    $address = (Read-Host 'OGK server URL (https://server:port)').Trim().TrimEnd('/')
    $serverUri = $null
    if (-not [Uri]::TryCreate($address, [UriKind]::Absolute, [ref]$serverUri) -or
            $serverUri.Scheme -ne 'https' -or -not $serverUri.Host -or $serverUri.UserInfo -or
            $serverUri.AbsolutePath -ne '/' -or $serverUri.Query -or $serverUri.Fragment) {
        throw 'Enter the HTTPS address of the server with no path, query or credentials.'
    }
    $fingerprint = ((Read-Host 'Server certificate SHA-256 fingerprint') -replace '[:\s]', '').ToLowerInvariant()
    if ($fingerprint -notmatch '\A[0-9a-f]{64}\z') { throw 'Expected 64 hexadecimal characters.' }
    $username = (Read-Host 'Local Windows account of the child').Trim()
    $child = Get-LocalUser -Name $username
    if (-not $child.Enabled -or ($child.SID.Value -in (Get-LocalGroupMember -SID 'S-1-5-32-544').SID.Value)) {
        throw 'Select an enabled standard local Windows account of the child.'
    }
    $pairCode = (Read-Host 'One-time pairing code from the parent dashboard').Trim().ToUpperInvariant()
    if ($pairCode -notmatch '\A[A-Z0-9]{8}\z') { throw 'Expected an eight-character pairing code.' }

    $dataPath = Join-Path $env:ProgramData 'OGKAgent'
    $installPath = Join-Path $env:ProgramFiles 'OGKAgent'
    New-Item -Path $dataPath, $installPath -ItemType Directory -Force | Out-Null
    $childAccess = '*{0}:(RX)' -f $child.SID.Value
    Set-FilePermissions $dataPath @('/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F',
        '*S-1-5-32-544:(OI)(CI)F', $childAccess)
    Set-FilePermissions $installPath @('/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F',
        '*S-1-5-32-544:(OI)(CI)F', '*S-1-5-32-545:(OI)(CI)RX')

    $service = Get-Service -Name $serviceName -ErrorAction SilentlyContinue
    if ($service -and $service.Status -ne 'Stopped') {
        $restartOnFailure = $true
        Stop-Service -Name $serviceName
        $service.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(15))
    }
    $trayPath = Join-Path $installPath 'ogk_tray.exe'
    Get-Process -Name 'ogk_tray' -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -eq $trayPath } | Stop-Process
    foreach ($file in $files) {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $installPath -Force
    }
    $blocklistSrc = Join-Path $PSScriptRoot 'blocklist.json'
    if (Test-Path -LiteralPath $blocklistSrc -PathType Leaf) {
        Copy-Item -LiteralPath $blocklistSrc -Destination $installPath -Force
    }

    $config = @{
        server_url = $serverUri.GetLeftPart([UriPartial]::Authority)
        cert_sha256 = $fingerprint
        lock_windows_user = "$env:COMPUTERNAME\$($child.Name)"
    }
    $env:OGK_SERVER_URL = $config.server_url
    $env:OGK_CERT_SHA256 = $config.cert_sha256
    $env:OGK_LOCK_WINDOWS_USER = $config.lock_windows_user
    $env:OGK_AGENT_DATA = $dataPath
    & (Join-Path $installPath 'agent_service.exe') enroll $pairCode
    if ($LASTEXITCODE -ne 0) { throw 'Pairing failed. Check the server address, certificate and code.' }

    $configPath = Join-Path $dataPath 'agent_config.json'
    [IO.File]::WriteAllText($configPath, ($config | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    Set-FilePermissions $configPath @('/reset')
    Set-FilePermissions $configPath @('/grant:r', ('*{0}:R' -f $child.SID.Value))

    $serviceCommand = '"{0}"' -f (Join-Path $installPath 'agent_service.exe')
    if ($service) {
        $serviceCim = Get-CimInstance Win32_Service -Filter "Name='$serviceName'"
        $change = Invoke-CimMethod -InputObject $serviceCim -MethodName Change -Arguments @{
            PathName = $serviceCommand; StartMode = 'Automatic'; StartName = 'LocalSystem'
        }
        if ($change.ReturnValue -ne 0) { throw "Could not update the Windows service ($($change.ReturnValue))." }
    } else {
        $service = New-Service -Name $serviceName -BinaryPathName $serviceCommand -StartupType Automatic
    }
    & sc.exe failure $serviceName reset= 86400 actions= restart/5000/restart/5000/restart/5000
    if ($LASTEXITCODE -ne 0) { throw 'Could not configure Windows service recovery.' }

    $runKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run'
    New-ItemProperty -Path $runKey -Name OGKTray -Value ('"{0}"' -f $trayPath) -PropertyType String -Force | Out-Null
    Start-Service -Name $serviceName
    $service.WaitForStatus('Running', [TimeSpan]::FromSeconds(15))
    Write-Host 'OGK Agent is running. Sign in with the child account to start the tray icon.'
    $success = $true
} catch {
    Write-Host $_.Exception.Message
} finally {
    if (-not $success -and $restartOnFailure) {
        Start-Service -Name $serviceName -ErrorAction SilentlyContinue
    }
}
if (-not $success) { exit 1 }
