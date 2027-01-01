#Requires -Version 5.1
#Requires -RunAsAdministrator
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{64}$')][string]$SealSha256,
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{64}$')][string]$InstallationSha256,
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{64}$')][string]$PowerShellSha256,
    [ValidatePattern('^[a-f0-9]{64}$')][string]$SettlementSha256,
    [switch]$Abort
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($PSVersionTable.PSEdition -ne 'Desktop' -or -not [Environment]::Is64BitProcess) {
    throw 'Use native 64-bit Windows PowerShell.'
}
$env:PSModulePath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\Modules"
$env:Path = "$env:SystemRoot\System32;$env:SystemRoot"
if ($Abort -and $SettlementSha256) { throw 'Select one recovery mode.' }
Import-Module Hyper-V
$root = 'C:\Program Files\JarvisValidation-20261212'
$trusted = @('S-1-5-18', 'S-1-5-32-544')

function Assert-PrivateItem([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Protected installation path contains a link.'
    }
    $acl = Get-Acl -LiteralPath $Path
    if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $trusted) {
        throw 'Unexpected protected owner.'
    }
    foreach ($rule in $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -eq 'Allow' -and $rule.IdentityReference.Value -notin $trusted) {
            throw 'Unexpected protected access.'
        }
    }
}

function Read-PinnedJson([string]$Path, [string]$Digest) {
    Assert-PrivateItem $Path
    $stream = [IO.File]::Open($Path, 'Open', 'Read', 'Read')
    try {
        if ($stream.Length -gt 65536 -or (Get-FileHash -InputStream $stream).Hash -ne $Digest) {
            throw 'Protected record digest mismatch.'
        }
        $stream.Position = 0
        $reader = [IO.StreamReader]::new($stream, [Text.UTF8Encoding]::new($false, $true))
        try { $reader.ReadToEnd() | ConvertFrom-Json }
        finally { $reader.Dispose() }
    } finally { $stream.Dispose() }
}


# Only the owner executes this helper, against a new native seal under protected custody.
function Write-NewRecord([string]$Kind, $Record) {
    $bytes = [Text.Encoding]::UTF8.GetBytes(($Record | ConvertTo-Json -Compress -Depth 32))
    if ($bytes.Length -gt 65536) { throw 'Oversized protected record' }
    $hash = [Security.Cryptography.SHA256]::Create()
    try { $pin = [BitConverter]::ToString($hash.ComputeHash($bytes)).Replace('-','').ToLowerInvariant() }
    finally { $hash.Dispose() }
    $path = Join-Path $root "controller-$Kind-$pin.json"
    $acl = [Security.AccessControl.FileSecurity]::new()
    $acl.SetSecurityDescriptorSddlForm('O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)')
    $handle = [IO.FileStream]::new($path, [IO.FileMode]::CreateNew,
        [Security.AccessControl.FileSystemRights]::FullControl,
        [IO.FileShare]::None, 4096, [IO.FileOptions]::WriteThrough, $acl)
    try { $handle.Write($bytes, 0, $bytes.Length); $handle.Flush($true) }
    finally { $handle.Dispose() }
    $created = Get-Acl -LiteralPath $path
    if (-not $created.AreAccessRulesProtected -or
        $created.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne 'S-1-5-32-544') {
        throw 'New protected record failed ACL readback.'
    }
    $null = Read-PinnedJson $path $pin
    return $pin
}
Assert-PrivateItem $root
$profile = Read-PinnedJson (Join-Path $root "controller-installation-$InstallationSha256.json") $InstallationSha256
$seal = Read-PinnedJson (Join-Path $root "controller-seal-$SealSha256.json") $SealSha256
$scope = $profile.supervised
if ($seal.installation -cne $InstallationSha256 -or $scope.release -cne $seal.release -or
    $seal.templateLayout -cne $scope.template_layout_sha256 -or
    $scope.operator_sid -cne [Security.Principal.WindowsIdentity]::GetCurrent().User.Value -or
    $scope.release -cnotmatch '^release-[a-f0-9]{40}$' -or $seal.partitionBytes -ne 2683289088L -or
    $seal.state -cne 'active' -or @($seal.steps)[-1].state -cne 'started') { throw 'Manual scope mismatch' }
