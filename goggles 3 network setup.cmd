
@echo off
setlocal
title DJI Goggles 3 Network Setup

:: Automatically request Administrator privileges
net session >nul 2>&1
if not "%errorlevel%"=="0" (
    echo Requesting Administrator privileges...
    set "VISOR_SETUP=%~f0"
    powershell -NoProfile -Command "Start-Process -FilePath $env:VISOR_SETUP -Verb RunAs"
    exit /b
)

echo.
echo ==========================================
echo     DJI Goggles 3 RNDIS Network Setup
echo ==========================================
echo.

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
 "$ErrorActionPreference='Stop';" ^
 "$adapters = @(Get-NetAdapter -IncludeHidden | Where-Object { $_.InterfaceDescription -match 'Remote NDIS' -or $_.Name -match 'RNDIS' });" ^
 "if ($adapters.Count -eq 0) { Write-Host 'ERROR: No Remote NDIS adapter found. Connect the Goggles by USB.' -ForegroundColor Red; exit 2 };" ^
 "if ($adapters.Count -gt 1) { $active = @($adapters | Where-Object Status -eq 'Up'); if ($active.Count -eq 1) { $adapter = $active[0] } else { Write-Host 'Multiple RNDIS adapters found. Cannot safely choose:' -ForegroundColor Red; $adapters | Format-Table Name,InterfaceDescription,Status,ifIndex; exit 3 } } else { $adapter = $adapters[0] };" ^
 "Write-Host ('Found adapter: ' + $adapter.Name) -ForegroundColor Green;" ^
 "$adapter | Format-List Name,InterfaceDescription,Status,ifIndex;" ^
 "Write-Host 'This replaces other IPv4 addresses with 192.168.60.1/24, requests a Private profile and allows outbound TCP to 192.168.60.2:9100.' -ForegroundColor Yellow;" ^
 "if ((Read-Host 'Confirm this is the goggles adapter by typing YES') -ne 'YES') { Write-Host 'Cancelled.'; exit 4 };" ^
 "$idx = $adapter.ifIndex;" ^
 "$old = @(Get-NetIPAddress -InterfaceIndex $idx -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -ne '192.168.60.1' -and $_.PrefixOrigin -ne 'WellKnown' });" ^
 "foreach ($ip in $old) { Remove-NetIPAddress -InterfaceIndex $idx -IPAddress $ip.IPAddress -Confirm:$false -ErrorAction SilentlyContinue };" ^
 "$current = Get-NetIPAddress -InterfaceIndex $idx -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object IPAddress -eq '192.168.60.1';" ^
 "if (-not $current) { New-NetIPAddress -InterfaceIndex $idx -IPAddress '192.168.60.1' -PrefixLength 24 | Out-Null };" ^
 "Set-NetConnectionProfile -InterfaceIndex $idx -NetworkCategory Private -ErrorAction SilentlyContinue;" ^
 "$rule = Get-NetFirewallRule -DisplayName 'DJI Goggles 3 TCP 9100' -ErrorAction SilentlyContinue;" ^
 "if (-not $rule) { New-NetFirewallRule -DisplayName 'DJI Goggles 3 TCP 9100' -Direction Outbound -Action Allow -Protocol TCP -RemoteAddress '192.168.60.2' -RemotePort 9100 -Profile Any -Enabled True | Out-Null };" ^
 "Write-Host ''; Write-Host 'Network configuration:' -ForegroundColor Cyan;" ^
 "Get-NetIPConfiguration -InterfaceIndex $idx | Format-List InterfaceAlias,IPv4Address,IPv4DefaultGateway;" ^
 "Get-NetConnectionProfile -InterfaceIndex $idx | Format-Table InterfaceAlias,NetworkCategory -AutoSize;" ^
 "Write-Host 'Testing Goggles ping...'; if (Test-Connection '192.168.60.2' -Count 2 -Quiet) { Write-Host 'Goggles reachable.' -ForegroundColor Green } else { Write-Host 'No ping response. This does not necessarily mean TCP video is unavailable.' -ForegroundColor Yellow }"

if errorlevel 1 (
    echo.
    echo Setup failed. Check the error above.
) else (
    echo.
    echo Setup finished.
)

echo.
pause
