"""
OGK DNS Proxy Server (UDP + TCP tại 127.0.0.1:53)
Thứ tự xử lý truy vấn theo chuẩn KidGate (OGK):
  0. DoH Canary Domains -> NXDOMAIN
  1. Allowlist (allowed_domains) -> bỏ qua bước chặn, đi tiếp SafeSearch / Upstream
  2. Blocklist (blocked_domains ∪ category_blocked_domains ∪ danh mục bị chặn, exact + subdomain) -> NXDOMAIN / 0.0.0.0 + Log SLD + Popup Tray
  3. SafeSearch CNAME (khi safesearch_enabled=True) -> CNAME SafeSearch
  4. Forward Upstream (1.1.1.1 -> fallback 8.8.8.8) + Log SLD
"""

import json
import os
import re
import socket
import socketserver
import sqlite3
import struct
import sys
import threading
import time
import uuid
from datetime import datetime
from typing import Callable, Dict, Iterable, Optional, Set, Tuple, Union

from dnslib import A, QTYPE, RCODE, RR, DNSRecord

from safesearch import build_doh_canary_reply, build_safesearch_reply

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PROFILE = "6-11"
POLICY_REFRESH_SEC = 30
QUERY_REPORT_INTERVAL_SEC = 600
BLOCK_NOTIFY_COOLDOWN_SEC = 10
DNS_CACHE_TTL_SEC = 30
DNS_CACHE_MAX_ENTRIES = 1024
UPSTREAM_TIMEOUT_SEC = 2.5
SECOND_LEVEL_SUFFIXES = {"com", "net", "org", "edu", "gov", "ac", "co", "info", "biz", "name", "pro", "health", "int"}


def _find_file(name: str) -> str:
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(os.path.join(os.path.dirname(sys.executable), name))
        if hasattr(sys, "_MEIPASS"):
            candidates.append(os.path.join(sys._MEIPASS, name))
    candidates += [os.path.join(CURRENT_DIR, name), os.path.join(os.getcwd(), name)]
    return next((path for path in candidates if os.path.exists(path)), candidates[-1])


BLOCKLIST_FILE = _find_file("blocklist.json")
AGENT_CACHE = os.environ.get("OGK_AGENT_CACHE") or os.path.join(
    os.environ.get("OGK_AGENT_DATA") or os.path.expandvars(r"%ProgramData%\OGKAgent"), "agent_cache.db")


def registrable_domain(qname: str) -> str:
    """Tên miền cấp 2 (vd. m.youtube.com -> youtube.com, www.vnexpress.net -> vnexpress.net, thi.hocmai.com.vn -> hocmai.com.vn)."""
    host = qname.strip().rstrip(".").lower()
    parts = host.split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in SECOND_LEVEL_SUFFIXES:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def domain_matches_set(qname: str, domain_set: Set[str]) -> Optional[str]:
    """Khớp chính xác hoặc bất kỳ subdomain nào (ví dụ cdn.badsite.com khớp badsite.com)."""
    if not domain_set:
        return None
    host = qname.strip().rstrip(".").lower()
    if not host:
        return None
    parts = host.split(".")
    for i in range(len(parts)):
        candidate = ".".join(parts[i:])
        if candidate in domain_set:
            return candidate
    return None


def _parse_domain_set(raw: Union[None, str, Iterable[str]]) -> Set[str]:
    if not raw:
        return set()
    if isinstance(raw, str):
        tokens = re.split(r"[\s,;]+", raw.strip())
    else:
        tokens = [str(item) for item in raw]
    result: Set[str] = set()
    for token in tokens:
        clean = token.strip().rstrip(".").lower()
        if clean.startswith("www.") and clean.count(".") >= 2:
            clean = clean[4:]
        if clean:
            result.add(clean)
    return result