$LayoutSha256 = $seal.layout
$StorageSha256 = $seal.storage
$enrollmentPin = $scope.enrollment_sha256
$startPin = $scope.start_script_sha256
foreach ($pin in @($LayoutSha256,$StorageSha256,$enrollmentPin,$startPin,$seal.partition)) {
    if ($pin -cnotmatch '^[a-f0-9]{64}$') { throw 'Invalid protected digest' }
}
if ((Get-FileHash -LiteralPath "$PSHOME\powershell.exe").Hash -ne $PowerShellSha256) { throw 'Unexpected PowerShell' }
$enrolled = Read-PinnedJson (Join-Path $root 'controller-enrollment-v1.json') $enrollmentPin
$registered = Read-PinnedJson (Join-Path $root "controller-storage-$StorageSha256.json") $StorageSha256
$binding = $registered.registration.binding
if ($enrolled.vmName -cnotmatch '^jarvis-validation-[a-f0-9]{32}$' -or
    $enrolled.enrollmentId -cnotmatch '^guest-[a-f0-9]{32}$' -or
    $enrolled.role -cne 'offline-validation' -or $enrolled.executionEnabled -ne $false -or
    $enrolled.additionalSpendingCents -ne 0 -or
    [guid]$enrolled.hostMachineGuid -ne [guid](Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Cryptography').MachineGuid -or
    [guid]$binding.vm_id -ne [guid]$enrolled.vmId -or
    [guid]$binding.host_machine_guid -ne [guid]$enrolled.hostMachineGuid -or
    $binding.ownership_digest -cne $enrolled.ownershipDigest -or
    $registered.registration.execution_authorized -ne $false -or
    [string]::IsNullOrWhiteSpace($registered.journal_id)) {
    throw 'Original enrollment or source registration changed.'
}
$start = Join-Path $root 'start-enrolled-guest.ps1'
Assert-PrivateItem $start
if ((Get-FileHash -LiteralPath $start).Hash -ne $startPin) { throw 'Controller startup pin changed.' }
$guestDir = Join-Path $root $enrolled.vmName

$release = Join-Path $root $scope.release
$original = Join-Path $guestDir 'guest.vhdx'
# Hyper-V changes the destination disk's ACL, its directory ACL and the
# parent image ACL during assignment. Only inert copies enter that boundary.
$diskDirectory = Join-Path (Split-Path -Parent $root) "JarvisValidationDisk-$StorageSha256"
$service = Join-Path $diskDirectory "service-$StorageSha256.vhdx"
$serviceBase = Join-Path $diskDirectory 'parent.vhdx'
$prepared = Join-Path $diskDirectory 'prepared.vhdx'
$blankBackup = Join-Path $diskDirectory 'inert-backup.vhdx'
$vmPrincipal = [Security.Principal.NTAccount]::new("NT VIRTUAL MACHINE\$($enrolled.vmId)").Translate([Security.Principal.SecurityIdentifier])
if ($vmPrincipal.Value -cnotmatch '^S-1-5-83-1-[0-9]+-[0-9]+-[0-9]+-[0-9]+$') { throw 'Unexpected VM principal' }
$base = Join-Path $root 'noble.vhdx'
$template = Join-Path $release "assigned-root-$LayoutSha256.ext4"
$owner = $registered.registration.owner
if ($registered.journal_id -cne $seal.journal -or $seal.enrollment -cne $enrolled.enrollmentId -or
    $owner.approval_id -cne $scope.validation_approval_id -or $owner.task_id -cne $scope.task_id -or
    $owner.workspace_id -cne $scope.workspace_id -or
    (-not $SettlementSha256 -and -not $Abort -and (Test-Path -LiteralPath $diskDirectory)) -or
    (Test-Path -LiteralPath "$root\controller-activation-v1.json")) {
    throw 'Existing effect or foreign task. Preserve evidence for reconciliation.'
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
function Set-AssignedDiskAccess([string]$Path, [Security.AccessControl.FileSystemRights]$Rights) {
    $current = Get-Acl -LiteralPath $Path
    if (((Get-Item -LiteralPath $Path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $current.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $trusted) {
        throw 'Unexpected service disk owner or link.'
    }
    $acl = [Security.AccessControl.FileSecurity]::new()
    $acl.SetSecurityDescriptorSddlForm('O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)')
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($vmPrincipal, $Rights, 'Allow'))
    [IO.File]::SetAccessControl($Path, $acl)
}
function Assert-ServiceDirectory {
    Assert-PrivateItem $diskDirectory
    if (-not (Get-Acl -LiteralPath $diskDirectory).AreAccessRulesProtected) {
        throw 'Unprotected service directory.'
    }
}
if (-not $Abort -and -not $SettlementSha256) {
    foreach ($path in @($release, $template)) { Assert-PrivateItem $path }
}
# The original offline child is never written or booted. Keep its existing ACL
# and verify its enrolled bytes before and after returning the off VM to it.
foreach ($path in @($guestDir, $original, $base)) {
    if ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'Unexpected link in original VM chain.'
    }
}
foreach ($path in @($original, $base)) {
    $acl = Get-Acl -LiteralPath $path
    if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -notin $trusted) {
        throw 'Original disk owner changed.'
    }
}
$acl = Get-Acl -LiteralPath $base
$parentRead = [Security.AccessControl.FileSystemRights]'Read, Synchronize'
foreach ($ace in $acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])) {
    if ($ace.AccessControlType -eq 'Allow' -and $ace.IdentityReference.Value -notin $trusted -and
        ([int]$ace.FileSystemRights -band (-bnot [int]$parentRead))) { throw 'Unexpected parent disk write permission' }
}
function Get-SafeDisk([string]$ExpectedDisk, [switch]$AllowAssignedMedia) {
    $vm = Get-VM -Id ([guid]$enrolled.vmId) -ErrorAction Stop
    if ($vm.Name -cne $enrolled.vmName -or $vm.Notes -cne "jarvis-validation-v1:$($enrolled.ownershipDigest)" -or
        $vm.Generation -ne 2 -or $vm.State -ne 'Off' -or $vm.AutomaticStartAction -ne 'Nothing' -or
        $vm.AutomaticStopAction -ne 'TurnOff' -or $vm.CheckpointType -ne 'Disabled' -or
        $vm.AutomaticCheckpointsEnabled -or $vm.DynamicMemoryEnabled -or
        $vm.MemoryStartup -ne $enrolled.memoryBytes -or $vm.ProcessorCount -ne $enrolled.cpuCount) {
        throw 'VM identity, power state or resource limits changed.'
    }
    if (@(Get-VMNetworkAdapter -VM $vm).Count -or @(Get-VMSnapshot -VM $vm).Count -or
        @(Get-VMIntegrationService -VM $vm | Where-Object Enabled).Count -or
        @(Get-VMComPort -VM $vm | Where-Object Path).Count -or
        (@(Get-VMDvdDrive -VM $vm).Count -ne 1) -or
        (-not $AllowAssignedMedia -and @(Get-VMDvdDrive -VM $vm | Where-Object Path).Count)) {
        throw 'Unexpected VM device or integration service.'
    }
    $disks = @(Get-VMHardDiskDrive -VM $vm)
    $firmware = Get-VMFirmware -VM $vm
    if ($disks.Count -ne 1 -or $disks[0].Path -ne $ExpectedDisk -or
        $firmware.SecureBoot -ne 'On' -or $firmware.SecureBootTemplate -ne 'MicrosoftUEFICertificateAuthority' -or
        @($firmware.BootOrder).Count -ne 1 -or $firmware.BootOrder[0].Device.Path -ne $ExpectedDisk) {
        throw 'Unexpected boot disk or UEFI settings.'
    }
    return $disks[0]
}

