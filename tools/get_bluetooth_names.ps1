[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Get-PnpDevice -Class Bluetooth |
    Where-Object { $_.InstanceId -like 'BTHLE\DEV_*' -and $_.FriendlyName } |
    Select-Object FriendlyName,InstanceId |
    ConvertTo-Json -Compress
