#Requires -Version 5.1
#Requires -RunAsAdministrator
# Same-owner console only. No scheduled task, boot, network or service.
# Only the explicit media actions may configure the offline VM.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Check','Stage','Readback','Activate','Restore','PrepareMedia','RestoreMedia')][string]$Action,
    [Parameter(Mandatory)][ValidatePattern('^[0-9a-f]{64}$')][string]$ManifestSha256
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-StrictMode -Version Latest
if ($PSVersionTable.PSEdition -ne 'Desktop' -or -not [Environment]::Is64BitProcess) {
    throw 'Use a fresh elevated 64-bit Windows PowerShell without profiles.'
}
$env:PSModulePath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\Modules"
$env:Path = "$env:SystemRoot\System32;$env:SystemRoot"
$root = 'C:\Program Files\JarvisValidation-20261212'
$git = 'C:\Program Files\Git\mingw64\bin\git.exe'
$enrollmentPin = 'a2f719ca7a751bb677c245bd1995342a44f96c5555b6f43843386a29a4d6e975'
$oldStart = 'e3c5f75404a3eb6ffcaf495c304e91cbec8e700bf3a7a0d3f20737c7430c50e9'
$controlPin = '891c4accdf58f0d479e60e3475dfb6eb9ad916257f4e28836b376b632308d80e'
$start = Join-Path $root 'start-enrolled-guest.ps1'
$enrollment = Join-Path $root 'controller-enrollment-v1.json'
$trusted = @('S-1-5-32-544', 'S-1-5-18')
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$acl = [Security.AccessControl.FileSecurity]::new()
$acl.SetSecurityDescriptorSddlForm('O:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)')

