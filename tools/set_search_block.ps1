param([Parameter(Mandatory=$true)][int]$Enabled)
$ErrorActionPreference = 'Stop'
$key = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Explorer\AppKey\5'
$regKey = 'HKLM\Software\Microsoft\Windows\CurrentVersion\Explorer\AppKey\5'
$backup = Join-Path $PSScriptRoot 'AppKey5.original.reg'
$absentMarker = Join-Path $PSScriptRoot 'AppKey5.original.absent'

if ($Enabled -eq 1) {
    if (-not (Test-Path $backup) -and -not (Test-Path $absentMarker)) {
        if (Test-Path $key) {
            & reg.exe export $regKey $backup /y | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'Failed to back up AppKey\5' }
        } else {
            New-Item -Path $absentMarker -ItemType File -Force | Out-Null
        }
    }
    New-Item -Path $key -Force | Out-Null
    Remove-ItemProperty -Path $key -Name Association -Force -ErrorAction SilentlyContinue
    New-ItemProperty -Path $key -Name ShellExecute -PropertyType String -Value '' -Force | Out-Null
    Write-Output 'ENABLED'
} else {
    if (Test-Path $backup) {
        & reg.exe import $backup | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Failed to restore AppKey\5' }
    } else {
        Remove-Item -Path $key -Recurse -Force -ErrorAction SilentlyContinue
    }
    Write-Output 'RESTORED'
}
