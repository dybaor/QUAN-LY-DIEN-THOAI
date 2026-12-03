"""
OGK SafeSearch & DoH Canary Controller
- Trả mã lỗi NXDOMAIN cho các miền DoH Canary (Firefox, Apple Private Relay).
- Cưỡng chế SafeSearch bằng CNAME (Google, Bing, DuckDuckGo, YouTube) kèm IP A/AAAA để Windows stub resolver dùng ngay.
"""

from typing import Dict, Optional, Set, Tuple
from dnslib import A, AAAA, CNAME, QTYPE, RCODE, RR, DNSRecord

# Danh sách (cname_target, ipv4, ipv6) chính thức
SAFESEARCH_CNAME_MAP: Dict[str, Tuple[str, Optional[str], Optional[str]]] = {
    "google.com": ("forcesafesearch.google.com.", "216.239.38.120", "2001:4860:4802:32::78"),
    "www.google.com": ("forcesafesearch.google.com.", "216.239.38.120", "2001:4860:4802:32::78"),
    "google.com.vn": ("forcesafesearch.google.com.", "216.239.38.120", "2001:4860:4802:32::78"),
    "www.google.com.vn": ("forcesafesearch.google.com.", "216.239.38.120", "2001:4860:4802:32::78"),
    "bing.com": ("strict.bing.com.", "204.79.197.220", None),
    "www.bing.com": ("strict.bing.com.", "204.79.197.220", None),
    "duckduckgo.com": ("safe.duckduckgo.com.", "52.142.124.215", None),
    "www.duckduckgo.com": ("safe.duckduckgo.com.", "52.142.124.215", None),
    "youtube.com": ("restrict.youtube.com.", "216.239.38.119", "2001:4860:4802:32::77"),
    "www.youtube.com": ("restrict.youtube.com.", "216.239.38.119", "2001:4860:4802:32::77"),
    "m.youtube.com": ("restrict.youtube.com.", "216.239.38.119", "2001:4860:4802:32::77"),
    "youtubei.googleapis.com": ("restrict.youtube.com.", "216.239.38.119", "2001:4860:4802:32::77"),
}

# Giữ alias tương thích ngược
SAFESEARCH_MAP: Dict[str, str] = {k: v[1] for k, v in SAFESEARCH_CNAME_MAP.items() if v[1]}
GOOGLE_SAFESEARCH_IPV4 = "216.239.38.120"
GOOGLE_SAFESEARCH_IPV6 = "2001:4860:4802:32::78"

# Danh sách miền Canary DoH
DOH_CANARY_DOMAINS: Set[str] = {
    "use-application-dns.net",
    "mask.icloud.com",
    "mask-h2.icloud.com",
}


def is_doh_canary(qname: str) -> bool:
    host = qname.strip().rstrip(".").lower()
    if not host:
        return False
    parts = host.split(".")
    return any(".".join(parts[i:]) in DOH_CANARY_DOMAINS for i in range(len(parts)))


def build_doh_canary_reply(request: DNSRecord) -> Optional[bytes]:
    qname = str(request.q.qname).rstrip(".").lower()
    if not is_doh_canary(qname):
        return None
    reply = request.reply()
    reply.header.rcode = RCODE.NXDOMAIN
    return reply.pack()


def build_safesearch_reply(request: DNSRecord, safesearch_enabled: bool = True) -> Optional[bytes]:
    if not safesearch_enabled:
        return None
    qname = str(request.q.qname).rstrip(".").lower()
    if qname not in SAFESEARCH_CNAME_MAP:
        return None
    cname_target, ipv4, ipv6 = SAFESEARCH_CNAME_MAP[qname]
    qtype = QTYPE[request.q.qtype]
    reply = request.reply()
    reply.add_answer(RR(request.q.qname, QTYPE.CNAME, rdata=CNAME(cname_target), ttl=300))
    if qtype in ("A", "ANY") and ipv4:
        reply.add_answer(RR(cname_target, QTYPE.A, rdata=A(ipv4), ttl=300))
    if qtype in ("AAAA", "ANY") and ipv6:
        reply.add_answer(RR(cname_target, QTYPE.AAAA, rdata=AAAA(ipv6), ttl=300))
    return reply.pack()


def check_safesearch_or_doh(request: DNSRecord, safesearch_enabled: bool = True) -> Optional[bytes]:
    """Kiểm tra DoH Canary NXDOMAIN hoặc SafeSearch CNAME rewrite."""
    return build_doh_canary_reply(request) or build_safesearch_reply(request, safesearch_enabled=safesearch_enabled)
