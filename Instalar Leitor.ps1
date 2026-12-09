# Run in a normal PowerShell. Only the verified package copy is elevated.
$ErrorActionPreference = 'Stop'
$python = Join-Path $env:LOCALAPPDATA 'Python\pythoncore-3.14-64\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'O Python 3.14 do projeto não foi localizado.' }
$readerStage = Join-Path ([IO.Path]::GetTempPath()) ('conferencia-leitor-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $readerStage
$readerZip = Join-Path $readerStage 'leitor.zip'
try {
    & $python -B -X utf8 (Join-Path $PSScriptRoot 'preparar_leitor.py') $readerZip
    if ($LASTEXITCODE -ne 0) { throw 'Falha ao montar o pacote do leitor.' }
    $digest = (Get-FileHash -LiteralPath $readerZip -Algorithm SHA256).Hash
    $installCode = @'

$ErrorActionPreference = 'Stop'
try {
    $package = 'ZIP_PLACEHOLDER'
    $expected = 'HASH_PLACEHOLDER'
    $base = [Environment]::GetFolderPath([Environment+SpecialFolder]::ProgramFiles)
    if ([string]::IsNullOrWhiteSpace($base)) { exit 21 }
    $target = Join-Path $base 'ConferenciaComprasLeitor-v15'
    if (Test-Path -LiteralPath $target) { exit 22 }
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $stream = [IO.File]::Open($package,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    try {
        $sha = [Security.Cryptography.SHA256]::Create()
        try { $hash = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }
        finally { $sha.Dispose() }
        if ($hash -ne $expected) { exit 23 }
        $stream.Position = 0
        $stage = Join-Path $base ('ConferenciaComprasInstalacao-' + [Guid]::NewGuid().ToString('N'))
        $directory = [IO.Directory]::CreateDirectory($stage)
        $security = $directory.GetAccessControl()
        $security.SetAccessRuleProtection($true,$false)
        $administrators = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
        $security.SetOwner($administrators)
        $inherit = 'ContainerInherit,ObjectInherit'
        foreach ($entry in @(@('S-1-5-18','FullControl'), @('S-1-5-32-544','FullControl'), @('S-1-5-32-545','ReadAndExecute'))) {
            $sid = [Security.Principal.SecurityIdentifier]::new($entry[0])
            $rule = [Security.AccessControl.FileSystemAccessRule]::new($sid,$entry[1],$inherit,'None','Allow')
            $security.SetAccessRule($rule)
        }
        $directory.SetAccessControl($security)
        $archive = [IO.Compression.ZipArchive]::new($stream,[IO.Compression.ZipArchiveMode]::Read,$true)
        try { [IO.Compression.ZipFileExtensions]::ExtractToDirectory($archive, $stage) }
        finally { $archive.Dispose() }
        [IO.Directory]::Move($stage, $target)
        exit 0
    } finally { $stream.Dispose() }
} catch { exit 24 }

'@
    $installCode = $installCode.Replace('ZIP_PLACEHOLDER', $readerZip.Replace("'", "''")).Replace('HASH_PLACEHOLDER', $digest)
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($installCode))
    $windowsPowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $process = Start-Process -FilePath $windowsPowerShell -ArgumentList @('-NoProfile','-NonInteractive','-EncodedCommand',$encoded) -Verb RunAs -WindowStyle Hidden -PassThru -Wait
    switch ($process.ExitCode) {
        0 { Write-Output 'Leitor instalado.' }
        21 { throw 'A pasta Arquivos de Programas não foi localizada.' }
        22 { Write-Output 'Esta versão já está instalada.' }
        23 { throw 'O conteúdo do pacote mudou antes da instalação.' }
        default { throw "Falha na instalação protegida. Código $($process.ExitCode)." }
    }
} finally {
    if (Test-Path -LiteralPath $readerZip -PathType Leaf) { Remove-Item -LiteralPath $readerZip }
    if (Test-Path -LiteralPath $readerStage -PathType Container) { Remove-Item -LiteralPath $readerStage }
}
