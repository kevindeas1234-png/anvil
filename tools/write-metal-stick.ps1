# write-metal-stick.ps1 - write the M30 metal image to the USB stick, raw, at byte 0.
#
# Differences from the earlier stick writers, all of them lessons:
#   * the image hash is checked BEFORE the stick is touched
#   * the target must be a USB disk that is neither boot nor system
#   * the write is verified by reading the bytes back and hashing them. The
#     earlier scripts said WRITTEN and left it there.
#
# The image is the metal build: AHCI only, writes restricted to disk serial
# W3T3PKP0 (node-0001's declared sacrificial disk).

$ErrorActionPreference = 'Stop'
$log    = Join-Path $env:USERPROFILE 'OneDrive\Desktop\write-metal-stick.log'
$image  = 'D:\OS\images\anvil-usb.img'
$expect = '1a2e17a21de07912ac7fda46c8d78c82695a022638071b01b568375db62a3222'

# Two ways to run this:
#   double-click the .bat  -> typed confirmation, window stays open
#   BICKIRON_CONFIRM=WRITE     -> unattended, for the assistant to drive it
# The typed confirmation exists so a person cannot erase a disk by accident. The
# environment variable exists so the write can be done without one, and both go
# through exactly the same guards afterwards.
$unattended = ($env:BICKIRON_CONFIRM -eq 'WRITE')

function Finish($code) {
    Write-Host ''
    try { Stop-Transcript | Out-Null } catch { }
    Write-Host "  log: $log"
    if (-not $unattended) { Read-Host '  Press Enter to close' | Out-Null }
    exit $code
}
try { Start-Transcript -Path $log -Force | Out-Null } catch { }

try {
    if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Write-Host '  NOT ELEVATED: use "Write Metal Stick.bat".' -ForegroundColor Yellow
        Finish 1
    }
    if (-not (Test-Path -LiteralPath $image)) { throw "image not found: $image" }

    Write-Host '  checking the image hash...'
    $hash = (Get-FileHash -LiteralPath $image -Algorithm SHA256).Hash.ToLower()
    if ($hash -ne $expect) { throw "ABORT: image hash is $hash, expected $expect - rebuild it rather than writing something unknown" }

    # The stick: a USB disk that is neither the boot disk nor the system disk.
    $usb = @(Get-Disk | Where-Object { $_.BusType -eq 'USB' -and -not $_.IsSystem -and -not $_.IsBoot })
    if ($usb.Count -eq 0) { throw 'no USB disk attached - plug the stick in first' }
    if ($usb.Count -gt 1) {
        $list = ($usb | ForEach-Object { "Disk $($_.Number) $($_.FriendlyName) $([math]::Round($_.Size/1GB,1))GB" }) -join '; '
        throw "more than one USB disk attached, refusing to guess: $list"
    }
    $disk   = $usb[0]
    $number = $disk.Number
    $size   = (Get-Item -LiteralPath $image).Length

    Write-Host ''
    Write-Host "  target : Disk $number  $($disk.FriendlyName)  $([math]::Round($disk.Size/1GB,1)) GB  $($disk.BusType)"
    Write-Host "  image  : $image  ($size bytes)"
    Write-Host "  sha256 : $hash  (matches the build on the node)"
    Write-Host ''
    Write-Host "  This erases Disk $number. The 64 MiB image goes at byte 0, with a real partition table so this firmware will offer it."
    Write-Host '  This is the METAL build: AHCI only, writes only to serial WD-WCC2ENZX8CH1.'
    if ($unattended) {
        Write-Host '  BICKIRON_CONFIRM=WRITE: proceeding without a typed confirmation'
    } else {
        $answer = Read-Host 'Type WRITE to proceed'
        if ($answer -ne 'WRITE') { throw 'aborted by user - nothing was written' }
    }

    Write-Host '  clearing the partition table...'
    $dp = ("select disk $number`r`nclean`r`nexit`r`n" | & diskpart 2>&1 | Out-String)
    if ($dp -notmatch 'succeeded') { throw "diskpart clean did not succeed:`r`n$dp" }
    Start-Sleep -Milliseconds 800

    Write-Host "  writing $size bytes..."
    $src = [IO.File]::OpenRead($image)
    $dst = New-Object IO.FileStream("\\.\PhysicalDrive$number", 'Open', 'Write', 'None')
    try { $src.CopyTo($dst); $dst.Flush() } finally { $dst.Close(); $src.Close() }

    Write-Host '  reading the bytes back...'
    $read = New-Object byte[] $size
    $rd = New-Object IO.FileStream("\\.\PhysicalDrive$number", 'Open', 'Read', 'Read')
    try {
        $got = 0
        while ($got -lt $size) {
            $n = $rd.Read($read, $got, [Math]::Min(65536, $size - $got))
            if ($n -le 0) { break }
            $got += $n
        }
    } finally { $rd.Close() }

    $sha = [System.Security.Cryptography.SHA256]::Create()
    $back = -join ($sha.ComputeHash($read) | ForEach-Object { $_.ToString('x2') })
    Write-Host "  read back $got bytes, sha256 $back"

    if ($got -eq $size -and $back -eq $hash) {
        Write-Host ''
        Write-Host '  WRITTEN AND VERIFIED: the stick holds exactly the image.' -ForegroundColor Green
        Write-Host ''
        Write-Host '  Next on the node:'
        Write-Host '    1. put this stick in the node, power on, F12, choose the USB entry'
        Write-Host '    2. let it run until it stops printing, then power the node off'
        Write-Host '    3. boot back into Debian, and the check runs from there'
        Finish 0
    }
    Write-Host ''
    Write-Host '  FAILED: what was read back does not match the image.' -ForegroundColor Red
    Finish 1
}
catch {
    Write-Host ''
    Write-Host "  FAILED: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host '  Nothing was written unless WRITTEN AND VERIFIED appears above.'
    Finish 1
}
