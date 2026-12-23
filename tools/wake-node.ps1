$ErrorActionPreference = 'Continue'
$mac = '30-56-0F-4D-DE-5B'      # node-0001's NIC (enp5s0, RTL8168)
$bytes = ($mac -split '[-:]') | ForEach-Object { [Convert]::ToByte($_, 16) }
$packet = [byte[]]((1..6 | ForEach-Object { 0xFF }) + ($bytes * 16))

"magic packet: {0} bytes for {1}" -f $packet.Length, $mac

foreach ($target in '255.255.255.255', '192.168.0.255') {
    foreach ($port in 9, 7) {
        try {
            $udp = New-Object System.Net.Sockets.UdpClient
            $udp.EnableBroadcast = $true
            $udp.Connect($target, $port)
            $sent = $udp.Send($packet, $packet.Length)
            "{0}:{1} -> {2} bytes" -f $target, $port, $sent
            $udp.Close()
        } catch {
            "{0}:{1} failed: {2}" -f $target, $port, $_.Exception.Message
        }
    }
}

'--- waiting up to 90s for the node to answer ---'
$up = $false
for ($i = 1; $i -le 18; $i++) {
    Start-Sleep -Seconds 5
    if (Test-Connection -ComputerName node.modem -Count 1 -Quiet -ErrorAction SilentlyContinue) {
        "answering after {0}s" -f ($i * 5)
        $up = $true
        break
    }
}
if (-not $up) { 'no answer after 90s' }