class DNSProxyEngine:
    def __init__(
        self,
        upstream_dns: str = "1.1.1.1",
        fallback_dns: str = "8.8.8.8",
        upstream_port: int = 53,
        cache_path: str = AGENT_CACHE,
        block_mode: Optional[str] = None,
        on_block: Optional[Callable[[str, str], None]] = None,
    ):
        self.upstream_dns = upstream_dns
        self.fallback_dns = fallback_dns
        self.upstream_port = upstream_port
        self.cache_path = cache_path
        self.block_mode = (block_mode or os.environ.get("OGK_DNS_BLOCK_MODE") or "nxdomain").strip().lower()
        self.on_block = on_block

        self.domain_category: Dict[str, str] = {}
        self.doh_resolvers: Set[str] = set()
        self.age_profiles: Dict[str, list] = {}
        self.blocked_categories: Set[str] = set()
        self.category_blocked_domains: Set[str] = set()
        self.has_policy_category_domains = False
        self.custom_blocked: Set[str] = set()
        self.allowed_domains: Set[str] = set()
        self.safesearch_enabled: bool = True

        self.identity: Tuple[Optional[str], Optional[int]] = (None, None)
        self._data_generation = "0"
        self._policy_loaded_at = 0.0
        self._reported: Dict[Tuple[str, str], float] = {}
        self._notified: Dict[str, float] = {}
        self._dns_cache: Dict[Tuple[str, int], Tuple[float, bytes]] = {}
        self._lock = threading.RLock()

        self._load_blocklist()
        self.refresh_policy(force=True)

    # ---------- Danh mục & chính sách ----------
    def _load_blocklist(self):
        if not os.path.exists(BLOCKLIST_FILE):
            return
        with open(BLOCKLIST_FILE, encoding="utf-8") as handle:
            data = json.load(handle)
        with self._lock:
            self.domain_category.clear()
            for category, domains in data.get("categories", {}).items():
                for domain in domains:
                    self.domain_category[domain.strip().lower()] = category
            self.doh_resolvers = {d.strip().lower() for d in data.get("doh_resolvers", [])}
            self.age_profiles = data.get("age_profiles", {})
            self.blocked_categories = set(self.age_profiles.get(DEFAULT_PROFILE, ["inappropriate"]))
        print(f"[DNS_PROXY] Đã nạp {len(self.domain_category)} tên miền thuộc 6 nhóm nội dung.")

    def _cache(self) -> Optional[sqlite3.Connection]:
        if not self.cache_path or not os.path.exists(self.cache_path):
            return None
        conn = sqlite3.connect(self.cache_path, timeout=5)
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def update_policy(self, policy: Optional[dict]):
        """Hot-reload thread-safe khi Agent nhận chính sách mới qua WebSocket/Heartbeat."""
        if not isinstance(policy, dict):
            return
        with self._lock:
            categories = policy.get("blocked_categories")
            if categories is not None:
                if isinstance(categories, str):
                    self.blocked_categories = {c.strip() for c in categories.split(",") if c.strip()}
                else:
                    self.blocked_categories = {str(c).strip() for c in categories if str(c).strip()}
            self.custom_blocked = _parse_domain_set(policy.get("blocked_domains"))
            self.allowed_domains = _parse_domain_set(policy.get("allowed_domains"))
            if "safesearch_enabled" in policy:
                self.safesearch_enabled = bool(policy.get("safesearch_enabled"))
            if "category_blocked_domains" in policy and not policy.get("category_domains_deferred"):
                self.category_blocked_domains = _parse_domain_set(policy.get("category_blocked_domains"))
                self.has_policy_category_domains = True
            else:
                self.category_blocked_domains = set()
                self.has_policy_category_domains = False
            self._dns_cache.clear()
            self._policy_loaded_at = time.monotonic()

    def refresh_policy(self, force: bool = False):
        with self._lock:
            if not force and time.monotonic() - self._policy_loaded_at < POLICY_REFRESH_SEC:
                return
            self._policy_loaded_at = time.monotonic()
        try:
            conn = self._cache()
            if not conn:
                return
            with conn:
                identity = dict(conn.execute(
                    "SELECT key, value FROM agent_identity WHERE key IN ('device_id','child_id','data_generation')"
                ))
                row = conn.execute("SELECT payload FROM cached_policy ORDER BY updated_at DESC LIMIT 1").fetchone()
            conn.close()
        except sqlite3.Error:
            return
        with self._lock:
            self.identity = (identity.get("device_id"), int(identity["child_id"]) if identity.get("child_id") else None)
            self._data_generation = identity.get("data_generation", "0")
        if row:
            try:
                self.update_policy(json.loads(row[0]))
            except ValueError:
                pass

    def classify(self, qname: str) -> str:
        host = qname.strip().rstrip(".").lower()
        parts = host.split(".")
        for i in range(len(parts)):
            category = self.domain_category.get(".".join(parts[i:]))
            if category:
                return category
        return "unclassified"

    def is_blocked(self, qname: str) -> Tuple[bool, str]:
        qname = qname.strip().lower().rstrip(".")
        with self._lock:
            if domain_matches_set(qname, self.doh_resolvers):
                return True, "doh_resolver"
            if domain_matches_set(qname, self.allowed_domains):
                return False, "allowed"
            if domain_matches_set(qname, self.custom_blocked):
                return True, "custom"
            if self.has_policy_category_domains:
                matched = domain_matches_set(qname, self.category_blocked_domains)
                if matched:
                    return True, self.domain_category.get(matched, "category")
                return False, self.classify(qname)
            category = self.classify(qname)
            return category in self.blocked_categories, category

    # ---------- Ghi sự kiện & thông báo ----------
    def report(self, qname: str, event_type: str):
        device_id, child_id = self.identity
        if not device_id or not child_id or "." not in qname or qname.endswith((".arpa", ".local")):
            return
        domain = registrable_domain(qname)
        key = (domain, event_type)
        now = time.monotonic()
        with self._lock:
            if now - self._reported.get(key, -QUERY_REPORT_INTERVAL_SEC) < QUERY_REPORT_INTERVAL_SEC:
                return
            self._reported[key] = now
        threading.Thread(
            target=self._enqueue,
            args=(device_id, child_id, event_type, domain, self._data_generation),
            daemon=True,
        ).start()

    def _notify_block(self, qname: str, reason: str):
        if not self.on_block or "." not in qname or qname.endswith((".arpa", ".local")):
            return
        sld = registrable_domain(qname)
        now = time.monotonic()
        with self._lock:
            if now - self._notified.get(sld, -BLOCK_NOTIFY_COOLDOWN_SEC) < BLOCK_NOTIFY_COOLDOWN_SEC:
                return
            self._notified[sld] = now
        try:
            self.on_block(sld, reason)
        except Exception:
            pass

    def _enqueue(self, device_id: str, child_id: int, event_type: str, domain: str, generation: str):
        try:
            conn = self._cache()
            if not conn:
                return
            with conn:
                conn.execute(
                    "INSERT INTO event_queue (ts, device_id, child_id, type, subject, duration_sec, policy_id, idempotency_key) "
                    "SELECT ?, ?, ?, ?, ?, 0, NULL, ? "
                    "WHERE (SELECT value FROM agent_identity WHERE key = 'device_id') = ? "
                    "AND COALESCE((SELECT value FROM agent_identity WHERE key = 'data_generation'), '0') = ?",
                    (datetime.utcnow().isoformat(), device_id, child_id, event_type, domain, uuid.uuid4().hex,
                     device_id, generation),
                )
            conn.close()
        except sqlite3.Error:
            pass

    def _forward_upstream(self, data: bytes) -> Optional[bytes]:
        targets = [self.upstream_dns]
        if self.fallback_dns and self.fallback_dns != self.upstream_dns:
            targets.append(self.fallback_dns)
        for host in targets:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.settimeout(UPSTREAM_TIMEOUT_SEC)
                    sock.connect((host, self.upstream_port))
                    sock.send(data)
                    return sock.recv(4096)
            except OSError:
                continue
        return None

    # ---------- Xử lý truy vấn theo thứ tự chuẩn KidGate ----------
    def handle_dns_request(self, data: bytes) -> bytes:
        try:
            req = DNSRecord.parse(data)
        except Exception:
            return b""
        self.refresh_policy()
        qname = str(req.q.qname).rstrip(".").lower()

        # Bước 0: Chặn DoH Canary Domains
        doh_reply = build_doh_canary_reply(req)
        if doh_reply:
            return doh_reply

        # Bước 1 & 2: Allowlist -> Blocklist (Allowlist luôn thắng trừ DoH resolver)
        blocked, reason = self.is_blocked(qname)
        if blocked:
            if reason != "doh_resolver":
                print(f"[DOMAIN_BLOCKED] {qname} ({reason}) -> {self.block_mode}")
                self.report(qname, "blocked_domain")
                self._notify_block(qname, reason)
            reply = req.reply()
            if self.block_mode == "zero_ip" and req.q.qtype in (QTYPE.A, QTYPE.ANY):
                reply.add_answer(RR(req.q.qname, QTYPE.A, rdata=A("0.0.0.0"), ttl=60))
            else:
                reply.header.rcode = RCODE.NXDOMAIN
            return reply.pack()

        # Bước 3: Ép SafeSearch CNAME nếu đang bật
        with self._lock:
            safesearch_on = self.safesearch_enabled
        safe_reply = build_safesearch_reply(req, safesearch_enabled=safesearch_on)
        if safe_reply:
            self.report(qname, "domain_query")
            return safe_reply

        # Bước 4: Forward Upstream (có cache ngắn)
        if req.q.qtype in (QTYPE.A, QTYPE.AAAA):
            self.report(qname, "domain_query")
        cache_key = (qname, int(req.q.qtype))
        now = time.monotonic()
        with self._lock:
            cached = self._dns_cache.get(cache_key)
            if cached and cached[0] > now and len(cached[1]) >= 2 and len(data) >= 2:
                return data[:2] + cached[1][2:]

        resp = self._forward_upstream(data)
        if resp:
            with self._lock:
                if len(self._dns_cache) >= DNS_CACHE_MAX_ENTRIES:
                    self._dns_cache.clear()
                self._dns_cache[cache_key] = (now + DNS_CACHE_TTL_SEC, resp)
            return resp

        reply = req.reply()
        reply.header.rcode = RCODE.SERVFAIL
        return reply.pack()


