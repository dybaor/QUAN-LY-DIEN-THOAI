"""
OGK Child Monitoring Agent — Windows Service (LocalSystem) & chế độ debug.

Lệnh:
  python main_service.py enroll <MÃ-8-KÝ-TỰ>   Ghép đôi máy với tài khoản phụ huynh
  python main_service.py status                Xem trạng thái ghép đôi
  python main_service.py debug                 Chạy trực tiếp trong phiên người dùng (kèm biểu tượng khay)
  python main_service.py tray                  Chỉ chạy biểu tượng khay hệ thống (phiên của trẻ)
  python main_service.py uninstall             Gỡ cài đặt (bắt buộc tài khoản phụ huynh)
  python main_service.py install|remove|start|stop   Quản lý Windows Service (cần quyền Administrator)

Agent ghi sự kiện, chặn tiến trình bị cấm và chuyển lệnh khóa khẩn cấp tới tiến trình khay.
Agent khóa phiên Windows của trẻ khi bắt đầu giờ nghỉ theo lịch tuần hoặc khi hết hạn mức và qua ân hạn.

Khi chạy dạng Service, giao diện khay hệ thống (`tray_ui.py`) trong phiên của trẻ là bắt buộc: nếu không thấy
giao diện quá 2 phút, Agent tự tạm dừng giám sát và báo cho phụ huynh (chống phần mềm theo dõi ẩn — F5-6).
"""

import os
import sys
import threading
import time
from uuid import uuid4

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)
DNS_PROXY_DIR = os.path.join(os.path.dirname(CURRENT_DIR), "dns_proxy")
if os.path.isdir(DNS_PROXY_DIR) and DNS_PROXY_DIR not in sys.path:
    sys.path.insert(0, DNS_PROXY_DIR)

import win32event
import win32service
import win32serviceutil

import activity_clock
import settings
from blocker import blocker
from enforcer import TimeEnforcer, is_paused
from local_cache import local_cache
from tracker import tracker
from ui_bridge import LocalBridge, PipeBridge, UIBridge
from ws_client import ws_client

try:
    from proxy_server import DNSProxyEngine, LocalDNSProxyServer
    from network_dns import (
        MAX_HOSTS_DOMAINS, clear_windows_hosts_blocklist, configure_browser_doh_policies,
        configure_dns_firewall_rules, configure_system_dns, ensure_system_dns, is_admin,
        reset_loopback_dns_leftovers, restore_system_dns, sync_windows_hosts_blocklist,
    )
    HAS_DNS_PROXY = True
except Exception:
    HAS_DNS_PROXY = False