function Read-LaunchMarker([string]$Path) {
    Assert-PrivateItem $Path
    $handle = [IO.File]::Open($Path,'Open','Read','None')
    try {
        if ($handle.Length -gt 80) { throw 'Unexpected launch record' }
        $raw = [byte[]]::new($handle.Length)
        if ($handle.Read($raw,0,$raw.Length) -ne $raw.Length) { throw 'Short launch record' }
        return [Text.Encoding]::ASCII.GetString($raw)
    } finally { $handle.Dispose() }
}
function Close-AssignedStart {
    $marker = Join-Path $root "gate-$StorageSha256.claim"
    if (-not (Test-Path -LiteralPath $marker)) {
        # CreateNew excludes every current or future start for this disk.
        $acl = [Security.AccessControl.FileSecurity]::new()
        $acl.SetSecurityDescriptorSddlForm('O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)')
        $stream = [IO.FileStream]::new($marker,[IO.FileMode]::CreateNew,
            [Security.AccessControl.FileSystemRights]::FullControl,
            [IO.FileShare]::None,4096,[IO.FileOptions]::WriteThrough,$acl)
        try {
            $raw = [Text.Encoding]::ASCII.GetBytes("aborted:$SealSha256")
            $stream.Write($raw,0,$raw.Length)
            $stream.Flush($true)
        } finally { $stream.Dispose() }
    }
    # A live launcher holds the marker exclusively until Start-VM returns.
    # Never overwrite a prior start, stop or indeterminate record.
    $status = Read-LaunchMarker $marker
    if ($status -ceq "aborted:$SealSha256") { return 'blocked-before-start' }
    if ($status -cnotmatch '^boot:([0-9a-f]{64})$') { throw 'Ambiguous launch interlock' }
    $claim = $Matches[1]
    $path = Join-Path $root "start-$claim.claim"
    if (-not (Test-Path -LiteralPath $path)) { return 'blocked-before-native-claim' }
    $state = Read-LaunchMarker $path
    if ($state -ceq "running:$claim" -or $state -ceq "closed:$claim") { return $state }
    # An interrupted native Start-VM can complete later. Only an independently
    # verified intervening Windows boot can exclude this pending operation.
    $lastWrite = (Get-Item -LiteralPath $path -Force).LastWriteTimeUtc
    $boot = (Get-CimInstance -ClassName Win32_OperatingSystem).LastBootUpTime.ToUniversalTime()
    if ($state -cne ([string][char]0) -or $boot -le $lastWrite -or $boot -gt [DateTime]::UtcNow) {
        throw 'Unresolved native start. Keep evidence and reconcile offline after a full Windows restart.'
    }
    return "interrupted-before-host-restart:$claim"
}