class ThreadedUDPServer(socketserver.ThreadingMixIn, socketserver.UDPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler_cls, engine):
        super().__init__(addr, handler_cls)
        self.engine = engine


class ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler_cls, engine):
        super().__init__(addr, handler_cls)
        self.engine = engine


class ThreadedUDP6Server(ThreadedUDPServer):
    address_family = socket.AF_INET6


class ThreadedTCP6Server(ThreadedTCPServer):
    address_family = socket.AF_INET6


class DNSHandler(socketserver.BaseRequestHandler):
    def handle(self):
        data, sock = self.request
        resp = self.server.engine.handle_dns_request(data)
        if resp:
            try:
                sock.sendto(resp, self.client_address)
            except OSError:
                pass


class DNSTCPHandler(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(3.0)
        try:
            length_bytes = self._recv_exact(2)
            if not length_bytes:
                return
            msg_len = struct.unpack("!H", length_bytes)[0]
            if msg_len <= 0 or msg_len > 65535:
                return
            data = self._recv_exact(msg_len)
            if not data:
                return
            resp = self.server.engine.handle_dns_request(data)
            if resp:
                self.request.sendall(struct.pack("!H", len(resp)) + resp)
        except OSError:
            pass

    def _recv_exact(self, n: int) -> Optional[bytes]:
        chunks = []
        remaining = n
        while remaining > 0:
            chunk = self.request.recv(remaining)
            if not chunk:
                return None
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)