class AgentEngine:
    def __init__(self, bridge: UIBridge):
        self.bridge = bridge
        self.enforcer = TimeEnforcer(blocker, local_cache.enqueue_event)
        self.monitoring = True
        self._tick = 0
        self._windows_retry_at = 0.0
        self._step_lock = threading.Lock()  # Lệnh WebSocket và vòng lặp chính không chạy chồng nhau
        self.dns_proxy = None
        self._manage_dns = False
        self._dns_retry_at = 0.0
        self._dns_managed = False
        self._dns_ipv6 = False
        self._dns_backup_path = os.path.join(settings.DATA_DIR, "original_dns.json")
        blocker.on_block = self._on_app_block
        self.bridge.on_time_request = self._on_tray_time_request
        self.bridge.on_chat_send = self._on_tray_chat_send
        ws_client.on_server_time = tracker.check_server_time
        for command in ("lock_window", "lock"):
            ws_client.on(command, self._on_lock)
        ws_client.on("lock_windows_session", self._on_windows_lock)
        for command in ("unlock_window", "unlock"):
            ws_client.on(command, self._on_unlock)
        for command in ("sync_policy", "extend_time", "time_deducted", "settings_updated"):
            ws_client.on(command, lambda data: ws_client.sync_policy())
        ws_client.on("policy_updated", self._on_policy_updated)
        ws_client.on("chat_message", self._on_chat_message)
        ws_client.on("purge_cache", self._on_purge)
        ws_client.on("device_removed", self._on_removed)

    def _on_dns_block(self, sld: str, reason: str):
        self.bridge.notify_blocked_domain(sld, reason)

    def _on_app_block(self, app_name: str, reason: str):
        self.bridge.notify_blocked_app(app_name, reason)

    def _on_tray_time_request(self, minutes: int, reason: str):
        ws_client.request_time(minutes, reason)

    def _on_tray_chat_send(self, payload: dict):
        if not isinstance(payload, dict):
            return
        text = str(payload.get("text") or "").strip()[:1000]
        if not text:
            return
        ws_client.send_message({
            "type": "chat_message",
            "message_id": str(payload.get("message_id") or "")[:64],
            "sender": "child",
            "text": text,
            "timestamp": str(payload.get("timestamp") or ""),
        })

    def _on_chat_message(self, data: dict):
        if not isinstance(data, dict):
            return
        text = str(data.get("text") or "").strip()[:1000]
        if not text:
            return
        self.bridge.notify_chat_message({
            "message_id": str(data.get("message_id") or "")[:64],
            "sender": str(data.get("sender") or "parent"),
            "text": text,
            "timestamp": str(data.get("timestamp") or ""),
        })

    def _on_policy_updated(self, data: dict):
        if isinstance(data, dict) and ("version" in data or "blocked_domains" in data or "category_blocked_domains" in data):
            self._apply_domain_policy(data)
        else:
            ws_client.sync_policy()

    def _apply_domain_policy(self, policy: dict):
        if not HAS_DNS_PROXY or not isinstance(policy, dict):
            return
        if self.dns_proxy:
            self.dns_proxy.update_policy(policy)
        if self._dns_managed:
            custom = [d.strip() for d in str(policy.get("blocked_domains") or "").replace("\n", ",").split(",") if d.strip()]
            cat_domains = [str(d).strip() for d in (policy.get("category_blocked_domains") or []) if str(d).strip()]
            allowed = [d.strip() for d in str(policy.get("allowed_domains") or "").replace("\n", ",").split(",") if d.strip()]
            # Ưu tiên danh sách phụ huynh nhập tay, sau đó tới category_blocked_domains trong ngưỡng an toàn cho hosts
            combined = custom + [d for d in cat_domains if d not in set(custom)]
            sync_windows_hosts_blocklist(combined, allowed, max_hosts_entries=MAX_HOSTS_DOMAINS)

    def _start_dns_protection(self):
        if not HAS_DNS_PROXY or not local_cache.is_enrolled:
            return
        try:
            engine = DNSProxyEngine(cache_path=local_cache.db_path, on_block=self._on_dns_block)
            proxy = LocalDNSProxyServer(host="127.0.0.1", port=53, engine=engine)
            proxy.start()
            self.dns_proxy = proxy
            print("[DNS_PROXY] Đã bật lọc tên miền cục bộ (127.0.0.1:53 UDP/TCP).")
        except OSError as exc:
            print(f"[DNS_PROXY] Không thể bind 127.0.0.1:53 ({exc}) — bỏ qua lớp DNS nội bộ.")
            return
        if is_admin():
            self._dns_ipv6 = bool(proxy.ipv6_bound)
            self._dns_managed = configure_system_dns(
                self._dns_backup_path,
                ipv6_dns_server="::1" if self._dns_ipv6 else None,
            )
            configure_browser_doh_policies(disable=True)
            configure_dns_firewall_rules(enable=True, allowed_executables=[sys.executable])
        policy = local_cache.get_policy()
        if policy:
            self._apply_domain_policy(policy)

    def _cleanup_stale_dns_protection(self):
        """Khôi phục DNS gốc & gỡ firewall/loopback DNS còn sót nếu máy tắt đột ngột ở phiên trẻ."""
        if not (self._manage_dns and HAS_DNS_PROXY):
            return
        has_backup = os.path.exists(self._dns_backup_path)
        reset_any = False
        if has_backup:
            configure_dns_firewall_rules(enable=False)
            clear_windows_hosts_blocklist()
            restore_system_dns(self._dns_backup_path)
            configure_browser_doh_policies(disable=False)
            reset_any = True
        if self.dns_proxy is None and reset_loopback_dns_leftovers():
            if not reset_any:
                configure_dns_firewall_rules(enable=False)
                clear_windows_hosts_blocklist()
                configure_browser_doh_policies(disable=False)

    def _stop_dns_protection(self):
        if self.dns_proxy:
            self.dns_proxy.stop()
            self.dns_proxy = None
        if self._dns_managed or (self._manage_dns and HAS_DNS_PROXY and os.path.exists(self._dns_backup_path)):
            configure_dns_firewall_rules(enable=False)
            clear_windows_hosts_blocklist()
            restore_system_dns(self._dns_backup_path)
            reset_loopback_dns_leftovers()
            configure_browser_doh_policies(disable=False)
            self._dns_managed = False
            self._dns_ipv6 = False
        elif self._manage_dns and HAS_DNS_PROXY:
            reset_loopback_dns_leftovers()

    # ---------- Lệnh từ phụ huynh ----------
    def _on_lock(self, data: dict):
        self.enforcer.manual_lock = data.get("reason") or "Lệnh từ phụ huynh"
        self.step()

    def _on_windows_lock(self, data: dict):
        command_id = data.get("id")
        if not command_id or not local_cache.is_enrolled:
            return
        status = self.bridge.lock_session(command_id)
        ws_client.send_message({"type": "windows_lock_result", "id": command_id, "status": status})

    def _on_unlock(self, data: dict):
        self.enforcer.manual_lock = None
        self.enforcer.reset()
        ws_client.sync_policy()

    def _on_purge(self, data: dict):
        ws_client.sync_policy()

    def _on_removed(self, data: dict):
        local_cache.clear_identity()
        print("[PAIRING] Máy đã được phụ huynh gỡ ghép đôi. OGK ngừng giám sát.")

    # ---------- Vòng lặp chính (mỗi giây) ----------
    def step(self):
        with self._step_lock:
            self._step()

    def _step(self):
        if not local_cache.is_enrolled:
            return
        ui_ok = self.bridge.present()
        if ui_ok != self.monitoring:
            self.monitoring = ui_ok
            ws_client.ui_present = ui_ok
            print("[ANTI-STALKERWARE] " + ("Giao diện khay đã hoạt động lại — tiếp tục giám sát." if ui_ok
                                          else "Không thấy giao diện khay hệ thống — tạm dừng giám sát."))
            threading.Thread(target=ws_client.send_heartbeat, daemon=True).start()
        if not ui_ok or not self.bridge.is_child_active_session():
            if self._manage_dns and (
                self.dns_proxy is not None
                or self._dns_managed
                or (HAS_DNS_PROXY and os.path.exists(self._dns_backup_path))
            ):
                self._stop_dns_protection()
            elif self._manage_dns and HAS_DNS_PROXY and self._tick == 20 and self.dns_proxy is None:
                # Chờ các card mạng/VPN ảo (như Radmin VPN) khởi tạo trễ sau khi boot Windows
                self._cleanup_stale_dns_protection()
            tracker.tick(None)
            return
        if (self._manage_dns and HAS_DNS_PROXY and local_cache.is_enrolled
                and self.dns_proxy is None and time.monotonic() >= self._dns_retry_at):
            self._start_dns_protection()
            if self.dns_proxy is None:
                self._dns_retry_at = time.monotonic() + 30.0
        policy = local_cache.get_policy()
        paused = is_paused(policy or {})
        state = self.bridge.state()
        tracker.check_clock_tamper()
        tracker.tick(state, counting=not paused)
        now = activity_clock.now()
        used_seconds = local_cache.get_today_usage_seconds(now.date())
        evaluated_at = time.monotonic()
        raw_offline = local_cache.offline_days()
        self.enforcer.offline_days = float(raw_offline) if isinstance(raw_offline, (int, float)) else 0.0
        status = self.enforcer.evaluate(policy, used_seconds, now)
        status["server_online"] = bool(ws_client.is_online)
        self.bridge.publish_status(status)
        should_lock = status.get("schedule_lock") or status.get("quota_lock")
        if not should_lock or (state and state.get("locked") is True):
            self._windows_retry_at = 0.0
        elif settings.LOCK_WINDOWS_USER and state and state.get("locked") is False:
            now = time.monotonic()
            if now >= self._windows_retry_at:
                slot_left = status.get("schedule_slot_left")
                # Lệnh theo lịch chỉ có hiệu lực trong khung hiện tại. Khung kế tiếp được đánh giá lại.
                valid_until = evaluated_at + slot_left if slot_left is not None and not status.get("quota_lock") else None
                self.bridge.lock_session(f"time-limit-{uuid4().hex}", valid_until=valid_until)
                # Lấy lại trạng thái phiên trước khi thử tiếp, kể cả khi Windows chưa gửi xác nhận.
                self._windows_retry_at = now + 3
        if self._tick % 2 == 0:
            blocker.check_and_enforce(policy)  # Chặn ứng dụng vẫn áp dụng khi tạm nghỉ giới hạn thời gian
        if HAS_DNS_PROXY and self._dns_managed and self._tick % 60 == 30:
            ensure_system_dns(self._dns_backup_path, ipv6_dns_server="::1" if self._dns_ipv6 else None)

    def run(self, stop_requested):
        self._manage_dns = True
        self._cleanup_stale_dns_protection()
        ws_client.start()
        threading.Thread(target=ws_client.send_heartbeat, daemon=True).start()
        last_heartbeat = time.monotonic()
        try:
            while not stop_requested():
                try:
                    self.step()
                    if time.monotonic() - last_heartbeat >= settings.HEARTBEAT_INTERVAL_SEC:
                        last_heartbeat = time.monotonic()
                        threading.Thread(target=ws_client.send_heartbeat, daemon=True).start()
                except Exception as exc:
                    print(f"[LỖI AGENT ENGINE]: {exc}")
                self._tick += 1
                time.sleep(1)
        finally:
            tracker.finalize_current_app()
            ws_client.stop()
            self._stop_dns_protection()


