# Open open-cascade's ports in WSL2 (mirrored networking) to this PC's own LAN subnet only.
#   .\allow-lan.ps1 -Address 192.168.1.50 -DryRun     show the rules
#   .\allow-lan.ps1 -Address 192.168.1.50             apply them (elevated PowerShell)
# WSL2 traffic goes through the Hyper-V firewall, which blocks inbound by default, so these are Hyper-V firewall rules for
# the WSL VM, not ordinary Windows Firewall rules. Anything outside the subnet stays blocked by that default.
#   TCP 8090        the call page and its /token (put your HTTPS proxy in front; the page has no login)
#   TCP 7880        LiveKit signalling (put your WSS proxy in front)
#   TCP 7881        LiveKit media over TCP (browsers connect straight to it)
#   UDP 7882        LiveKit media over UDP (browsers connect straight to it)
param(
    [Parameter(Mandatory)][string]$Address,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$wsl = '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}'  # the Hyper-V firewall's id for WSL

function ConvertTo-Number([string]$Ip) {
    $bytes = ([Net.IPAddress]$Ip).GetAddressBytes()
    [Array]::Reverse($bytes)
    [long][BitConverter]::ToUInt32($bytes, 0)
}
function ConvertTo-Ip([long]$Number) {
    '{0}.{1}.{2}.{3}' -f (($Number -shr 24) -band 255), (($Number -shr 16) -band 255), (($Number -shr 8) -band 255), ($Number -band 255)
}

$ip = Get-NetIPAddress -AddressFamily IPv4 | Where-Object IPAddress -eq $Address
if (-not $ip) { throw "$Address is not an address of this PC. No rules changed." }
$size = [long][Math]::Pow(2, 32 - $ip.PrefixLength)
$first = (ConvertTo-Number $Address) - ((ConvertTo-Number $Address) % $size)
$lan = "$(ConvertTo-Ip $first)/$($ip.PrefixLength)"

$rules = @(
    @{ Name = 'open-cascade-tcp'; DisplayName = 'open-cascade: page and LiveKit TCP from the LAN'; Protocol = 'TCP'; LocalPorts = @('8090', '7880', '7881') },
    @{ Name = 'open-cascade-udp'; DisplayName = 'open-cascade: LiveKit UDP from the LAN'; Protocol = 'UDP'; LocalPorts = @('7882') }
)
if ($DryRun) { $rules | ForEach-Object { $_ + @{ RemoteAddresses = $lan } } | ConvertTo-Json; return }

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw 'Run this from an elevated PowerShell. No rules changed.' }
foreach ($rule in $rules) {
    Remove-NetFirewallHyperVRule -Name $rule.Name -ErrorAction SilentlyContinue
    New-NetFirewallHyperVRule @rule -VMCreatorId $wsl -Direction Inbound -Action Allow -Enabled True -RemoteAddresses $lan | Out-Null
}
"open-cascade ports are open to $lan only."