function Restore-AbortedDisk {
    if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) { throw 'Owner console required' }
    # Abort only returns an off VM to its enrolled disk. It must also work
    # after assignment stopped before establishing the service disk ACL.
    $null = Get-SafeDisk $service -AllowAssignedMedia
    if ((Read-Host "Type abort $SealSha256 to permanently retire this gate and restore the offline disk") -cne "abort $SealSha256") {
        throw 'Explicit owner confirmation required'
    }
    $state = Close-AssignedStart
    $null = Get-SafeDisk $service -AllowAssignedMedia
    $vm = Get-VM -Id ([guid]$enrolled.vmId)
    $media = @(Get-VMDvdDrive -VM $vm)
    if ($media.Count -gt 1) { throw 'Unexpected optical drives' }
    $attached = $media.Count -eq 1 -and [bool]$media[0].Path
    if ($attached) {
        $allocation = $registered.registration.allocation_name
        if ($allocation -cnotmatch '^jarvis-validation-[a-f0-9]{32}$' -or
            $seal.source -cnotmatch '^[a-f0-9]{64}$') { throw 'Unknown source' }
        $expected = Join-Path $root "source-storage\$allocation\source.iso"
        foreach ($item in @("$root\source-storage", "$root\source-storage\$allocation", $expected)) {
            if ((Get-Item -LiteralPath $item -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw 'Unexpected source path'
            }
        }
        if ($media[0].Path -ne $expected -or
            (Get-Item -LiteralPath $expected -Force).Length -ne $seal.bytes -or
            (Get-FileHash -LiteralPath $expected).Hash -ne $seal.source) { throw 'Unrelated source' }
        $null = Get-SafeDisk $service -AllowAssignedMedia
        Set-VMDvdDrive -VMDvdDrive $media[0] -Path $null -ErrorAction Stop
    }
    $drive = Get-SafeDisk $service
    $record = [ordered]@{
        outcome = 'aborted-without-settlement'
        seal = $SealSha256
        storage = $StorageSha256
        installation = $InstallationSha256
        vm = $enrolled.vmId
        attachment = $seal.attachment
        launch = $state
        detachedByOwner = [bool]$attached
        at = [DateTimeOffset]::UtcNow.ToString('o')
    }
    $abortPin = Write-NewRecord 'abort' $record
    $drive = Get-SafeDisk $service
    Set-VMHardDiskDrive -VMHardDiskDrive $drive -Path $original -ErrorAction Stop
    $null = Get-SafeDisk $original
    if ((Get-FileHash -LiteralPath $original).Hash -ne $enrolled.childSha256) {
        throw 'Original disk failed readback.'
    }
    [pscustomobject]@{ Aborted = $abortPin; OriginalDiskRestored = $true; VmState = 'Off'; Settled = $false }
}

