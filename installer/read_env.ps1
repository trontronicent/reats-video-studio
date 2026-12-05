# Prints one value of a .env file into a UTF-8 file, for the .bat launchers.
# cmd's own "for /f" cannot read UTF-16 files, trips over spaces around "=" and keeps inline comments.
# Same rules as installer/envfile.py: BOMs, "export ", quotes, " # comment", the last entry wins.
param([string]$Path, [string]$Key, [string]$Out)
$ErrorActionPreference = 'Stop'
$value = $null
# decoded like envfile.decode_text: UTF-16 with BOM, else UTF-8 (with or without BOM), else ANSI (Windows-1252)
$raw = [IO.File]::ReadAllBytes($Path)
if ($raw.Length -ge 2 -and $raw[0] -eq 0xFF -and $raw[1] -eq 0xFE) {
    $content = [Text.Encoding]::Unicode.GetString($raw, 2, $raw.Length - 2)
} elseif ($raw.Length -ge 2 -and $raw[0] -eq 0xFE -and $raw[1] -eq 0xFF) {
    $content = [Text.Encoding]::BigEndianUnicode.GetString($raw, 2, $raw.Length - 2)
} else {
    try {
        $content = (New-Object Text.UTF8Encoding $false, $true).GetString($raw)
    } catch [Text.DecoderFallbackException] {
        $content = [Text.Encoding]::GetEncoding(1252).GetString($raw)
    }
}
$content = $content.TrimStart([char]0xFEFF)
foreach ($line in $content -split "`r?`n") {
    $text = $line.Trim() -replace '^export\s+', ''
    if ($text -notmatch ('^' + [regex]::Escape($Key) + '\s*=(.*)$')) { continue }
    $v = $Matches[1].Trim()
    if ($v.Length -ge 2 -and ($v[0] -eq '"' -or $v[0] -eq "'") -and $v[$v.Length - 1] -eq $v[0]) {
        $v = $v.Substring(1, $v.Length - 2)
    } else {
        $v = ($v -replace '\s+#.*$', '').Trim()
    }
    $value = $v.Replace('"', '')
}
if ($value) { [IO.File]::WriteAllText($Out, $value + "`r`n", (New-Object Text.UTF8Encoding $false)) }
