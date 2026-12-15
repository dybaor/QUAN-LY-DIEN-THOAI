"""
Quản lý cấu hình DNS Windows, đồng bộ file hosts và tắt DoH trình duyệt cho OGK Agent.
- Backup DNS gốc vào `original_dns.json` (chỉ ghi nếu chưa tồn tại để tránh ghi đè 127.0.0.1).
- Trỏ DNS IPv4 các adapter đang Up về 127.0.0.1 (hỗ trợ cả IPv6 ::1 khi bật).
- Đồng bộ vùng `# >>> KIDGATE-MANAGED-START >>>` ... `# <<< KIDGATE-MANAGED-END <<<` trong file hosts.
- Khôi phục DNS gốc và dọn sạch file hosts khi dừng / gỡ Agent.
"""

import ctypes
import json
import os
import subprocess
import sys
from typing import Iterable, Optional, Set

HOSTS_PATH = r"C:\Windows\System32\drivers\etc\hosts"
HOSTS_START_MARKER = "# >>> KIDGATE-MANAGED-START >>>"
HOSTS_END_MARKER = "# <<< KIDGATE-MANAGED-END <<<"
MAX_HOSTS_DOMAINS = 2000


def is_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _run(cmd: list[str], timeout: float = 10.0) -> subprocess.CompletedProcess:
    kwargs = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": timeout}
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run(cmd, **kwargs)


def flush_dns_cache() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return _run(["ipconfig", "/flushdns"], timeout=5.0).returncode == 0
    except Exception:
        return False


def _powershell_json(script: str):
    if sys.platform != "win32":
        return []
    res = _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], timeout=12.0)
    if res.returncode != 0 or not res.stdout.strip():
        return []
    try:
        parsed = json.loads(res.stdout)
        return parsed if isinstance(parsed, list) else [parsed]
    except ValueError:
        return []


def get_active_adapters_dns() -> list[dict]:
    """Lấy danh sách adapter mạng vật lý đang Up (bỏ qua loopback/VPN ảo) kèm DNS hiện tại."""
    ps = r"""
$adapters = @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Up' -and $_.Virtual -eq $false -and $_.InterfaceDescription -notmatch 'Loopback|Bluetooth|VPN|Radmin|TAP|WireGuard' })
if ($adapters.Count -eq 0) {
    $adapters = @(Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Up' -and $_.Virtual -eq $false -and $_.InterfaceDescription -notmatch 'Loopback' })
}
$result = @()
foreach ($a in $adapters) {
    $v4 = (Get-DnsClientServerAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue).ServerAddresses
    $v6 = (Get-DnsClientServerAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv6 -ErrorAction SilentlyContinue).ServerAddresses
    $result += [PSCustomObject]@{
        ifIndex = [int]$a.ifIndex
        alias = [string]$a.Name
        ipv4 = @($v4)
        ipv6 = @($v6)
    }
}
$result | ConvertTo-Json -Compress -Depth 4
"""
    return _powershell_json(ps)


def configure_system_dns(backup_path: str, dns_server: str = "127.0.0.1", ipv6_dns_server: Optional[str] = None) -> bool:
    """Trỏ DNS của các card mạng đang hoạt động về 127.0.0.1; chỉ lưu backup nếu chưa tồn tại."""
    if not is_admin():
        return False
    adapters = get_active_adapters_dns()
    if not adapters:
        return False

    if not os.path.exists(backup_path):
        os.makedirs(os.path.dirname(backup_path) or ".", exist_ok=True)
        backup = {}
        for item in adapters:
            idx = str(item.get("ifIndex"))
            v4 = [ip for ip in (item.get("ipv4") or []) if ip and ip != dns_server]
            v6 = [ip for ip in (item.get("ipv6") or []) if ip and ip != (ipv6_dns_server or "::1")]
            backup[idx] = {"alias": item.get("alias", ""), "ipv4": v4, "ipv6": v6}
        with open(backup_path, "w", encoding="utf-8") as handle:
            json.dump(backup, handle, ensure_ascii=False, indent=2)

    ok = False
    for item in adapters:
        idx = int(item["ifIndex"])
        alias = item.get("alias", "")
        res = _run([
            "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ServerAddresses ('{dns_server}')",
        ])
        if res.returncode != 0 and alias:
            res = _run(["netsh", "interface", "ipv4", "set", "dnsservers", f"name={alias}", "static", dns_server, "primary"])
        if res.returncode == 0:
            ok = True
        if ipv6_dns_server:
            _run([
                "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ServerAddresses ('{ipv6_dns_server}')",
            ])
        elif alias:
            # Xóa IPv6 DNS tĩnh nếu có để tránh trình duyệt đi vòng qua IPv6 DNS thay vì 127.0.0.1
            _run(["netsh", "interface", "ipv6", "delete", "dnsservers", alias, "all"])

    if ok:
        flush_dns_cache()
    return ok