class OGKChildAgentService(win32serviceutil.ServiceFramework):
    _svc_name_ = "OGKChildAgent"
    _svc_display_name_ = "OGK Child Monitoring Agent"
    _svc_description_ = "Quản lý thời gian sử dụng và bảo vệ an toàn thiết bị cho trẻ em (luôn hiển thị biểu tượng khay)."

    def __init__(self, args=None):
        try:
            win32serviceutil.ServiceFramework.__init__(self, args or [self._svc_name_])
        except Exception:
            pass  # Cho phép khởi tạo ngoài Service Control Manager (kiểm thử / debug)
        self.stop_event = win32event.CreateEvent(None, 0, 0, None)
        self.is_running = True

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        self.is_running = False
        win32event.SetEvent(self.stop_event)

    def SvcShutdown(self):
        self.SvcStop()

    def SvcDoRun(self):
        bridge = PipeBridge()
        bridge.start()
        AgentEngine(bridge).run(lambda: not self.is_running)
        bridge.stop()


def run_debug():
    from tray_ui import TrayApp

    print("=" * 65)
    print("  OGK-AGENT: CHẾ ĐỘ CHẠY TRỰC TIẾP (DEBUG) — Ctrl + C để dừng")
    print("=" * 65)
    if not local_cache.is_enrolled:
        print("[!] Máy chưa ghép đôi. Chạy: python main_service.py enroll <MÃ> (mã tạo trên dashboard phụ huynh).")
    engine = AgentEngine(LocalBridge(TrayApp().start_in_thread(with_hud=True)))
    try:
        engine.run(lambda: False)
    except KeyboardInterrupt:
        print("\n[*] Đã dừng Agent.")


