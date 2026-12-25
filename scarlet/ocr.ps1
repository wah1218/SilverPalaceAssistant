# Windows 內建的離線文字辨識。從標準輸入讀圖（PNG 的 base64，一行一張），每張回一行 JSON：[[x, y, w, h, 文字], ...]
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
$reader = New-Object IO.StreamReader([Console]::OpenStandardInput(), (New-Object Text.UTF8Encoding $false))
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[void][Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
[void][Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
[void][Windows.Storage.Streams.IRandomAccessStream, Windows.Foundation, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Wait-Op($op, $type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(); $t.Result }
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language 'zh-Hant-TW'))
if ($null -eq $engine) { [Console]::WriteLine('NO_ENGINE'); exit 1 }
[Console]::WriteLine('READY')
while ($null -ne ($data = $reader.ReadLine())) {
    $out = New-Object Collections.ArrayList
    try {
        $mem = New-Object IO.MemoryStream (, [Convert]::FromBase64String($data))
        $stream = [IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($mem)
        try {
            $dec = Wait-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bmp = Wait-Op ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
            $res = Wait-Op ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
            foreach ($line in $res.Lines) {
                $x0 = 1e9; $y0 = 1e9; $x1 = 0; $y1 = 0; $text = ''
                foreach ($w in $line.Words) {
                    $r = $w.BoundingRect; $text += $w.Text
                    $x0 = [Math]::Min($x0, $r.X); $y0 = [Math]::Min($y0, $r.Y)
                    $x1 = [Math]::Max($x1, $r.X + $r.Width); $y1 = [Math]::Max($y1, $r.Y + $r.Height)
                }
                [void]$out.Add(@([int]$x0, [int]$y0, [int]($x1 - $x0), [int]($y1 - $y0), $text))
            }
        } finally { $stream.Dispose(); $mem.Dispose() }
        [Console]::WriteLine((ConvertTo-Json -Compress -InputObject @($out)))
    } catch { [Console]::WriteLine('ERROR ' + $_.Exception.Message.Replace("`n", ' ')) }
}