if ((Get-FileHash -LiteralPath $original).Hash -ne $enrolled.childSha256 -or
    (Get-FileHash -LiteralPath $base).Hash -ne $enrolled.parentSha256) {
    throw 'Original disk chain digest mismatch.'
}
if ($Abort) {
    Restore-AbortedDisk
    return
}
if ($SettlementSha256) {
    $settled = Read-PinnedJson (Join-Path $root "controller-settled-$SettlementSha256.json") $SettlementSha256
    if ($settled.maintenance -cnotmatch '^[a-f0-9]{64}$' -or
        $settled.activation -cnotmatch '^[a-f0-9]{64}$' -or
        $settled.snapshot -cnotmatch '^[a-f0-9]{64}$' -or
        $settled.attachment -cne $seal.attachment -or $settled.storage -cne $StorageSha256 -or
        $settled.journal -cne $seal.journal) { throw 'Settlement is for a different gate.' }
    $maintenance = Read-PinnedJson (Join-Path $root "controller-maintenance-$($settled.maintenance).json") $settled.maintenance
    $activation = Read-PinnedJson (Join-Path $root "controller-activation-$($settled.activation).json") $settled.activation
    if ($maintenance.activation_digest -cne $settled.activation -or
        $maintenance.storage_digest -cne $StorageSha256 -or
        $maintenance.supervised.validation_approval_id -cne $scope.validation_approval_id -or
        $maintenance.supervised.queue_id -cne $scope.queue_id -or
        $activation.serviceDiskLocation -cne 'isolated-disk-v1' -or
        $activation.serviceDiskName -cne "service-$StorageSha256.vhdx" -or
        $activation.storageSha256 -cne $StorageSha256 -or
        $activation.enrollmentSha256 -cne $enrollmentPin) { throw 'Gate records changed.' }
    Assert-AssignedDisk $service $vmPrincipal
    $assigned = Get-SafeDisk $service
    Set-VMHardDiskDrive -VMHardDiskDrive $assigned -Path $original
    $null = Get-SafeDisk $original
    if ((Get-FileHash -LiteralPath $original).Hash -ne $enrolled.childSha256) {
        throw 'Original disk failed readback.'
    }
    [pscustomobject]@{ SettlementSha256 = $SettlementSha256; VmState = 'Off'; OriginalDiskRestored = $true }
    return
}
$null = Get-SafeDisk $original
function Write-OfflinePartition([string]$blank,[string]$template,[string]$candidate,[int]$block,[string]$expected){
 if($block -lt 1MB -or $block -gt 256MB -or ($block -band ($block-1))){throw 'Unsupported geometry'}
 $start=1074790400L
 $end=3758079488L
 $table=[uint32[]]::new(256)
 for($i=0;$i -lt 256;$i++){
  $v=[uint32]$i
  for($j=0;$j -lt 8;$j++){if($v -band 1){$v=($v -shr 1) -bxor 2197175160L}else{$v=$v -shr 1}}
  $table[$i]=$v
 }
 function Get-Crc32C([byte[]]$data,[int]$offset,[int]$length){
  $crc=[uint32]::MaxValue
  for($k=$offset;$k -lt ($offset+$length);$k++){
   if($k -ge ($offset+4) -and $k -lt ($offset+8)){$b=0}else{$b=$data[$k]}
   $crc=($crc -shr 8) -bxor $table[($crc -bxor $b) -band 255]
  }
  return [uint32]($crc -bxor [uint32]::MaxValue)
 }
 $source=[IO.File]::OpenRead($blank)
 try{
  if($source.Length -ne 4MB){throw 'Expected a new four MiB VHDX'}
  $buf=[byte[]]::new(4MB)
  if($source.Read($buf,0,$buf.Length) -ne $buf.Length){throw 'Short child read'}
 }finally{$source.Dispose()}
 $ascii=[Text.Encoding]::ASCII
 if($ascii.GetString($buf,0,8) -cne 'vhdxfile'){throw 'Invalid identifier'}
 $fileId=[guid]::NewGuid().ToByteArray()
 $dataId=[guid]::NewGuid().ToByteArray()
 foreach($o in @(65536,131072)){
  if($ascii.GetString($buf,$o,4) -cne 'head' -or [BitConverter]::ToUInt32($buf,$o+4) -ne (Get-Crc32C $buf $o 4096) -or [BitConverter]::ToUInt64($buf,$o+48) -or [BitConverter]::ToUInt64($buf,$o+56) -or [BitConverter]::ToUInt32($buf,$o+64) -ne 65536 -or [BitConverter]::ToUInt32($buf,$o+68) -ne 1MB -or [BitConverter]::ToUInt64($buf,$o+72) -ne 1MB){throw 'Unsupported or dirty VHDX header'}
  $seq=[BitConverter]::ToUInt64($buf,$o+8)
  [BitConverter]::GetBytes([uint64]($seq+2)).CopyTo($buf,$o+8)
  $fileId.CopyTo($buf,$o+16)
  $dataId.CopyTo($buf,$o+32)
  [BitConverter]::GetBytes((Get-Crc32C $buf $o 4096)).CopyTo($buf,$o+4)
 }
 foreach($o in @(196608,262144)){
  if($ascii.GetString($buf,$o,4) -cne 'regi' -or [BitConverter]::ToUInt32($buf,$o+4) -ne (Get-Crc32C $buf $o 65536) -or [BitConverter]::ToUInt32($buf,$o+8) -ne 2){throw 'Unsupported region table'}
  foreach($entry in @(16,48)){
   $p=$o+$entry
   $guid=[guid]::new([byte[]]$buf[$p..($p+15)])
   $location=if($entry -eq 16){3MB}else{2MB}
   $wanted=if($entry -eq 16){'2dc27766-f623-4200-9d64-115e9bfd4a08'}else{'8b7ca206-4790-4b9a-b8fe-575f050f886e'}
   if($guid -ne $wanted -or [BitConverter]::ToUInt64($buf,$p+16) -ne $location -or [BitConverter]::ToUInt32($buf,$p+24) -ne 1MB){throw 'Unexpected region layout'}
  }
 }
 $empty=[byte[]]::new(1MB)
 if([Convert]::ToBase64String($buf,3MB,1MB) -cne [Convert]::ToBase64String($empty)){throw 'Child has allocations'}
 $inFile=[IO.File]::OpenRead($template)
 try{
  if($inFile.Length -ne ($end-$start) -or (Get-FileHash -InputStream $inFile).Hash -ne $expected){throw 'Wrong partition'}
  $inFile.Position=0
  $bitmap=[byte[]]::new(1MB)
  for($i=[int]($start/4096);$i -lt [math]::Floor($end/4096);$i++){$bitmap[$i]=255}
  $bitmap[$i]=[byte]((1 -shl (($end%4096)/512))-1)
  $first=[int][math]::Floor($start/$block)
  $last=[int][math]::Floor(($end-1)/$block)
  [BitConverter]::GetBytes([long](4MB+6)).CopyTo($buf,3MB+8*(4GB/$block))
  for($i=$first;$i -le $last;$i++){
   $state=if(($i*$block -lt $start) -or (($i+1)*$block -gt $end)){7}else{6}
   [BitConverter]::GetBytes([long](5MB+($i-$first)*[long]$block+$state)).CopyTo($buf,3MB+8*$i)
  }
  $diskAcl = [Security.AccessControl.FileSecurity]::new()
  $diskAcl.SetSecurityDescriptorSddlForm('O:BAD:P(A;;FA;;;SY)(A;;FA;;;BA)')
  $out=[IO.FileStream]::new($candidate,[IO.FileMode]::CreateNew,
    [Security.AccessControl.FileSystemRights]::FullControl,[IO.FileShare]::None,65536,[IO.FileOptions]::None,$diskAcl)
  try{
   $out.Write($buf,0,$buf.Length)
   $out.Write($bitmap,0,$bitmap.Length)
   $offset=5MB+$start-$first*$block
   $out.Position=$offset
   $inFile.CopyTo($out,1MB)
   $out.SetLength(5MB+($last-$first+1)*[long]$block)
   $out.Flush($true)
   $out.Position=$offset
   $hash=[Security.Cryptography.SHA256]::Create()
   try{
    $left=$end-$start
    while($left -gt 0){
     $read=$out.Read($buf,0,[int][math]::Min([long]$buf.Length,[long]$left))
     if(!$read){throw 'Short readback'}
     [void]$hash.TransformBlock($buf,0,$read,$buf,0)
     $left-=$read
    }
    [void]$hash.TransformFinalBlock($empty,0,0)
    if([BitConverter]::ToString($hash.Hash).Replace('-','') -ne $expected){throw 'Partition readback failed'}
   }finally{$hash.Dispose()}
  }finally{$out.Dispose()}
 }finally{$inFile.Dispose()}
}


