param(
    [string]$Server = '176.123.165.39',
    [string]$SshUser = 'user1',
    [string]$KeyPath = (Join-Path $env:USERPROFILE 'Desktop\id_rsa'),
    [string]$RemoteApiDir
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$appDir = Join-Path $projectRoot 'app'
$buildDir = Join-Path $env:TEMP "doska-build-$(Get-Date -Format 'yyyyMMddTHHmmss')"
$buildAppDir = Join-Path $buildDir 'app'
$distDir = Join-Path $buildAppDir 'dist'
$remoteScript = Join-Path $PSScriptRoot 'activate-release.sh'
$remoteApiScript = Join-Path $PSScriptRoot 'activate-api.sh'
$release = Get-Date -Format 'yyyyMMddTHHmmss'
$archiveName = "doska-$release.tar.gz"
$archivePath = Join-Path $env:TEMP $archiveName
$apiArchiveName = "doska-api-$release.tar.gz"
$apiArchivePath = Join-Path $env:TEMP $apiArchiveName

if ($RemoteApiDir -notmatch '^/[A-Za-z0-9_./-]+$' -or $RemoteApiDir.Contains('..')) {
    throw 'Pass -RemoteApiDir with the absolute path of the existing Docker Compose project on the server.'
}
$sshTarget = "${SshUser}@${Server}"
$sshOptions = @('-i', $KeyPath, '-o', 'IdentitiesOnly=yes', '-o', 'ConnectTimeout=15')
$sshDirectories = @(
    (Join-Path $env:WINDIR 'Sysnative\OpenSSH'),
    (Join-Path $env:WINDIR 'System32\OpenSSH')
)
if ($env:ProgramW6432) { $sshDirectories += Join-Path $env:ProgramW6432 'Git\usr\bin' }
if ($env:ProgramFiles) { $sshDirectories += Join-Path $env:ProgramFiles 'Git\usr\bin' }

foreach ($directory in $sshDirectories) {
    $candidateScp = Join-Path $directory 'scp.exe'
    $candidateSsh = Join-Path $directory 'ssh.exe'
    if ((Test-Path -LiteralPath $candidateScp -PathType Leaf) -and
        (Test-Path -LiteralPath $candidateSsh -PathType Leaf)) {
        $scpExe = $candidateScp
        $sshExe = $candidateSsh
        break
    }
}
if (-not $scpExe) {
    $scpCommand = Get-Command scp.exe -ErrorAction SilentlyContinue
    $sshCommand = Get-Command ssh.exe -ErrorAction SilentlyContinue
    if (-not $scpCommand -or -not $sshCommand) {
        throw 'scp.exe and ssh.exe were not found. Install the Windows OpenSSH Client or Git for Windows.'
    }
    $scpExe = $scpCommand.Source
    $sshExe = $sshCommand.Source
}

if (-not (Test-Path -LiteralPath $KeyPath -PathType Leaf)) {
    throw "SSH key not found: $KeyPath"
}
if (-not (Test-Path -LiteralPath $remoteScript -PathType Leaf)) {
    throw "Remote deploy script not found: $remoteScript"
}
if (-not (Test-Path -LiteralPath $remoteApiScript -PathType Leaf)) {
    throw "Remote API deploy script not found: $remoteApiScript"
}

try {
    New-Item -ItemType Directory -Path $buildAppDir -Force | Out-Null
    Get-ChildItem -LiteralPath $appDir -Force | Where-Object { $_.Name -notin @('node_modules', 'dist') } |
        ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $buildAppDir -Recurse -Force }
    Copy-Item -LiteralPath (Join-Path $projectRoot 'assets') -Destination $buildDir -Recurse -Force
    Push-Location $buildAppDir
    try {
        & npm.cmd ci
        if ($LASTEXITCODE -ne 0) { throw 'npm ci failed.' }
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw 'Build failed.' }
    }
    finally {
        Pop-Location
    }

    if (-not (Test-Path -LiteralPath (Join-Path $distDir 'index.html') -PathType Leaf)) {
        throw 'Build did not produce dist/index.html.'
    }

    & tar.exe -czf $archivePath -C $distDir .
    if ($LASTEXITCODE -ne 0) { throw 'Could not pack dist.' }
    & tar.exe -czf $apiArchivePath -C $projectRoot server compose.yaml
    if ($LASTEXITCODE -ne 0) { throw 'Could not pack API.' }

    & $scpExe @sshOptions $archivePath $apiArchivePath $remoteScript $remoteApiScript "${sshTarget}:/tmp/"
    if ($LASTEXITCODE -ne 0) {
        throw 'Upload failed. Check SSH access (and turn off VPN if it blocks SSH), then retry.'
    }

    & $sshExe @sshOptions -tt $sshTarget "sudo test -L /var/www/doska/current && sudo test -f $RemoteApiDir/compose.yaml && sudo test -d $RemoteApiDir/server"
    if ($LASTEXITCODE -ne 0) { throw 'Existing site symlink or API Compose project was not found. Nothing was deployed.' }

    & $sshExe @sshOptions -tt $sshTarget "sudo bash /tmp/activate-api.sh /tmp/$apiArchiveName $RemoteApiDir"
    if ($LASTEXITCODE -ne 0) { throw 'API deployment failed. The site was not switched to the new client.' }

    & $sshExe @sshOptions -tt $sshTarget "sudo bash /tmp/activate-release.sh /tmp/$archiveName $release"
    if ($LASTEXITCODE -ne 0) { throw 'Server activation failed. The previous site should still be available; check the SSH output.' }

    Write-Host "Deployed client, API and Gotenberg to https://doska.vtbdev.ru/ (release $release)."
}
finally {
    Remove-Item -LiteralPath $archivePath -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $apiArchivePath -ErrorAction SilentlyContinue
    $tempRoot = [IO.Path]::GetFullPath($env:TEMP).TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
    $resolvedBuildDir = [IO.Path]::GetFullPath($buildDir)
    if ($resolvedBuildDir.StartsWith($tempRoot, [StringComparison]::OrdinalIgnoreCase) -and
        (Test-Path -LiteralPath $resolvedBuildDir -PathType Container)) {
        Remove-Item -LiteralPath $resolvedBuildDir -Recurse -Force
    }
}
