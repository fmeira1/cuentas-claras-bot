# OCR local con el motor de Windows 10/11. Recibe rutas de imagenes y devuelve JSON {ruta: [lineas]}.
param([Parameter(Mandatory=$true)][string]$Lista, [Parameter(Mandatory=$true)][string]$Salida)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics,ContentType=WindowsRuntime] | Out-Null
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Wait-Op($op, $tipo) {
  $t = $asTask.MakeGenericMethod($tipo).Invoke($null, @($op)); $t.Wait() | Out-Null; $t.Result
}
$motor = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $motor) { throw 'Windows no tiene un idioma con OCR instalado.' }
$res = @{}
foreach ($ruta in [IO.File]::ReadAllLines($Lista)) {
  if (-not $ruta) { continue }
  $f = Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ruta)) ([Windows.Storage.StorageFile])
  $s = Wait-Op ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  try {
    $d = Wait-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $b = Wait-Op ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $o = Wait-Op ($motor.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult])
    $res[$ruta] = @($o.Lines | ForEach-Object { $_.Text })
  } finally { $s.Dispose() }
}
[IO.File]::WriteAllText($Salida, (ConvertTo-Json $res -Depth 4))
