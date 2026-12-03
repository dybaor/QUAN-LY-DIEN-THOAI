"""Kiểm thử toàn diện cơ chế chặn tên miền theo kiến trúc KidGate (OGK)."""

import socket
import struct
from unittest.mock import patch

import pytest
from dnslib import QTYPE, RCODE, DNSRecord

from app.models import DeviceEvent, DomainCategory
from app.database import SessionLocal
from app.security import normalize_domain_list, normalize_second_level_domain, sanitize_event_subject
from network_dns import (
    HOSTS_END_MARKER,
    HOSTS_START_MARKER,
    clear_windows_hosts_blocklist,
    sync_windows_hosts_blocklist,
)
from proxy_server import DNSProxyEngine, LocalDNSProxyServer
from ui_bridge import PipeBridge
from ws_client import verify_policy_signature, verify_signed_object


def test_sld_normalization_and_event_sanitization():
    assert normalize_second_level_domain("https://www.BadSite.COM/path?q=1#top") == "badsite.com"
    assert normalize_second_level_domain("sub.cdn.example.com:8443/login") == "example.com"
    assert normalize_second_level_domain("thi.hocmai.com.vn") == "hocmai.com.vn"
    assert normalize_second_level_domain("news.bbc.co.uk") == "bbc.co.uk"
    assert normalize_second_level_domain("127.0.0.1") is None
    assert normalize_second_level_domain("localhost") is None

    assert normalize_domain_list("https://www.a.com/x\nsub.b.com.vn, a.com") == "a.com,b.com.vn"
    with pytest.raises(ValueError):
        normalize_domain_list("valid.com, invalid_domain")

    assert sanitize_event_subject("blocked_domain", "https://video.badsite.com/watch?v=99") == "badsite.com"
    assert sanitize_event_subject("domain_query", "https://docs.python.org/3/library/") == "python.org"
    assert sanitize_event_subject("app_start", "notepad.exe") == "notepad.exe"


def test_policy_domains_allowlist_safesearch_and_hmac_signing(parent, agent):
    client, headers, enrolled = agent

    # Nạp domain vào nhóm inappropriate qua API
    imp = parent.client.post("/api/domain-categories/import", json={
        "category": "inappropriate",
        "domains": "https://www.adult-sim-99.test/video\nsub.gamble-sim-88.com",
    })
    assert imp.status_code == 200, imp.text
    assert imp.json()["submitted"] == 2

    # Cập nhật policy qua PUT /policy/{child_id}
    upd = parent.client.put(f"/policy/{parent.child_id}", json={
        "blocked_categories": "inappropriate",
        "blocked_domains": "https://cdn.custom-block.test/page",
        "allowed_domains": "https://www.adult-sim-99.test/ok",
        "safesearch_enabled": True,
    })
    assert upd.status_code == 200, upd.text

    pol = parent.client.get(f"/policy/{parent.child_id}").json()
    assert pol["blocked_domains"] == "custom-block.test"
    assert pol["allowed_domains"] == "adult-sim-99.test"
    assert pol["safesearch_enabled"] is True
    assert "adult-sim-99.test" in pol["category_blocked_domains"]
    assert "gamble-sim-88.com" in pol["category_blocked_domains"]

    # Agent kéo /agent/policy và xác thực chữ ký HMAC-SHA256
    envelope = client.get("/agent/policy", headers=headers).json()
    verified = verify_policy_signature(envelope, enrolled["policy_key"], enrolled["device_id"])
    assert verified is not None
    assert verified["allowed_domains"] == "adult-sim-99.test"
    assert "gamble-sim-88.com" in verified["category_blocked_domains"]

    # Từ chối nếu bị sửa payload
    tampered = {**envelope, "policy": {**envelope["policy"], "allowed_domains": "gamble-sim-88.com"}}
    assert verify_policy_signature(tampered, enrolled["policy_key"], enrolled["device_id"]) is None

    # Kiểm tra /agent/blocklist cũng ký HMAC hợp lệ
    blk_env = client.get("/agent/blocklist", headers=headers).json()
    blk = verify_signed_object(blk_env, "blocklist", enrolled["policy_key"], enrolled["device_id"])
    assert blk is not None and "gamble-sim-88.com" in blk["category_blocked_domains"]


def test_events_batch_stores_only_sld_for_domains(parent, agent):
    client, headers, _ = agent
    resp = client.post("/events/batch", headers=headers, json=[
        {"ts": "2026-12-01T10:00:00", "type": "blocked_domain",
         "subject": "https://sub.badsite.com/secret/path?token=123", "idempotency_key": "k-sld-1"},
        {"ts": "2026-12-01T10:00:05", "type": "domain_query",
         "subject": "https://en.wikipedia.org/wiki/Python", "idempotency_key": "k-sld-2"},
    ])
    assert resp.status_code == 201 and resp.json()["recorded_count"] == 2
    with SessionLocal() as db:
        subjects = {e.idempotency_key: e.subject for e in db.query(DeviceEvent).filter(
            DeviceEvent.idempotency_key.in_(["k-sld-1", "k-sld-2"])
        ).all()}
    assert subjects == {"k-sld-1": "badsite.com", "k-sld-2": "wikipedia.org"}


