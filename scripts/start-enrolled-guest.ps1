#Requires -Version 5.1
#Requires -RunAsAdministrator
# Private, one-effect entry point. Run only through the protected boot controller.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{64}$')][string]$ActivationDigest,
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{64}$')][string]$EnrollmentDigest,
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{64}$')][string]$ClaimDigest,
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{64}$')][string]$SourceDigest,
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{64}$')][string]$OwnerDigest,
    [Parameter(Mandatory)][string]$SourcePath,
    [Parameter(Mandatory)][Guid]$VmId,
    [Parameter(Mandatory)][Guid]$HostGuid,
    [Parameter(Mandatory)][long]$DeadlineMs
)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$env:PSModulePath="$env:SystemRoot\System32\WindowsPowerShell\v1.0\Modules"
Import-Module Hyper-V -ErrorAction Stop
function Assert-PrivateObject([string]$Path) {
    if ((Get-Item -Force -LiteralPath $Path).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Unexpected link' }
    $trusted=@('S-1-5-18','S-1-5-32-544')
    $acl=Get-Acl -LiteralPath $Path
    if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $trusted) { throw 'Owner mismatch' }
    foreach ($ace in $acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {
        if ($ace.AccessControlType -eq 'Allow' -and $ace.IdentityReference.Value -notin $trusted) { throw 'Unexpected access' }
    }
}
function Assert-AssignedDisk([string]$Path, [Security.Principal.SecurityIdentifier]$Principal, [switch]$ReadOnly) {
    $item = Get-Item -LiteralPath $Path -Force
    $acl = Get-Acl -LiteralPath $Path
    $allowed = [Security.AccessControl.FileSystemRights]'Read, Write, Synchronize'
    if ($ReadOnly) { $allowed = [Security.AccessControl.FileSystemRights]'Read, Synchronize' }
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or -not $acl.AreAccessRulesProtected -or
        $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -cne 'S-1-5-32-544') { throw 'Unprotected assigned disk' }
    $access = $false
    foreach ($ace in $acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {
        if ($ace.AccessControlType -ne 'Allow' -or $ace.IdentityReference.Value -in @('S-1-5-18','S-1-5-32-544')) { continue }
        if ($ace.IdentityReference.Value -cne $Principal.Value -or $ace.IsInherited -or
            [int]$ace.FileSystemRights -ne [int]$allowed) { throw 'Foreign disk access' }
        $access = $true
    }
    if (-not $access) { throw 'Enrolled VM disk access missing' }
}
function Assert-ServiceDiskAccess {
    Assert-AssignedDisk $osDisk $diskPrincipal
    if ($isolatedDisk) {
        Assert-PrivateObject $diskDirectory
        if (-not (Get-Acl -LiteralPath $diskDirectory).AreAccessRulesProtected) {
            throw 'Unprotected service directory.'
        }
        Assert-AssignedDisk $base $diskPrincipal -ReadOnly
    }
}
function Read-PinnedRecord([string]$Name,[string]$Expected) {
    $path=Join-Path $PSScriptRoot $Name
    Assert-PrivateObject $path
    if ((Get-Item -LiteralPath $path).Length -gt 65536) { throw 'Oversized record' }
    $bytes=[IO.File]::ReadAllBytes($path)
    $sha=[Security.Cryptography.SHA256]::Create()
    try { $actual=[BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-','') } finally { $sha.Dispose() }
    if ($actual -ne $Expected) { throw 'Record mismatch' }
    [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
}
function New-LaunchMarker([string]$Path) {
    $acl = [Security.AccessControl.FileSecurity]::new()
    $acl.SetSecurityDescriptorSddlForm('O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)')
    return [IO.FileStream]::new($Path,[IO.FileMode]::CreateNew,
        [Security.AccessControl.FileSystemRights]::FullControl,
        [IO.FileShare]::None,4096,[IO.FileOptions]::WriteThrough,$acl)
}
function Assert-Current {
    $remaining=$DeadlineMs-[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    if ($remaining -le 0 -or $remaining -gt 3600000) { throw 'Expired or invalid boot window' }
    $vm=Get-VM -Id $VmId -ErrorAction Stop
    if ($vm.Name -cne $enrolled.vmName -or $vm.Notes -cne "jarvis-validation-v1:$OwnerDigest" -or
        $vm.Generation -ne 2 -or $vm.State -ne 'Off' -or $vm.AutomaticStartAction -ne 'Nothing' -or
        $vm.AutomaticStopAction -ne 'TurnOff' -or $vm.CheckpointType -ne 'Disabled' -or $vm.AutomaticCheckpointsEnabled -or
        $vm.DynamicMemoryEnabled -or $vm.MemoryStartup -ne $enrolled.memoryBytes -or $vm.ProcessorCount -ne $enrolled.cpuCount) { throw 'Unexpected guest' }
    if (@(Get-VMNetworkAdapter -VM $vm).Count -or @(Get-VMSnapshot -VM $vm).Count -or
        @(Get-VMComPort -VM $vm | Where-Object Path).Count -or @(Get-VMIntegrationService -VM $vm | Where-Object Enabled).Count) { throw 'Sharing unavailable' }
    $fw=Get-VMFirmware -VM $vm
    if ($fw.SecureBoot -ne 'On' -or $fw.SecureBootTemplate -ne 'MicrosoftUEFICertificateAuthority' -or
        @($fw.BootOrder).Count -ne 1 -or $fw.BootOrder[0].Device.Path -ne $osDisk) { throw 'Firmware mismatch' }
    $drives=@(Get-VMHardDiskDrive -VM $vm)
    $media=@(Get-VMDvdDrive -VM $vm)
    if ($drives.Count -ne 1 -or $drives[0].Path -ne $osDisk -or $media.Count -ne 1 -or
        $media[0].Path -ne $source -or $media[0].Path -notmatch '^[a-zA-Z]:\\.+\\source\.iso$') { throw 'Unexpected device' }
    $disk=Get-VHD -Path $osDisk
    if ($disk.VhdType -ne 'Differencing' -or $disk.ParentPath -ne $base -or $disk.Attached -or $disk.Size -gt $enrolled.diskBytes) { throw 'Wrong disk chain' }
    return $vm
}
try {
    Assert-PrivateObject $PSScriptRoot
    Assert-PrivateObject $PSCommandPath
    $enrolled=Read-PinnedRecord 'controller-enrollment-v1.json' $EnrollmentDigest
    $activationName="controller-activation-$ActivationDigest.json"
    $versioned=Test-Path -LiteralPath (Join-Path $PSScriptRoot $activationName)
    if (!$versioned) { $activationName='controller-activation-v1.json' }
    $active=Read-PinnedRecord $activationName $ActivationDigest
    if ($enrolled.vmId -ne "$VmId" -or $enrolled.hostMachineGuid -ne "$HostGuid" -or
        $enrolled.ownershipDigest -cne $OwnerDigest -or $enrolled.vmName -cnotmatch '^jarvis-validation-[a-f0-9]{32}$' -or
        $HostGuid -ne [guid](Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Cryptography').MachineGuid -or
        $active.enrollmentSha256 -cne $EnrollmentDigest -or $active.enrollmentId -cne $enrolled.enrollmentId -or
        $active.role -cne 'protected-validation' -or $active.executionEnabled -isnot [bool] -or !$active.executionEnabled -or
        $active.serviceDiskSha256 -cnotmatch '^[a-f0-9]{64}$' -or $active.serviceDiskSha256 -eq $enrolled.childSha256 -or
        $active.additionalSpendingCents -isnot [int] -or $active.additionalSpendingCents -ne 0) { throw 'Protected activation required' }
    $base=Join-Path $PSScriptRoot 'noble.vhdx'
    $serviceDiskName='service.vhdx'
    if ($versioned) {
        if ($active.storageSha256 -isnot [string] -or $active.storageSha256 -cnotmatch '^[a-f0-9]{64}$' -or
            $active.serviceDiskName -cne "service-$($active.storageSha256).vhdx") { throw 'Protected service disk required' }
        $serviceDiskName=$active.serviceDiskName
    }
    $isolatedDisk = $false
    if ($active.PSObject.Properties['serviceDiskLocation']) {
        if (!$versioned -or $active.serviceDiskLocation -cnotin @('protected-root-v1','isolated-disk-v1')) {
            throw 'Unknown service disk location'
        }
        $isolatedDisk = $active.serviceDiskLocation -ceq 'isolated-disk-v1'
        $diskDirectory = $PSScriptRoot
        if ($isolatedDisk) {
            $diskDirectory = Join-Path (Split-Path -Parent $PSScriptRoot) "JarvisValidationDisk-$($active.storageSha256)"
            $base = Join-Path $diskDirectory 'parent.vhdx'
        }
        $osDisk=Join-Path $diskDirectory $serviceDiskName
        $diskPrincipal=[Security.Principal.NTAccount]::new("NT VIRTUAL MACHINE\$VmId").Translate([Security.Principal.SecurityIdentifier])
        Assert-ServiceDiskAccess
    } else {
        $osDisk=Join-Path (Join-Path $PSScriptRoot $enrolled.vmName) $serviceDiskName
    }
    $source=(Get-VMDvdDrive -VM (Get-VM -Id $VmId)).Path
    if (!$source -or $source -ne $SourcePath -or $source -isnot [string] -or $source -notmatch '^[a-zA-Z]:\\.+\\source\.iso$') { throw 'Missing optical source' }
    foreach ($path in @($base,(Split-Path $osDisk -Parent),$osDisk,$source)) {
        if ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Link refused' }
    }
    $vm=Assert-Current
    if ((Get-Item -LiteralPath $source).Length -gt 140000000 -or (Get-FileHash -LiteralPath $source).Hash -ne $SourceDigest -or
        (Get-FileHash -LiteralPath $base).Hash -ne $enrolled.parentSha256 -or (Get-FileHash -LiteralPath $osDisk).Hash -ne $active.serviceDiskSha256) { throw 'Image mismatch' }
    $vm=Assert-Current
    if ($active.PSObject.Properties['serviceDiskLocation']) { Assert-ServiceDiskAccess }
    # One irreversible per-disk interlock in addition to the native per-run
    # interlock. Offline abort competes for this exact file even if the boot
    # process has not created its journal-specific start marker yet.
    $gate=$null
    try {
        if ($active.PSObject.Properties['serviceDiskLocation']) {
            $lock=Join-Path $PSScriptRoot ("gate-"+$active.storageSha256+".claim")
            $gate=New-LaunchMarker $lock
            $attempt=[Text.Encoding]::ASCII.GetBytes("boot:$ClaimDigest")
            $gate.Write($attempt,0,$attempt.Length)
            $gate.Flush($true)
            $vm=Assert-Current
            Assert-ServiceDiskAccess
        }
        $claim=Join-Path $PSScriptRoot ("start-"+$ClaimDigest+".claim")
        $file=New-LaunchMarker $claim
        try {
            # Stop and start compete for the same exclusive, never-reused claim.
            # A crash before Running leaves an ambiguous marker, never proof of Off.
            $file.WriteByte(0)
            $file.Flush($true)
            if ($DeadlineMs -le [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()) { throw 'Expired' }
            Start-VM -VM $vm -ErrorAction Stop | Out-Null
            $vm=Get-VM -Id $VmId -ErrorAction Stop
            if ($vm.State -ne 'Running' -or $vm.Notes -cne "jarvis-validation-v1:$OwnerDigest") { throw 'Start uncertain' }
            $bytes=[Text.Encoding]::ASCII.GetBytes('running:' + $ClaimDigest)
            $file.Position=0
            $file.Write($bytes,0,$bytes.Length)
            $file.Flush($true)
        } finally { $file.Dispose() }
    } finally { if ($gate) { $gate.Dispose() } }
    @{vmId="$VmId";claimDigest=$ClaimDigest;state='running';commandOutcome='unmeasured'} | ConvertTo-Json -Compress
} catch {
    [Console]::Error.WriteLine('HYPERV_START_RECONCILIATION_REQUIRED')
    exit 1
}
