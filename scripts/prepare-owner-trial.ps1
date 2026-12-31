#Requires -Version 5.1
<#
  Run in an unelevated, no-profile Windows PowerShell process from the
  installed, reviewed release. This script never fetches a network remote.
  Only public release pins and an approved local coding profile are copied.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ReleaseFile,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{64}$')][string]$ReleaseSha256,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{40}$')][string]$Base,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{40}$')][string]$Tree,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{64}$')][string]$CodingSha256,
    [switch]$PrepareOnly
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$sid = $identity.User.Value
if ($PSVersionTable.PSEdition -ne 'Desktop' -or
    [Security.Principal.WindowsPrincipal]::new($identity).IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator) -or
    $sid -cnotmatch '^S-1-5-21-\d+-\d+-\d+-\d+$' -or
    @(Get-ChildItem Env: | Where-Object Name -Match '^(JARVIS_|GIT_|PYTHONPATH$|PYTHONHOME$)').Count) {
    throw 'Use a fresh non-elevated Windows PowerShell without JARVIS or Git overrides.'
}
$installed = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$git = 'C:\Program Files\Git\mingw64\bin\git.exe'
$python = Join-Path $installed 'apps\api\.venv\Scripts\python.exe'
$approved = Join-Path $installed "apps\api\data\model-qualification\approved\coding\$CodingSha256.json"
function Read-TrialInput([string]$File, [string]$Expected) {
    $item = Get-Item -LiteralPath $File -Force
    if ($item.PSIsContainer -or $item.Length -gt 2MB -or
        ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Unexpected input file' }
    $raw = [IO.File]::ReadAllBytes($item.FullName)
    $hash = [Security.Cryptography.SHA256]::Create()
    try { $pin = [BitConverter]::ToString($hash.ComputeHash($raw)).Replace('-','').ToLowerInvariant() }
    finally { $hash.Dispose() }
    if ($pin -cne $Expected) { throw 'Reviewed file changed' }
    return ,$raw
}
$raw = Read-TrialInput $ReleaseFile $ReleaseSha256
$release = [Text.Encoding]::ASCII.GetString($raw) | ConvertFrom-Json
if ($release.operator_sid -cne $sid -or $release.release -cnotmatch '^release-[a-f0-9]{40}$' -or
    $release.git_sha256 -cne (Get-FileHash -LiteralPath $git).Hash.ToLowerInvariant()) {
    throw 'Reviewed user or native Git pin differs'
}
$coding = Read-TrialInput $approved $CodingSha256
$gitFlags = @('--no-optional-locks', '--no-replace-objects', '-c','core.hooksPath=NUL',
    '-c','core.fsmonitor=false','-c','core.autocrlf=false','-c','gc.auto=0',
    '-c','maintenance.auto=false','-c','protocol.allow=never')
function Invoke-TrialGit([string]$Directory, [string[]]$Arguments) {
    $answer = & $git @gitFlags -C $Directory @Arguments
    if ($LASTEXITCODE -ne 0) { throw 'Local Git operation failed' }
    return $answer
}
function New-TrialDirectory([string]$Directory) {
    if ([IO.Directory]::Exists($Directory) -or [IO.File]::Exists($Directory)) {
        throw 'Trial directories must be new'
    }
    $acl = [Security.AccessControl.DirectorySecurity]::new()
    $acl.SetSecurityDescriptorSddlForm("O:$($sid)D:P(A;OICI;FA;;;$sid)(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)")
    $dir = [IO.Directory]::CreateDirectory($Directory,$acl)
    $actual = Get-Acl -LiteralPath $dir.FullName
    if (($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $actual.GetOwner([Security.Principal.SecurityIdentifier]).Value -cne $sid -or
        -not $actual.AreAccessRulesProtected) { throw 'Trial directory custody failed' }
    foreach ($rule in $actual.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {
        if ($rule.IdentityReference.Value -notin @($sid,'S-1-5-18','S-1-5-32-544')) {
            throw 'Unexpected trial directory principal'
        }
    }
}
$overrides = @{
    GIT_CONFIG_NOSYSTEM='1'
    GIT_CONFIG_GLOBAL='NUL'
    GIT_NO_LAZY_FETCH='1'
    GIT_TERMINAL_PROMPT='0'
}
try {
    foreach ($key in $overrides.Keys) { [Environment]::SetEnvironmentVariable($key,$overrides[$key],'Process') }
    if ((Invoke-TrialGit $installed @('rev-parse','HEAD')) -cne $Base -or
        (Invoke-TrialGit $installed @('rev-parse','HEAD^{tree}')) -cne $Tree -or
        (Invoke-TrialGit $installed @('status','--porcelain','--untracked-files=normal'))) {
        throw 'Expected the clean installed commit and reviewed tree'
    }
    if ((Get-Item -LiteralPath 'C:\Jarvis').Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Unexpected trial parent'
    }
    $trial = Join-Path 'C:\Jarvis' ('Trial-'+[guid]::NewGuid().ToString('N'))
    New-TrialDirectory $trial
    $source = Join-Path $trial 'source'
    $profile = Join-Path $trial 'data\model-qualification\approved\coding'
    foreach ($name in @('source','trees','data','data\model-qualification',
                        'data\model-qualification\approved','data\model-qualification\approved\coding')) {
        New-TrialDirectory (Join-Path $trial $name)
    }
    [IO.File]::WriteAllBytes((Join-Path $trial 'release.json'),$raw)
    [IO.File]::WriteAllBytes((Join-Path $profile "$CodingSha256.json"),$coding)
    $uri = [Uri]::new($installed,[UriKind]::Absolute)
    if (-not $uri.IsFile -or $uri.IsUnc) { throw 'Local installed Git repository required' }
    $null = Invoke-TrialGit $source @('init','--template=','--initial-branch=main')
    $null = Invoke-TrialGit $source @('-c','protocol.file.allow=always','fetch','--no-tags','--depth=1',
        '--no-auto-maintenance','--no-write-fetch-head',$uri.AbsoluteUri,$Base)
    $null = Invoke-TrialGit $source @('remote','add','origin','https://github.com/DrewDiStefano11/jarvis-agent-ecosystem.git')
    $null = Invoke-TrialGit $source @('update-ref','refs/remotes/origin/main',$Base)
    $null = Invoke-TrialGit $source @('switch','--create','main','--no-track',$Base)
    if ((Invoke-TrialGit $source @('rev-parse','HEAD')) -cne $Base -or
        (Invoke-TrialGit $source @('rev-parse','HEAD^{tree}')) -cne $Tree -or
        (Invoke-TrialGit $source @('status','--porcelain'))) { throw 'Offline copy failed verification' }
}
finally {
    foreach ($key in $overrides.Keys) { [Environment]::SetEnvironmentVariable($key,$null,'Process') }
}
Write-Output "Disposable directory $trial"
if ($PrepareOnly) { return }
Push-Location -LiteralPath $trial
try {
    & $python -I -B -m app.development_agent.owner_trial --release-sha256 $ReleaseSha256 --coding-sha256 $CodingSha256 --base $Base
    if ($LASTEXITCODE -ne 0) { throw 'Exercise did not complete. Preserve the directory for inspection.' }
}
finally { Pop-Location }