class LocalDNSProxyServer:
    """Quản lý cặp máy chủ DNS cục bộ UDP + TCP tại 127.0.0.1:53 (và ::1:53 nếu khả dụng) với hot-reload policy."""

    def __init__(self, host: str = "127.0.0.1", port: int = 53, engine: Optional[DNSProxyEngine] = None, enable_ipv6: bool = True):
        self.host = host
        self.port = port
        self.enable_ipv6 = enable_ipv6
        self.engine = engine or DNSProxyEngine()
        self.udp_server: Optional[ThreadedUDPServer] = None
        self.tcp_server: Optional[ThreadedTCPServer] = None
        self.udp6_server: Optional[ThreadedUDP6Server] = None
        self.tcp6_server: Optional[ThreadedTCP6Server] = None
        self._threads: list[threading.Thread] = []

    @property
    def ipv6_bound(self) -> bool:
        return bool(self.udp6_server and self.tcp6_server)

    @property
    def bound_port(self) -> int:
        if self.udp_server:
            return self.udp_server.server_address[1]
        if self.tcp_server:
            return self.tcp_server.server_address[1]
        return self.port

    def start(self) -> bool:
        if self.udp_server or self.tcp_server:
            return True
        try:
            self.udp_server = ThreadedUDPServer((self.host, self.port), DNSHandler, self.engine)
            tcp_port = self.udp_server.server_address[1] if self.port == 0 else self.port
            self.tcp_server = ThreadedTCPServer((self.host, tcp_port), DNSTCPHandler, self.engine)
        except OSError:
            self.stop()
            raise
        servers = [("OGKDnsUDP", self.udp_server), ("OGKDnsTCP", self.tcp_server)]
        if self.enable_ipv6 and self.host == "127.0.0.1" and socket.has_ipv6:
            try:
                self.udp6_server = ThreadedUDP6Server(("::1", tcp_port), DNSHandler, self.engine)
                self.tcp6_server = ThreadedTCP6Server(("::1", tcp_port), DNSTCPHandler, self.engine)
                servers.extend([("OGKDnsUDP6", self.udp6_server), ("OGKDnsTCP6", self.tcp6_server)])
            except OSError:
                for srv in (self.udp6_server, self.tcp6_server):
                    if srv:
                        try:
                            srv.server_close()
                        except Exception:
                            pass
                self.udp6_server = None
                self.tcp6_server = None
        for name, srv in servers:
            thread = threading.Thread(target=srv.serve_forever, name=name, daemon=True)
            thread.start()
            self._threads.append(thread)
        return True

    def update_policy(self, policy: Optional[dict]):
        self.engine.update_policy(policy)

    def stop(self):
        for srv in (self.udp_server, self.tcp_server, self.udp6_server, self.tcp6_server):
            if srv:
                try:
                    srv.shutdown()
                except Exception:
                    pass
                try:
                    srv.server_close()
                except Exception:
                    pass
        self.udp_server = None
        self.tcp_server = None
        self.udp6_server = None
        self.tcp6_server = None
        self._threads.clear()


