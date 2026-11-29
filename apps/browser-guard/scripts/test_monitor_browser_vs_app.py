import sys, types
sys.path.insert(0, "agent"); sys.path.insert(0, "proxy/gateway_proxy_parts")
import extract_office_backend as eob
import guard_platform as gp
gp.is_desktop_monitor_active = lambda d="": True   # sticky ON for every domain
eob.is_desktop_monitor_active = lambda d="": True
eob._process_name_for_local_port = lambda port: ""   # lsof miss
eob._process_name_for_local_port_mac = lambda port: ""
CH = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
SF = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
DESK = "Mozilla/5.0 (Macintosh) AppleWebKit/537.36 (KHTML, like Gecko) ChatGPT/1.2 Electron/30.0 Chrome/124.0 Safari/537.36"
def run(ua, dom="chatgpt.com"):
    eob._client_ua_tls.ua = ua; eob._client_ua_tls.peer_ip = "127.0.0.1"; eob._client_ua_tls.port = 50001
    eob._client_ua_tls.force_monitor = ""
    return eob.classify_client_monitor(dom)
ok = True
for name, ua, want in [("Chrome tab (sticky on)", CH, "browser"), ("Safari tab (sticky on)", SF, "browser"), ("ChatGPT desktop app", DESK, "app")]:
    got = run(ua); ok &= got == want
    print(("PASS" if got == want else "FAIL"), name, "->", got)
print("ALL OK" if ok else "SOME FAILED")
