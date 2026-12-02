# Kéo thư mục ~/phyrc_live trên VM về máy Windows theo chu kỳ, dùng cùng cấu hình SSH với VS Code Remote-SSH.
# Cách dùng (PowerShell trên Windows):
#   powershell -ExecutionPolicy Bypass -File pull_live.ps1 -HostAlias <ten-host-trong-~/.ssh/config>
# Mở C:\PhyRC_live\latest_rgb.png bằng trình xem ảnh hoặc VS Code để thấy ảnh mới nhất.
param(
  [Parameter(Mandatory = $true)][string]$HostAlias,
  [string]$RemoteDir = "phyrc_live",
  [string]$LocalDir = "C:\PhyRC_live",
  [int]$Interval = 10
)
New-Item -ItemType Directory -Force -Path $LocalDir | Out-Null
Write-Host "[live] keo ${HostAlias}:$RemoteDir -> $LocalDir moi ${Interval}s (Ctrl+C de dung)"
while ($true) {
  # BatchMode=yes: nếu SSH cần mật khẩu thì báo lỗi ngay thay vì treo vòng lặp.
  scp -q -r -o BatchMode=yes -o ConnectTimeout=10 "${HostAlias}:$RemoteDir/*" "$LocalDir" 2>&1 |
    ForEach-Object { Write-Host "[live] scp: $_" }
  Write-Host ("[live] {0:HH:mm:ss} da dong bo" -f (Get-Date))
  Start-Sleep -Seconds $Interval
}