function Assert-ProtectedItem([string]$File, [switch]$Strict) {
    $item = Get-Item -LiteralPath $File -Force
    $rights = Get-Acl -LiteralPath $File
    $owner = $rights.GetOwner([Security.Principal.SecurityIdentifier]).Value
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $owner -notin $trusted -or ($Strict -and
        ($owner -ne 'S-1-5-32-544' -or -not $rights.AreAccessRulesProtected))) {
        throw "Protected item or owner changed at $File"
    }
    foreach ($ace in $rights.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {
        if ($ace.AccessControlType -eq 'Allow' -and $ace.IdentityReference.Value -notin $trusted) {
            throw "Unexpected access at $File"
        }
    }
}
function New-PrivateFolder([string]$File) {
    if (Test-Path -LiteralPath $File) { throw "Existing directory preserved at $File" }
    $policy = [Security.AccessControl.DirectorySecurity]::new()
    $policy.SetSecurityDescriptorSddlForm('O:BAD:P(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)')
    [IO.DirectoryInfo]::new($File).Create($policy)
    Assert-ProtectedItem $File -Strict
}
function Assert-Pin([string]$File,[string]$Expected) {
    if ($Expected -cnotmatch '^[a-f0-9]{64}$' -or (Get-FileHash -LiteralPath $File).Hash -ne $Expected) {
        throw "SHA-256 mismatch at $File"
    }
}
function Read-Manifest([string]$File,[string]$Hash) {
    $stream = [IO.File]::Open($File,'Open','Read','Read')
    try {
        if ($stream.Length -gt 65536 -or (Get-FileHash -InputStream $stream).Hash -ne $Hash) {
            throw 'Unreviewed manifest'
        }
        $stream.Position = 0
        $reader = [IO.StreamReader]::new($stream)
        try { return ($reader.ReadToEnd() | ConvertFrom-Json) } finally { $reader.Dispose() }
    } finally { $stream.Dispose() }
}
function Save-PrivateFile([string]$File,[IO.Stream]$Content) {
    $out = [IO.FileStream]::new($File,[IO.FileMode]::CreateNew,
        [Security.AccessControl.FileSystemRights]::FullControl,[IO.FileShare]::None,1048576,
        [IO.FileOptions]::WriteThrough,$acl)
    try { $Content.CopyTo($out,1048576); $out.Flush($true) } finally { $out.Dispose() }
    Assert-ProtectedItem $File -Strict
}
function Copy-Verified([string]$File,[string]$Target,[string]$Expected) {
    $stream = [IO.File]::Open($File,'Open','Read','Read')
    try {
        if ((Get-FileHash -InputStream $stream).Hash -ne $Expected) { throw 'Staging input changed' }
        $stream.Position = 0
        Save-PrivateFile $Target $stream
        Assert-Pin $Target $Expected
    } finally { $stream.Dispose() }
}
function Confirm-Action {
    if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) { throw 'An interactive console is required' }
    Write-Host "$Action $($manifest.commit) for $sid. The original VM must remain off."
    if ((Read-Host 'Enter the reviewed release manifest SHA-256') -cne $ManifestSha256) {
        throw 'Owner approval required'
    }
}
function Assert-OfflineBaseline {
    Assert-ProtectedItem $root -Strict
    Assert-ProtectedItem $enrollment -Strict
    Assert-Pin $enrollment $enrollmentPin
    Assert-ProtectedItem $start
    $control = Join-Path $root 'hyper-v-validation-control.ps1'
    Assert-ProtectedItem $control
    Assert-Pin $control $controlPin
    $baseline = Read-Manifest $enrollment $enrollmentPin
    if ($baseline.vmId -ne '3d2a037a-03e1-4623-b293-b0e8418ac37f' -or
        $baseline.vmName -cne 'jarvis-validation-dc0d7efaedf149cf9040415ce8f7dc31' -or
        $baseline.hostMachineGuid -ne (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Cryptography').MachineGuid -or
        $baseline.role -cne 'offline-validation' -or $baseline.executionEnabled -ne $false -or
        $baseline.additionalSpendingCents -ne 0 -or (Test-Path -LiteralPath "$root\controller-activation-v1.json")) {
        throw 'Different enrollment or active installation'
    }
    Import-Module Hyper-V -ErrorAction Stop
    $vm = Get-VM -Id ([guid]$baseline.vmId)
    $drives = @(Get-VMHardDiskDrive -VM $vm)
    $fw = Get-VMFirmware -VM $vm
    $original = Join-Path $root "$($baseline.vmName)\guest.vhdx"
    $parent = Join-Path $root 'noble.vhdx'
    if ($vm.Name -cne $baseline.vmName -or $vm.Notes -cne "jarvis-validation-v1:$($baseline.ownershipDigest)" -or
        $vm.State -ne 'Off' -or $vm.Generation -ne 2 -or $vm.DynamicMemoryEnabled -or
        $vm.ProcessorCount -ne 2 -or $vm.MemoryStartup -ne 4GB -or
        $vm.AutomaticStartAction -ne 'Nothing' -or $vm.AutomaticStopAction -ne 'TurnOff' -or
        $vm.CheckpointType -ne 'Disabled' -or $vm.AutomaticCheckpointsEnabled -or
        $fw.SecureBoot -ne 'On' -or $fw.SecureBootTemplate -ne 'MicrosoftUEFICertificateAuthority' -or
        ($Action -notin @('Check','PrepareMedia','RestoreMedia') -and
            (@($fw.BootOrder).Count -ne 1 -or $fw.BootOrder[0].Device.Path -ne $original)) -or
        $drives.Count -ne 1 -or $drives[0].Path -ne $original -or
        @(Get-VMNetworkAdapter -VM $vm).Count -or @(Get-VMSnapshot -VM $vm).Count -or
        @(Get-VMIntegrationService -VM $vm | Where-Object Enabled).Count -or
        @(Get-VMComPort -VM $vm | Where-Object Path).Count -or
        @(Get-VMDvdDrive -VM $vm).Count -gt 1 -or
        ($Action -eq 'Activate' -and @(Get-VMDvdDrive -VM $vm).Count -ne 1) -or
        @(Get-VMDvdDrive -VM $vm | Where-Object Path).Count) { throw 'Restore the enrolled offline VM before changing the installation' }
    $disk = Get-VHD -Path $original
    if ($disk.ParentPath -ne $parent -or $disk.VhdType -ne 'Differencing' -or $disk.Attached) { throw 'Unrecognized disk chain' }
    Assert-Pin $parent $baseline.parentSha256
    Assert-Pin $original $baseline.childSha256
}

function Get-MediaLayout {
    $baseline = Read-Manifest $enrollment $enrollmentPin
    $vm = Get-VM -Id ([guid]$baseline.vmId)
    $firmware = Get-VMFirmware -VM $vm
    $drives = @(Get-VMHardDiskDrive -VM $vm)
    $media = @(Get-VMDvdDrive -VM $vm)
    $original = Join-Path $root "$($baseline.vmName)\guest.vhdx"
    if ($vm.State -ne 'Off' -or $vm.Name -cne $baseline.vmName -or
        $vm.Notes -cne "jarvis-validation-v1:$($baseline.ownershipDigest)" -or
        $drives.Count -ne 1 -or $drives[0].Path -ne $original -or
        $drives[0].ControllerNumber -ne 0 -or $drives[0].ControllerLocation -ne 0 -or
        $media.Count -gt 1 -or ($media.Count -and $media[0].Path) -or
        $firmware.SecureBoot -ne 'On' -or $firmware.SecureBootTemplate -ne 'MicrosoftUEFICertificateAuthority') {
        throw 'Unexpected offline boot devices'
    }
    $order = foreach ($item in $firmware.BootOrder) {
        if ($item.Device.Path -eq $original) { 'disk' }
        elseif ($media.Count -eq 1 -and $item.Device.Id -and $item.Device.Id -eq $media[0].Id) { 'dvd' }
        else { throw 'Unknown firmware entry. Preserve it for manual reconciliation.' }
    }
    $sequence = $order -join ','
    if ($sequence -cnotin @('disk','disk,dvd','dvd,disk')) { throw 'Unexpected boot order' }
    return [pscustomobject]@{ VM=$vm; Disk=$drives[0]; Media=$media; Order=$sequence }
}
function Set-ReviewedMedia {
    $prior = Get-MediaLayout
    $file = Join-Path $root "media-before-$($manifest.commit).json"
    Assert-Pin $start $oldStart
    if ($Action -eq 'PrepareMedia' -and $prior.Media.Count -eq 1 -and $prior.Order -ceq 'disk') {
        Write-Output 'One empty DVD and disk-only boot verified. No change.'
        return
    }
    if (-not (Test-Path -LiteralPath $file)) {
        if ($Action -ne 'PrepareMedia') { throw 'No previous media layout' }
        $hadDvd = $prior.Media.Count -eq 1
        $location = if ($hadDvd) { $prior.Media[0].ControllerLocation } else { 1 }
        $number = if ($hadDvd) { $prior.Media[0].ControllerNumber } else { 0 }
        $record = [ordered]@{ manifest=$ManifestSha256; order=$prior.Order; hadDvd=$hadDvd; number=$number; location=$location }
        Write-Output ($record | ConvertTo-Json -Compress)
        Confirm-Action
        $bytes = [Text.Encoding]::ASCII.GetBytes(($record | ConvertTo-Json -Compress))
        $stream = [IO.MemoryStream]::new($bytes,$false)
        try { Save-PrivateFile $file $stream } finally { $stream.Dispose() }
    } else { Confirm-Action }
    Assert-ProtectedItem $file -Strict
    $saved = [IO.File]::ReadAllText($file) | ConvertFrom-Json
    if ($saved.manifest -cne $ManifestSha256 -or $saved.order -cnotin @('disk','disk,dvd','dvd,disk') -or
        $saved.hadDvd -isnot [bool] -or (-not $saved.hadDvd -and
        ($saved.order -cne 'disk' -or $saved.number -ne 0 -or $saved.location -ne 1))) { throw 'Invalid media backup' }
    Assert-OfflineBaseline
    $current = Get-MediaLayout
    if ($current.Media.Count -eq 1 -and ($current.Media[0].ControllerNumber -ne $saved.number -or
        $current.Media[0].ControllerLocation -ne $saved.location)) { throw 'Optical device moved' }
    if ($saved.hadDvd -and $current.Media.Count -ne 1) { throw 'Original optical device missing' }
    if ($Action -eq 'PrepareMedia') {
        if (-not $current.Media.Count) {
            $null = Add-VMDvdDrive -VM $current.VM -ControllerNumber 0 -ControllerLocation 1
            $current = Get-MediaLayout
        }
        if ($current.Media.Count -ne 1 -or $current.Media[0].ControllerNumber -ne $saved.number -or
            $current.Media[0].ControllerLocation -ne $saved.location) { throw 'Optical device mismatch' }
        Set-VMFirmware -VM $current.VM -BootOrder @($current.Disk)
        $after = Get-MediaLayout
        if ($after.Order -cne 'disk' -or $after.Media.Count -ne 1) { throw 'Failed to verify disk-only boot' }
    } else {
        if ($saved.hadDvd) {
            $order = foreach ($device in $saved.order.Split(',')) {
                if ($device -ceq 'disk') { $current.Disk } else { $current.Media[0] }
            }
            Set-VMFirmware -VM $current.VM -BootOrder @($order)
        } elseif ($current.Media.Count -eq 1) {
            Remove-VMDvdDrive -VMDvdDrive $current.Media[0] -ErrorAction Stop
        }
        $after = Get-MediaLayout
        if ($after.Order -cne $saved.order -or [bool]$after.Media.Count -ne $saved.hadDvd) { throw 'Media rollback requires inspection' }
    }
    Assert-OfflineBaseline
    Write-Output "Verified Off, boot order $($after.Order), empty DVD count $($after.Media.Count)."
}

function Assert-Runtime([string]$Path) {
    Assert-ProtectedItem $Path -Strict
    $index = Join-Path $Path 'runtime-manifest.json'
    Assert-Pin $index $manifest.runtimeManifest
    $runtime = [IO.File]::ReadAllText($index) | ConvertFrom-Json
    $items = @(Get-ChildItem -LiteralPath $Path -Force -Recurse)
    foreach ($item in $items) { Assert-ProtectedItem $item.FullName -Strict }
    $files = @($items | Where-Object { -not $_.PSIsContainer })
    if ($files.Count -ne (1 + $manifest.fileCount) -or $runtime.files.Count -ne $manifest.fileCount) {
        throw 'Unexpected runtime inventory'
    }
    $known = @{}
    foreach ($entry in $runtime.files) {
        if ($known.ContainsKey($entry.path) -or $entry.path -match '(^[/\\]|:|\\|(^|/)\.\.?(/|$))') {
            throw 'Unexpected package member'
        }
        $known[$entry.path] = $true
        $file = Join-Path $Path $entry.path
        if ((Get-Item -LiteralPath $file -Force).Length -ne $entry.size) { throw 'Runtime size changed' }
        Assert-Pin $file $entry.sha256
    }
    foreach ($file in @('python.exe','python314.dll')) {
        $sig = Get-AuthenticodeSignature -LiteralPath (Join-Path $Path $file)
        if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch '\bPython Software Foundation\b') {
            throw 'Unverified Python binary'
        }
    }
    foreach ($file in @('api/app/validation_journal/supervised.py','api/app/development_agent/owner_trial.py')) {
        if (-not $known.ContainsKey($file)) { throw 'Required module missing' }
    }
}
function Expand-Controller {
    Add-Type -AssemblyName System.IO.Compression
    $stream = [IO.File]::Open($archive,'Open','Read','Read')
    try {
        if ((Get-FileHash -InputStream $stream).Hash -ne $manifest.archive) { throw 'Unverified archive' }
        $stream.Position = 0
        $zip = [IO.Compression.ZipArchive]::new($stream,'Read',$true)
        try {
            if ($zip.Entries.Count -ne (1 + $manifest.fileCount)) { throw 'Wrong archive inventory' }
            foreach ($entry in $zip.Entries) {
                if ($entry.FullName -match '(^[/\\]|:|\\|(^|/)\.\.?(/|$))' -or
                    $entry.FullName.Length -gt 185) { throw 'Invalid archive path' }
            }
            $temp = Join-Path $root ('rt-'+[Guid]::NewGuid().ToString('N').Substring(0,12))
            New-PrivateFolder $temp
            foreach ($entry in $zip.Entries) {
                # Create each object with an administrator owner and protected
                # ACL at birth, even when the elevated token defaults to its user.
                $parts = $entry.FullName.Split('/')
                $parent = $temp
                for ($i = 0; $i -lt $parts.Count - 1; $i++) {
                    $parent = Join-Path $parent $parts[$i]
                    if (-not [IO.Directory]::Exists($parent)) { New-PrivateFolder $parent }
                }
                $content = $entry.Open()
                try { Save-PrivateFile (Join-Path $temp $entry.FullName) $content }
                finally { $content.Dispose() }
            }
        } finally { $zip.Dispose() }
    } finally { $stream.Dispose() }
    Assert-Runtime $temp
    [IO.Directory]::Move($temp,$controller)
}
function New-ChannelMaterial([string]$Folder) {
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $bytes = [byte[]]::new(32)
    $seen = @{}
    try {
        foreach ($name in @('boot.key','command.key','observation.key','collector.key')) {
            $rng.GetBytes($bytes)
            $data = [IO.MemoryStream]::new($bytes,$false)
            $file = Join-Path $Folder $name
            try { Save-PrivateFile $file $data } finally { $data.Dispose() }
            $hash = (Get-FileHash -LiteralPath $file).Hash
            if ($seen.ContainsKey($hash) -or $hash -eq '66687AADF862BD776C8FC18B8E9F8E20089714856EE233B3902A591D0D5F2925') {
                throw 'Channel material rejected'
            }
            $seen[$hash] = $true
        }
    } finally {
        [Array]::Clear($bytes,0,$bytes.Length)
        $rng.Dispose()
    }
}
function Get-PublicRelease([string]$Folder) {
    [ordered]@{
        operator_sid = $sid
        release = $releaseName
        git_sha256 = $manifest.git
        guest_profile_sha256 = $manifest.profile
        template_sha256 = $manifest.template
        template_layout_sha256 = $manifest.layout
        collector_key_sha256 = (Get-FileHash -LiteralPath (Join-Path $Folder 'collector.key')).Hash.ToLowerInvariant()
        enrollment_sha256 = $enrollmentPin
        start_script_sha256 = $manifest.start
    } | ConvertTo-Json -Compress
}
function Assert-Release([string]$Folder) {
    Assert-ProtectedItem $Folder -Strict
    foreach ($name in $members.Keys) {
        $file = Join-Path $Folder $name
        Assert-ProtectedItem $file -Strict
        Assert-Pin $file $members[$name]
    }
    $seen = @{}
    foreach ($name in @('boot.key','command.key','observation.key','collector.key')) {
        $file = Join-Path $Folder $name
        Assert-ProtectedItem $file -Strict
        $hash = (Get-FileHash -LiteralPath $file).Hash
        if ((Get-Item -LiteralPath $file).Length -ne 32 -or $seen.ContainsKey($hash)) {
            throw 'Channel material changed'
        }
        $seen[$hash] = $true
    }
    $file = Join-Path $Folder 'release.json'
    Assert-ProtectedItem $file -Strict
    if ([IO.File]::ReadAllText($file) -cne (Get-PublicRelease $Folder)) { throw 'Release pin mismatch' }
    Assert-ProtectedItem $guestProfile -Strict
    Assert-Pin $guestProfile $manifest.profile
    Assert-ProtectedItem $storage -Strict
}
function New-Release {
    if (-not (Test-Path -LiteralPath $storage)) { New-PrivateFolder $storage }
    Assert-ProtectedItem $storage -Strict
    if (-not (Test-Path -LiteralPath $guestProfile)) {
        Copy-Verified (Join-Path $PSScriptRoot 'guest-profile.json') $guestProfile $manifest.profile
    }
    $temp = Join-Path $root ('pkg-'+[Guid]::NewGuid().ToString('N'))
    New-PrivateFolder $temp
    foreach ($name in $members.Keys) {
        Copy-Verified (Join-Path $PSScriptRoot $name) (Join-Path $temp $name) $members[$name]
    }
    New-ChannelMaterial $temp
    $stream = [IO.MemoryStream]::new([Text.Encoding]::ASCII.GetBytes((Get-PublicRelease $temp)),$false)
    try { Save-PrivateFile (Join-Path $temp 'release.json') $stream } finally { $stream.Dispose() }
    Assert-Release $temp
    [IO.Directory]::Move($temp,$release)
}

