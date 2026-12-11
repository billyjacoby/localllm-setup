# Allow the gateway's port from this PC's own LAN subnet only, and block it from everywhere else.
#   .\allow-lan.ps1 -Address 192.168.1.50 -DryRun     show the rules
#   .\allow-lan.ps1 -Address 192.168.1.50             apply them (elevated PowerShell)
param(
    [Parameter(Mandatory)][string]$Address,
    [int]$Port = 8080,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$group = 'LLM Game Gateway'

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
if ((Get-NetConnectionProfile -InterfaceIndex $ip.InterfaceIndex).NetworkCategory -ne 'Private') {
    throw "The network '$($ip.InterfaceAlias)' is not set to Private. No rules changed."
}
if (Get-NetFirewallProfile | Where-Object { -not $_.Enabled }) { throw 'A Windows Firewall profile is disabled. No rules changed.' }

$size = [long][Math]::Pow(2, 32 - $ip.PrefixLength)
$first = (ConvertTo-Number $Address) - ((ConvertTo-Number $Address) % $size)
$last = $first + $size - 1

# Everything except the LAN subnet and loopback. Block rules win over the broad "allow Python" rules Windows may hold.
$outside = foreach ($range in @(@((ConvertTo-Number '0.0.0.0'), (ConvertTo-Number '126.255.255.255')), @((ConvertTo-Number '128.0.0.0'), (ConvertTo-Number '255.255.255.255')))) {
    $from, $to = $range
    if ($last -lt $from -or $first -gt $to) { "$(ConvertTo-Ip $from)-$(ConvertTo-Ip $to)"; continue }
    if ($first -gt $from) { "$(ConvertTo-Ip $from)-$(ConvertTo-Ip ($first - 1))" }
    if ($last -lt $to) { "$(ConvertTo-Ip ($last + 1))-$(ConvertTo-Ip $to)" }
}

$rules = @(
    @{ DisplayName = "LLM gateway: block TCP $Port outside the LAN"; Action = 'Block'; Profile = 'Any'; RemoteAddress = $outside },
    @{ DisplayName = "LLM gateway: block TCP $Port on Public and Domain networks"; Action = 'Block'; Profile = @('Public', 'Domain'); RemoteAddress = 'Any' },
    @{ DisplayName = "LLM gateway: allow TCP $Port from the LAN"; Action = 'Allow'; Profile = 'Private'; LocalAddress = $Address
       RemoteAddress = "$(ConvertTo-Ip $first)-$(ConvertTo-Ip $last)"; InterfaceAlias = $ip.InterfaceAlias }
)
if ($DryRun) { $rules | ConvertTo-Json -Depth 4; return }

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { throw 'Run this from an elevated PowerShell. No rules changed.' }
Get-NetFirewallRule -Group $group -ErrorAction SilentlyContinue | Remove-NetFirewallRule
foreach ($rule in $rules) { New-NetFirewallRule @rule -Group $group -Direction Inbound -Enabled True -Protocol TCP -LocalPort $Port | Out-Null }
"Port $Port is open to $(ConvertTo-Ip $first)-$(ConvertTo-Ip $last) only."