def restore_system_dns(backup_path: str) -> bool:
    """Khôi phục cấu hình DNS gốc từ original_dns.json (hoặc trả về DHCP) rồi xóa file backup."""
    if not is_admin() or not os.path.exists(backup_path):
        return False
    try:
        with open(backup_path, encoding="utf-8") as handle:
            backup = json.load(handle)
    except (OSError, ValueError):
        return False

    for idx_str, info in (backup.items() if isinstance(backup, dict) else []):
        try:
            idx = int(idx_str)
        except ValueError:
            continue
        v4 = [ip for ip in (info.get("ipv4") or []) if ip and ip != "127.0.0.1"]
        if v4:
            joined = ",".join(f"'{ip}'" for ip in v4)
            cmd = f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ServerAddresses ({joined})"
        else:
            cmd = f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ResetServerAddresses"
        _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd])

        v6 = [ip for ip in (info.get("ipv6") or []) if ip and ip != "::1"]
        if v6:
            joined6 = ",".join(f"'{ip}'" for ip in v6)
            _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                  f"Set-DnsClientServerAddress -InterfaceIndex {idx} -ServerAddresses ({joined6})"])
        else:
            alias = str(info.get("alias") or "")
            if alias:
                _run(["netsh", "interface", "ipv6", "delete", "dnsservers", alias, "all"])
            else:
                _run(["netsh", "interface", "ipv6", "delete", "dnsservers", str(idx), "all"])

    try:
        os.remove(backup_path)
    except OSError:
        pass
    flush_dns_cache()
    return True


def reset_loopback_dns_leftovers() -> bool:
    """Dọn mọi DNS 127.0.0.1 / ::1 còn sót trên tất cả card mạng (kể cả VPN/virtual) khi DNS Proxy tắt."""
    if not is_admin():
        return False
    ps = r"""
$fixed = $false
foreach ($entry in (Get-DnsClientServerAddress -ErrorAction SilentlyContinue)) {
    $ips = @($entry.ServerAddresses | Where-Object { $_ })
    if (($ips -contains '127.0.0.1') -or ($ips -contains '::1')) {
        $clean = @($ips | Where-Object { $_ -ne '127.0.0.1' -and $_ -ne '::1' })
        if ($clean.Count -gt 0) {
            Set-DnsClientServerAddress -InterfaceIndex $entry.InterfaceIndex -ServerAddresses $clean -ErrorAction SilentlyContinue
        } else {
            Set-DnsClientServerAddress -InterfaceIndex $entry.InterfaceIndex -ResetServerAddresses -ErrorAction SilentlyContinue
        }
        $fixed = $true
    }
}
if ($fixed) { Write-Output 'RESET' }
"""
    res = _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=12.0)
    if "RESET" in (res.stdout or ""):
        flush_dns_cache()
        return True
    return False


def _domain_matches(domain: str, domain_set: Set[str]) -> bool:
    parts = domain.split(".")
    return any(".".join(parts[i:]) in domain_set for i in range(len(parts)))


def _strip_managed_hosts_block(content: str) -> str:
    lines = content.splitlines()
    kept = []
    inside = False
    for line in lines:
        stripped = line.strip()
        if stripped == HOSTS_START_MARKER:
            inside = True
            continue
        if stripped == HOSTS_END_MARKER:
            inside = False
            continue
        if not inside:
            kept.append(line)
    # Bỏ các dòng trống dư ở cuối
    while kept and not kept[-1].strip():
        kept.pop()
    return ("\n".join(kept) + "\n") if kept else ""


def build_hosts_block(domains: Iterable[str]) -> str:
    entries = []
    for dom in domains:
        clean = str(dom).strip().rstrip(".").lower()
        if not clean:
            continue
        if clean.startswith("www.") and clean.count(".") >= 2:
            clean = clean[4:]
        entries.extend([
            f"0.0.0.0 {clean}",
            f"0.0.0.0 www.{clean}",
            f"0.0.0.0 m.{clean}",
            f":: {clean}",
            f":: www.{clean}",
            f":: m.{clean}",
        ])
    if not entries:
        return ""
    return "\n".join([HOSTS_START_MARKER, *entries, HOSTS_END_MARKER]) + "\n"