def test_dns_proxy_order_allowlist_safesearch_and_udp_tcp(tmp_path):
    blocked_events = []
    engine = DNSProxyEngine(
        cache_path=str(tmp_path / "missing.db"),
        block_mode="nxdomain",
        on_block=lambda sld, reason: blocked_events.append((sld, reason)),
    )
    engine.update_policy({
        "blocked_categories": "inappropriate",
        "category_blocked_domains": ["badsite.com", "youtube.com"],
        "blocked_domains": "custom-bad.org",
        "allowed_domains": "good.badsite.com, allowed-cat.badsite.com",
        "safesearch_enabled": True,
    })

    # 0. DoH Canary -> NXDOMAIN
    for canary in ("use-application-dns.net", "mask.icloud.com", "mask-h2.icloud.com"):
        r = DNSRecord.parse(engine.handle_dns_request(DNSRecord.question(canary, "A").pack()))
        assert r.header.rcode == RCODE.NXDOMAIN

    # 1. Allowlist thắng Blocklist
    assert engine.is_blocked("good.badsite.com") == (False, "allowed")
    assert engine.is_blocked("sub.good.badsite.com") == (False, "allowed")

    # 2. Exact + subdomain blocklist + on_block callback
    assert engine.is_blocked("badsite.com")[0] is True
    assert engine.is_blocked("video.cdn.badsite.com")[0] is True
    assert engine.is_blocked("sub.custom-bad.org") == (True, "custom")

    resp_bad = DNSRecord.parse(engine.handle_dns_request(DNSRecord.question("video.cdn.badsite.com", "A").pack()))
    assert resp_bad.header.rcode == RCODE.NXDOMAIN
    assert ("badsite.com", "category") in blocked_events

    # YouTube bị chặn ở bước 2 trước SafeSearch bước 3
    resp_yt = DNSRecord.parse(engine.handle_dns_request(DNSRecord.question("www.youtube.com", "A").pack()))
    assert resp_yt.header.rcode == RCODE.NXDOMAIN

    # 3. SafeSearch CNAME khi bật
    for host, target in (
        ("www.google.com", "forcesafesearch.google.com."),
        ("www.bing.com", "strict.bing.com."),
        ("duckduckgo.com", "safe.duckduckgo.com."),
    ):
        resp_ss = DNSRecord.parse(engine.handle_dns_request(DNSRecord.question(host, "A").pack()))
        assert resp_ss.header.rcode == RCODE.NOERROR
        cnames = [str(rr.rdata) for rr in resp_ss.rr if rr.rtype == QTYPE.CNAME]
        assert target in cnames

    # Tắt SafeSearch -> không rewrite CNAME nữa, forward upstream (mock)
    engine.update_policy({
        "blocked_categories": "",
        "category_blocked_domains": [],
        "blocked_domains": "",
        "allowed_domains": "",
        "safesearch_enabled": False,
    })
    with patch.object(engine, "_forward_upstream", side_effect=lambda data: DNSRecord.parse(data).reply().pack()) as fwd:
        resp_no_ss = DNSRecord.parse(engine.handle_dns_request(DNSRecord.question("www.google.com", "A").pack()))
        assert fwd.called
        assert not [rr for rr in resp_no_ss.rr if rr.rtype == QTYPE.CNAME]

    # 4. Kiểm tra LocalDNSProxyServer UDP + TCP thực tế trên port ephemeral và hot-reload
    proxy = LocalDNSProxyServer(host="127.0.0.1", port=0, engine=engine)
    proxy.start()
    try:
        port = proxy.bound_port
        proxy.update_policy({
            "blocked_categories": "",
            "category_blocked_domains": ["tcp-blocked.test"],
            "blocked_domains": "",
            "allowed_domains": "",
            "safesearch_enabled": True,
        })
        q = DNSRecord.question("sub.tcp-blocked.test", "A").pack()

        # UDP query
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.settimeout(2.0)
            udp.sendto(q, ("127.0.0.1", port))
            udp_resp = DNSRecord.parse(udp.recv(4096))
        assert udp_resp.header.rcode == RCODE.NXDOMAIN

        # TCP query (2-byte length prefix)
        with socket.create_connection(("127.0.0.1", port), timeout=2.0) as tcp:
            tcp.sendall(struct.pack("!H", len(q)) + q)
            len_bytes = tcp.recv(2)
            msg_len = struct.unpack("!H", len_bytes)[0]
            tcp_resp = DNSRecord.parse(tcp.recv(msg_len))
        assert tcp_resp.header.rcode == RCODE.NXDOMAIN
    finally:
        proxy.stop()


def test_windows_hosts_sync_and_pipe_notifications(tmp_path):
    hosts_file = tmp_path / "hosts"
    hosts_file.write_text("127.0.0.1 localhost\n# user entry\n", encoding="utf-8")

    ok = sync_windows_hosts_blocklist(
        ["badsite.com", "allowed.com", "sub.allowed.com"],
        ["allowed.com"],
        hosts_path=str(hosts_file),
        flush=False,
    )
    assert ok is True
    content = hosts_file.read_text(encoding="utf-8")
    assert "127.0.0.1 localhost" in content
    assert HOSTS_START_MARKER in content and HOSTS_END_MARKER in content
    assert "0.0.0.0 badsite.com" in content
    assert ":: www.badsite.com" in content
    assert "allowed.com" not in content

    assert clear_windows_hosts_blocklist(hosts_path=str(hosts_file), flush=False) is True
    cleaned = hosts_file.read_text(encoding="utf-8")
    assert "127.0.0.1 localhost" in cleaned
    assert HOSTS_START_MARKER not in cleaned
    assert "badsite.com" not in cleaned

    # Kiểm tra PipeBridge đẩy thông báo domain bị chặn cho Tray UI
    bridge = PipeBridge()
    bridge.notify_blocked_domain("badsite.com", "inappropriate")
    import json
    reply = json.loads(bridge.handle_request(b"{}").decode("utf-8"))
    assert reply["notifications"] == [{"domain": "badsite.com", "reason": "inappropriate"}]
    reply2 = json.loads(bridge.handle_request(b"{}").decode("utf-8"))
    assert "notifications" not in reply2
