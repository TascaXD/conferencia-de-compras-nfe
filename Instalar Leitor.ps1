# Run in a normal PowerShell. Only the verified package copy is elevated.
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot 'python\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    $python = Join-Path $env:LOCALAPPDATA 'Python\pythoncore-3.14-64\python.exe'
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'O Python 3.14 do projeto não foi localizado.' }
$readerVersion = 52
$targetName = "ConferenciaComprasLeitor-v$readerVersion"
$readerStage = Join-Path ([IO.Path]::GetTempPath()) ('conferencia-leitor-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $readerStage
$readerZip = Join-Path $readerStage 'leitor.zip'
Write-Output 'PROGRESSO:5:Iniciando instalador do leitor…'
try {
    & $python -B -X utf8 (Join-Path $PSScriptRoot 'preparar_leitor.py') $readerZip
    if ($LASTEXITCODE -ne 0) { throw 'Falha ao montar o pacote do leitor.' }
    Write-Output 'PROGRESSO:70:Verificando instalação atual…'
    $programFiles = [Environment]::GetFolderPath([Environment+SpecialFolder]::ProgramFiles)
    if ([string]::IsNullOrWhiteSpace($programFiles)) { throw 'A pasta Arquivos de Programas não foi localizada.' }
    $existingTarget = Join-Path $programFiles $targetName
    & $python -B -X utf8 (Join-Path $PSScriptRoot 'preparar_leitor.py') --comparar $existingTarget $readerZip
    switch ($LASTEXITCODE) {
        0 { }
        22 {
            Write-Output 'Esta versão já está instalada com o mesmo conteúdo.'
            return
        }
        25 {
            throw "A pasta $targetName já existe com conteúdo diferente. Atualize a versão do leitor antes de instalar."
        }
        default { throw "Falha ao comparar a instalação atual do leitor. Código $LASTEXITCODE." }
    }
    $digest = (Get-FileHash -LiteralPath $readerZip -Algorithm SHA256).Hash
    $installCode = @'

$ErrorActionPreference = 'Stop'
$stage = $null
try {
    $package = 'ZIP_PLACEHOLDER'
    $expected = 'HASH_PLACEHOLDER'
    $base = [Environment]::GetFolderPath([Environment+SpecialFolder]::ProgramFiles)
    if ([string]::IsNullOrWhiteSpace($base)) { exit 21 }
    $target = Join-Path $base 'TARGET_NAME_PLACEHOLDER'
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $stream = [IO.File]::Open($package,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    try {
        $sha = [Security.Cryptography.SHA256]::Create()
        try { $hash = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '') }
        finally { $sha.Dispose() }
        if ($hash -ne $expected) { exit 23 }
        $stream.Position = 0
        $archive = [IO.Compression.ZipArchive]::new($stream,[IO.Compression.ZipArchiveMode]::Read,$true)
        try {
            if (Test-Path -LiteralPath $target) {
                if (-not (Test-Path -LiteralPath $target -PathType Container)) { exit 25 }
                $zipHashes = @{}
                foreach ($entry in $archive.Entries) {
                    if ($entry.FullName.EndsWith('/')) { continue }
                    $entryStream = $entry.Open()
                    try {
                        $entrySha = [Security.Cryptography.SHA256]::Create()
                        try { $zipHashes[$entry.FullName.Replace('\', '/')] = [BitConverter]::ToString($entrySha.ComputeHash($entryStream)).Replace('-', '') }
                        finally { $entrySha.Dispose() }
                    } finally { $entryStream.Dispose() }
                }
                $dirHashes = @{}
                foreach ($file in [IO.Directory]::EnumerateFiles($target, '*', [IO.SearchOption]::AllDirectories)) {
                    $rel = $file.Substring($target.Length).TrimStart('\', '/').Replace('\', '/')
                    if (($rel -split '/') -contains '__pycache__') { continue }
                    $fileStream = [IO.File]::Open($file,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
                    try {
                        $fileSha = [Security.Cryptography.SHA256]::Create()
                        try { $dirHashes[$rel] = [BitConverter]::ToString($fileSha.ComputeHash($fileStream)).Replace('-', '') }
                        finally { $fileSha.Dispose() }
                    } finally { $fileStream.Dispose() }
                }
                if ($zipHashes.Count -ne $dirHashes.Count) { exit 25 }
                foreach ($k in $zipHashes.Keys) {
                    if (-not $dirHashes.ContainsKey($k) -or $dirHashes[$k] -ne $zipHashes[$k]) { exit 25 }
                }
                exit 22
            }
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
            [IO.Compression.ZipFileExtensions]::ExtractToDirectory($archive, $stage)
            [IO.Directory]::Move($stage, $target)
            $stage = $null
            exit 0
        } finally { $archive.Dispose() }
    } finally { $stream.Dispose() }
} catch {
    if ($stage -and (Test-Path -LiteralPath $stage)) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
    exit 24
}

'@
    $installCode = $installCode.Replace('ZIP_PLACEHOLDER', $readerZip.Replace("'", "''")).Replace('HASH_PLACEHOLDER', $digest).Replace('TARGET_NAME_PLACEHOLDER', $targetName.Replace("'", "''"))
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($installCode))
    $windowsPowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    Write-Output 'PROGRESSO:80:Aguardando permissão do Windows (UAC) e instalando…'
    $process = Start-Process -FilePath $windowsPowerShell -ArgumentList @('-NoProfile','-NonInteractive','-EncodedCommand',$encoded) -Verb RunAs -WindowStyle Hidden -PassThru -Wait
    switch ($process.ExitCode) {
        0 { Write-Output 'PROGRESSO:100:Leitor atualizado.' ; Write-Output 'Leitor instalado.' }
        21 { throw 'A pasta Arquivos de Programas não foi localizada.' }
        22 { Write-Output 'Esta versão já está instalada com o mesmo conteúdo.' }
        23 { throw 'O conteúdo do pacote mudou antes da instalação.' }
        25 { throw "A pasta $targetName já existe com conteúdo diferente. Atualize a versão do leitor antes de instalar." }
        default { throw "Falha na instalação protegida. Código $($process.ExitCode)." }
    }
} finally {
    if (Test-Path -LiteralPath $readerZip -PathType Leaf) { Remove-Item -LiteralPath $readerZip }
    if (Test-Path -LiteralPath $readerStage -PathType Container) { Remove-Item -LiteralPath $readerStage }
}