$manifest = Read-Manifest (Join-Path $PSScriptRoot 'release-manifest.json') $ManifestSha256
if ($manifest.schema -cne 'jarvis-supervised-release-v1' -or $manifest.commit -cnotmatch '^[a-f0-9]{40}$' -or
    $manifest.tree -cnotmatch '^[a-f0-9]{40}$' -or $manifest.operatorSid -cne $sid -or
    $manifest.fileCount -lt 1000 -or $manifest.fileCount -gt 20000) { throw 'Release identity mismatch' }
foreach ($pin in @($manifest.archive,$manifest.runtimeManifest,$manifest.template,$manifest.layout,
                   $manifest.start,$manifest.gate,$manifest.profile,$manifest.git,$manifest.installer,$manifest.powershell)) {
    if ($pin -cnotmatch '^[a-f0-9]{64}$') { throw 'Invalid pin in release' }
}
Assert-Pin $PSCommandPath $manifest.installer
Assert-Pin "$PSHOME\powershell.exe" $manifest.powershell
$releaseName = "release-$($manifest.commit)"
$release = Join-Path $root $releaseName
$controller = Join-Path $root "controller-runtime-$($manifest.archive.Substring(0,12))"
$archive = Join-Path $PSScriptRoot "controller-$($manifest.commit).zip"
$guestProfile = Join-Path $root "guest-profile-$($manifest.profile).json"
$storage = Join-Path $root 'source-storage'
$backup = Join-Path $root "launcher-backup-$oldStart.ps1"
$members = @{
    'template.ext4' = $manifest.template
    'template-layout.json' = $manifest.layout
    'start-enrolled-guest.ps1' = $manifest.start
    'install-supervised-gate.ps1' = $manifest.gate
}
Assert-OfflineBaseline
if ($Action -in @('PrepareMedia','RestoreMedia')) {
    Set-ReviewedMedia
    return
}
if ($Action -eq 'Restore') {
    # A missing download, controller, or key must never prevent rollback.
    Assert-Pin $start $manifest.start
    Assert-ProtectedItem $backup -Strict
    Assert-Pin $backup $oldStart
    Confirm-Action
    $temp = Join-Path $root ('restore-'+[Guid]::NewGuid().ToString('N')+'.ps1')
    Copy-Verified $backup $temp $oldStart
    [IO.File]::Replace($temp,$start,(Join-Path $root ('retained-'+[Guid]::NewGuid().ToString('N')+'.ps1')))
    Assert-ProtectedItem $start
    Assert-Pin $start $oldStart
    Write-Output 'Original launcher restored. VM remains off. All evidence retained.'
    return
}
Assert-Pin $git $manifest.git
if ($Action -in @('Check','Stage')) {
    Assert-Pin $start $oldStart
    Assert-Pin $archive $manifest.archive
    Assert-Pin (Join-Path $PSScriptRoot 'guest-profile.json') $manifest.profile
    foreach ($name in $members.Keys) { Assert-Pin (Join-Path $PSScriptRoot $name) $members[$name] }
    if ($Action -eq 'Check') {
        $layout = Get-MediaLayout
        Write-Output "Verified offline enrollment, baseline and candidate inputs. Empty DVD count $($layout.Media.Count), boot order $($layout.Order). No changes."
        if ($layout.Media.Count -ne 1 -or $layout.Order -cne 'disk') { Write-Output 'PrepareMedia required before staging.' }
        return
    }
    Confirm-Action
    if (-not (Test-Path -LiteralPath $controller)) { Expand-Controller }
    if (-not (Test-Path -LiteralPath $release)) { New-Release }
}
Assert-Runtime $controller
Assert-Release $release
if ($Action -eq 'Activate') {
    Assert-Pin $start $oldStart
    Confirm-Action
    if (-not (Test-Path -LiteralPath $backup)) { Copy-Verified $start $backup $oldStart }
    Assert-ProtectedItem $backup -Strict
    Assert-Pin $backup $oldStart
    $temp = Join-Path $root ('launcher-'+[Guid]::NewGuid().ToString('N')+'.ps1')
    Copy-Verified (Join-Path $release 'start-enrolled-guest.ps1') $temp $manifest.start
    [IO.File]::Replace($temp,$start,(Join-Path $root ('retained-'+[Guid]::NewGuid().ToString('N')+'.ps1')))
    Assert-ProtectedItem $start
    Assert-Pin $start $manifest.start
}
$current = (Get-FileHash -LiteralPath $start).Hash.ToLowerInvariant()
if ($current -notin @($oldStart,$manifest.start)) { throw 'Launcher changed' }
$public = Join-Path $release 'release.json'
Write-Output "Controller $controller\python.exe"
Write-Output "Launcher $current"
Write-Output "Public release SHA-256 $((Get-FileHash -LiteralPath $public).Hash.ToLowerInvariant())"
Write-Output (Get-PublicRelease $release)