def sync_windows_hosts_blocklist(
    blocked_domains: Iterable[str],
    allowed_domains: Iterable[str] = (),
    *,
    hosts_path: str = HOSTS_PATH,
    max_hosts_entries: int = MAX_HOSTS_DOMAINS,
    flush: bool = True,
) -> bool:
    """Đồng bộ danh sách domain bị chặn vào vùng quản lý của file hosts Windows (chống bypass IPv6/cache)."""
    allowed = {str(d).strip().rstrip(".").lower().removeprefix("www.") for d in allowed_domains if str(d).strip()}
    effective = []
    seen = set()
    for raw in blocked_domains:
        dom = str(raw).strip().rstrip(".").lower()
        if dom.startswith("www.") and dom.count(".") >= 2:
            dom = dom[4:]
        if not dom or dom in seen or _domain_matches(dom, allowed):
            continue
        seen.add(dom)
        effective.append(dom)
        if len(effective) >= max_hosts_entries:
            break

    try:
        existing = ""
        if os.path.exists(hosts_path):
            with open(hosts_path, encoding="utf-8", errors="replace") as handle:
                existing = handle.read()
        base = _strip_managed_hosts_block(existing)
        block = build_hosts_block(effective)
        new_content = base + ("\n" + block if base and block else block)
        if new_content == existing:
            return True
        os.makedirs(os.path.dirname(hosts_path) or ".", exist_ok=True)
        with open(hosts_path, "w", encoding="utf-8", newline="\r\n") as handle:
            handle.write(new_content)
        if flush:
            flush_dns_cache()
        return True
    except OSError:
        return False


def clear_windows_hosts_blocklist(*, hosts_path: str = HOSTS_PATH, flush: bool = True) -> bool:
    """Xóa toàn bộ vùng KidGate trong file hosts Windows khi dừng hoặc gỡ Agent."""
    if not os.path.exists(hosts_path):
        return True
    try:
        with open(hosts_path, encoding="utf-8", errors="replace") as handle:
            existing = handle.read()
        cleaned = _strip_managed_hosts_block(existing)
        if cleaned != existing:
            with open(hosts_path, "w", encoding="utf-8", newline="\r\n") as handle:
                handle.write(cleaned)
            if flush:
                flush_dns_cache()
        return True
    except OSError:
        return False


_DOH_POLICY_PATHS = (
    r"SOFTWARE\Policies\Microsoft\Edge",
    r"SOFTWARE\Policies\Google\Chrome",
    r"SOFTWARE\Policies\BraveSoftware\Brave-Browser",
    r"SOFTWARE\Policies\CocCoc\Browser",
)


def configure_browser_doh_policies(disable: bool = True) -> bool:
    """Tắt (hoặc khôi phục) DNS-over-HTTPS tự động của trình duyệt nhân Chromium qua HKLM Policy."""
    if not is_admin():
        return False
    import winreg

    ok = True
    for subkey in _DOH_POLICY_PATHS:
        try:
            if disable:
                with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as key:
                    winreg.SetValueEx(key, "DnsOverHttpsMode", 0, winreg.REG_SZ, "off")
            else:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as key:
                    try:
                        winreg.DeleteValue(key, "DnsOverHttpsMode")
                    except FileNotFoundError:
                        pass
        except OSError:
            ok = False
    return ok


def ensure_system_dns(backup_path: str, dns_server: str = "127.0.0.1", ipv6_dns_server: Optional[str] = None) -> bool:
    """Kiểm tra định kỳ xem các card mạng đang Up có còn trỏ về 127.0.0.1 không; nếu bị đổi thì tự sửa lại."""
    if not is_admin():
        return False
    adapters = get_active_adapters_dns()
    if not adapters:
        return False
    needs_fix = False
    for item in adapters:
        v4 = [ip for ip in (item.get("ipv4") or []) if ip]
        if v4 != [dns_server]:
            needs_fix = True
            break
        if ipv6_dns_server:
            v6 = [ip for ip in (item.get("ipv6") or []) if ip]
            if v6 != [ipv6_dns_server]:
                needs_fix = True
                break
    if not needs_fix:
        return True
    return configure_system_dns(backup_path, dns_server=dns_server, ipv6_dns_server=ipv6_dns_server)


_FIREWALL_RULE_NAMES = (
    "OGK-DNS-Allow-Agent-UDP",
    "OGK-DNS-Allow-Agent-TCP",
    "OGK-DNS-Block-Port53-UDP",
    "OGK-DNS-Block-Port53-TCP",
    "OGK-DNS-Block-DoT-853",
)


def configure_dns_firewall_rules(enable: bool = True, allowed_executables: Optional[Iterable[str]] = None) -> bool:
    """Chặn DNS-over-TLS (port 853) qua Windows Firewall mà không chặn nhầm upstream port 53 của Agent."""
    if not is_admin():
        return False
    for name in _FIREWALL_RULE_NAMES:
        _run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={name}"], timeout=6.0)
    if not enable:
        return True

    # Chú ý: Windows Firewall luôn ưu tiên rule Block trước Allow, nên không đặt rule Block blanket trên port 53
    # (sẽ chặn luôn cả agent_service.exe gửi truy vấn ra 1.1.1.1 / 8.8.8.8). Bảo vệ port 53 dựa vào DNS Watchdog + quyền Standard User.
    res_dot = _run([
        "netsh", "advfirewall", "firewall", "add", "rule",
        "name=OGK-DNS-Block-DoT-853", "dir=out", "action=block", "protocol=TCP",
        "remoteport=853", "enable=yes",
    ], timeout=6.0)
    return res_dot.returncode == 0
