# Frena el bot que corre en segundo plano (y a quien lo vuelve a abrir).
$carpeta = Split-Path $PSScriptRoot -Leaf
Get-CimInstance Win32_Process |
  Where-Object { $_.Name -eq 'wscript.exe' -and $_.CommandLine -like "*$carpeta*iniciar.vbs*" } |
  ForEach-Object {
    $padre = $_.ProcessId
    Stop-Process -Id $padre -Force
    Get-CimInstance Win32_Process -Filter "ParentProcessId=$padre" | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  }