def main(argv):
    command = argv[1].lower() if len(argv) > 1 else ""
    if command in ("debug", "--debug", "-d", "run"):
        run_debug()
    elif command == "enroll":
        from enrollment import enroll
        if len(argv) < 3:
            sys.exit("Cách dùng: python main_service.py enroll <MÃ-8-KÝ-TỰ>")
        data = enroll(argv[2])
        print(f"[OK] Đã ghép đôi với hồ sơ trẻ '{data.get('child_name') or data['child_id']}'. Device ID: {data['device_id']}")
    elif command == "tray":
        from tray_ui import main as tray_main
        tray_main()
    elif command == "uninstall":
        from uninstall_agent import run as uninstall_run
        sys.exit(uninstall_run())
    elif command == "status":
        print(f"Máy chủ: {settings.SERVER_URL}")
        print(f"Đã ghép đôi: {'có' if local_cache.is_enrolled else 'chưa'} — device_id={local_cache.device_id}, "
              f"child_id={local_cache.child_id}")
    elif not command:
        import servicemanager
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(OGKChildAgentService)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        win32serviceutil.HandleCommandLine(OGKChildAgentService)


if __name__ == "__main__":
    try:
        main(sys.argv)
    except SystemExit:
        raise
    except Exception as top_err:
        import datetime
        import traceback
        log_dir = os.path.join(settings.DATA_DIR, "logs")
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "agent_error.log"), "a", encoding="utf-8") as handle:
            handle.write(f"[{datetime.datetime.now().isoformat()}] {top_err}\n{traceback.format_exc()}\n")
        raise