def start_dns_server(host="127.0.0.1", port=53, apply_system_dns: bool = False):
    print("=" * 65)
    print(f"OGK DNS PROXY SERVER LẮNG NGHE TẠI UDP/TCP {host}:{port} — Ctrl + C để dừng")
    print("=" * 65)
    proxy = LocalDNSProxyServer(host=host, port=port)
    proxy.start()
    managed = False
    backup_path = os.path.join(os.path.dirname(AGENT_CACHE), "original_dns.json")
    if apply_system_dns:
        from network_dns import (
            clear_windows_hosts_blocklist, configure_browser_doh_policies,
            configure_dns_firewall_rules, configure_system_dns, is_admin, restore_system_dns,
        )
        if is_admin():
            managed = configure_system_dns(backup_path, ipv6_dns_server="::1" if proxy.ipv6_bound else None)
            configure_browser_doh_policies(disable=True)
            configure_dns_firewall_rules(enable=True, allowed_executables=[sys.executable])
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[STOP] Đang dừng DNS Proxy Server...")
    finally:
        proxy.stop()
        if managed:
            from network_dns import clear_windows_hosts_blocklist, configure_dns_firewall_rules, restore_system_dns
            configure_dns_firewall_rules(enable=False)
            clear_windows_hosts_blocklist()
            restore_system_dns(backup_path)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    start_dns_server(apply_system_dns="--apply-system-dns" in sys.argv)