# The controller derives this cutoff from the durable gate start. Expiry
# blocks new work only. Abort and settlement must still restore the disk.
function Assert-GateWindow {
    if ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() -ge [long]$seal.gateAdmissionBeforeMs) {
        throw 'Staged validation gate expired. Do not install or boot this disk.'
    }
}
Assert-GateWindow
$parent = Get-VHD -Path $base
if ($parent.ParentPath -or $parent.Attached -or $parent.Size -ne 32213303296L -or
    $parent.Size -gt $enrolled.diskBytes -or
    [IO.DriveInfo]::new('C:\').AvailableFreeSpace -lt (6GB + (Get-Item -LiteralPath $base).Length)) {
    throw 'Unsupported retained Ubuntu image geometry or capacity'
}
$directoryAcl = [Security.AccessControl.DirectorySecurity]::new()
$directoryPolicy = 'O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)'
$directoryAcl.SetSecurityDescriptorSddlForm($directoryPolicy)
[IO.DirectoryInfo]::new($diskDirectory).Create($directoryAcl)
Assert-ServiceDirectory
[IO.File]::Copy($base, $serviceBase)
Assert-PrivateItem $serviceBase
if ((Get-FileHash -LiteralPath $serviceBase).Hash -ne $enrolled.parentSha256) {
    throw 'Copied parent image digest mismatch.'
}
$null = New-VHD -Path $service -ParentPath $serviceBase -Differencing
Assert-PrivateItem $service
function Confirm-Child([string]$path){
 $disk=Get-VHD -Path $path -ErrorAction Stop
 if($disk.VhdType -ne 'Differencing' -or $disk.VhdFormat -ne 'VHDX' -or $disk.ParentPath -ne $serviceBase -or $disk.Attached -or $disk.Size -ne $parent.Size -or $disk.LogicalSectorSize -ne 512 -or !(Test-VHD -Path $path -ErrorAction Stop)){throw "Unexpected child $path"}
 return $disk.BlockSize
}
$block = Confirm-Child $service
$inertDigest = (Get-FileHash -LiteralPath $service).Hash
Set-AssignedDiskAccess $serviceBase 'Read, Synchronize'
Set-AssignedDiskAccess $service 'Read, Write, Synchronize'
Assert-AssignedDisk $serviceBase $vmPrincipal -ReadOnly
Assert-AssignedDisk $service $vmPrincipal
$originalDrive = Get-SafeDisk $original
Assert-GateWindow
try {
    Set-VMHardDiskDrive -VMHardDiskDrive $originalDrive -Path $service
    $null = Get-SafeDisk $service
    Assert-PrivateItem $root
    Assert-PrivateItem $start
    # Re-establish custody while the attached image is still empty and the
    # disposable parent contains only the pinned OS image.
    $assignedDirectoryAcl = Get-Acl -LiteralPath $diskDirectory
    if (((Get-Item -LiteralPath $diskDirectory -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $assignedDirectoryAcl.GetOwner([Security.Principal.SecurityIdentifier]).Value -cne 'S-1-5-32-544') {
        throw 'Unexpected service directory owner or link.'
    }
    $directoryAcl = [Security.AccessControl.DirectorySecurity]::new()
    $directoryAcl.SetSecurityDescriptorSddlForm($directoryPolicy)
    [IO.Directory]::SetAccessControl($diskDirectory, $directoryAcl)
    Assert-ServiceDirectory
    Set-AssignedDiskAccess $serviceBase 'Read, Synchronize'
    Set-AssignedDiskAccess $service 'Read, Write, Synchronize'
    Assert-AssignedDisk $serviceBase $vmPrincipal -ReadOnly
    Assert-AssignedDisk $service $vmPrincipal
    if ((Get-FileHash -LiteralPath $service).Hash -ne $inertDigest -or
        (Get-FileHash -LiteralPath $serviceBase).Hash -ne $enrolled.parentSha256) {
        throw 'Inert disk chain changed during assignment.'
    }
    Assert-GateWindow
    Write-OfflinePartition $service $template $prepared $block $seal.partition
    Assert-PrivateItem $prepared
    if ((Confirm-Child $prepared) -ne $block) { throw 'Changed disk geometry' }
    Set-AssignedDiskAccess $prepared 'Read, Write, Synchronize'
    Assert-AssignedDisk $prepared $vmPrincipal
    $AssignedDiskSha256 = (Get-FileHash -LiteralPath $prepared).Hash.ToLowerInvariant()
    if ($AssignedDiskSha256 -eq $enrolled.childSha256) { throw 'Invalid service image' }
    $null = Get-SafeDisk $service
    Assert-GateWindow
    # Both files are in the same private directory. Replace the offline
    # placeholder without another Hyper-V device assignment.
    [IO.File]::Replace($prepared, $service, $blankBackup)
    Assert-ServiceDirectory
    Assert-AssignedDisk $service $vmPrincipal
    Assert-AssignedDisk $serviceBase $vmPrincipal -ReadOnly
    if ((Confirm-Child $service) -ne $block -or
        (Get-FileHash -LiteralPath $service).Hash -ne $AssignedDiskSha256 -or
        (Get-FileHash -LiteralPath $blankBackup).Hash -ne $inertDigest) {
        throw 'Offline replacement readback failed.'
    }
    $null = Get-SafeDisk $service
    Assert-GateWindow
} catch {
    # No activation record exists yet. Restore only the verified, enrolled
    # disk and retain the disposable directory and original failure.
    $failedVm = Get-VM -Id ([guid]$enrolled.vmId) -ErrorAction Stop
    $failedDisk = @(Get-VMHardDiskDrive -VM $failedVm)
    if ($failedDisk.Count -eq 1 -and $failedDisk[0].Path -eq $service) {
        $assigned = Get-SafeDisk $service
        if ((Get-FileHash -LiteralPath $original).Hash -ne $enrolled.childSha256 -or
            (Get-FileHash -LiteralPath $base).Hash -ne $enrolled.parentSha256) {
            throw 'Original disk chain changed. Preserve the offline VM for recovery.'
        }
        Set-VMHardDiskDrive -VMHardDiskDrive $assigned -Path $original
    }
    $null = Get-SafeDisk $original
    if ((Get-FileHash -LiteralPath $original).Hash -ne $enrolled.childSha256) {
        throw 'Original disk failed readback after attempted assignment.'
    }
    throw
}

$record = [ordered]@{
    serviceDiskLocation = 'isolated-disk-v1'
    serviceDiskName = "service-$StorageSha256.vhdx"
    role = 'protected-validation'
    enrollmentSha256 = $enrollmentPin
    enrollmentId = $enrolled.enrollmentId
    executionEnabled = $true
    serviceDiskSha256 = $AssignedDiskSha256
    additionalSpendingCents = 0
    storageSha256 = $StorageSha256
}

$activation = Write-NewRecord 'activation' $record
$profile | Add-Member -NotePropertyMembers @{
    registration_id = $registered.registration.allocation_name
    enrollment_id = $enrolled.enrollmentId
    storage_digest = $StorageSha256
    enrollment_digest = $enrollmentPin
    activation_digest = $activation
    powershell_digest = $PowerShellSha256.ToLowerInvariant()
    system_root = $env:SystemRoot
}
$maintenance = Write-NewRecord 'maintenance' $profile
$null = Get-SafeDisk $service
[pscustomobject]@{
    ActivationSha256 = $activation
    MaintenanceSha256 = $maintenance
    AttachmentId = $seal.attachment
    ServiceDiskSha256 = $AssignedDiskSha256
    VmState = 'Off'
}
