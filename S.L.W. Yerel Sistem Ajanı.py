# S.L.W. MK-IV Yerel Sistem Ajanı
# Kurulum: pip install flask flask-cors psutil
# Çalıştırma: python server.py
import os
import platform
import subprocess
import threading
import time
import ctypes
import psutil
from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

last_net = psutil.net_io_counters()
last_time = time.time()


def is_admin():
    """Uygulamanın yönetici yetkisiyle çalışıp çalışmadığını kontrol eder."""
    try:
        if platform.system().lower() == "windows":
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        return os.geteuid() == 0
    except Exception:
        return False


def get_net_speed_mbps():
    """Aktif ağ bağdaştırıcısının gerçek bağlantı hızını (Mbps) okur."""
    try:
        stats = psutil.net_if_stats()
        speeds = [s.speed for s in stats.values() if s.isup and s.speed and s.speed > 0]
        if speeds:
            return max(speeds)
    except Exception:
        pass
    return 100


def get_gpu_info():
    """Önce NVIDIA (nvidia-smi), olmazsa Windows Get-Counter ile tüm GPU'lardan gerçek kullanım okur."""
    # 1) NVIDIA GPU (nvidia-smi)
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,temperature.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        ).decode().strip()
        if out:
            line = out.splitlines()[0]
            parts = [x.strip() for x in line.split(",")]
            name = parts[0]
            util, temp, used, total = [float(x) for x in parts[1:5]]
            return {
                "gpu_name": name,
                "gpu": util,
                "gpu_temp": temp,
                "vram_used_gb": round(used / 1024, 1),
                "vram_total_gb": round(total / 1024, 1),
            }
    except Exception:
        pass

    # 2) AMD / Intel / Genel Windows GPU (Görev Yöneticisi ile aynı sayaç)
    if platform.system().lower() == "windows":
        try:
            ps_cmd = (
                "(Get-Counter '\\GPU Engine(*engtype_3D)\\Utilization Percentage' "
                "-ErrorAction SilentlyContinue).CounterSamples | "
                "Measure-Object -Property CookedValue -Sum | "
                "Select-Object -ExpandProperty Sum"
            )
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                stderr=subprocess.DEVNULL,
                timeout=3.0,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
            ).decode(errors="ignore").strip()
            if out:
                util = min(100.0, max(0.0, float(out.replace(",", "."))))
                return {
                    "gpu_name": "GPU (3D)",
                    "gpu": round(util, 1),
                    "gpu_temp": None,
                    "vram_used_gb": 0,
                    "vram_total_gb": 0,
                }
        except Exception:
            pass

    return {"gpu_name": "", "gpu": 0, "gpu_temp": None, "vram_used_gb": 0, "vram_total_gb": 0}


_gpu_cache = {"gpu_name": "", "gpu": 0, "gpu_temp": None, "vram_used_gb": 0, "vram_total_gb": 0}


def _gpu_poll_loop():
    """GPU bilgisini arka planda okuyarak /api/status isteğinin yavaşlamasını önler."""
    global _gpu_cache
    while True:
        try:
            _gpu_cache = get_gpu_info()
        except Exception:
            pass
        time.sleep(1.5)


@app.route("/api/status", methods=["GET"])
def api_status():
    global last_net, last_time
    now = time.time()
    dt = max(0.1, now - last_time)
    net = psutil.net_io_counters()

    rx_kbps = ((net.bytes_recv - last_net.bytes_recv) * 8) / (dt * 1000)
    tx_kbps = ((net.bytes_sent - last_net.bytes_sent) * 8) / (dt * 1000)
    last_net, last_time = net, now

    vm = psutil.virtual_memory()
    freq = psutil.cpu_freq()

    return jsonify(
        {
            "is_admin": is_admin(),
            "cpu": psutil.cpu_percent(interval=None),
            "cpu_ghz": round(freq.current / 1000, 2) if freq else None,
            "cpu_temp": None,
            "ram": vm.percent,
            "ram_used_gb": round(vm.used / (1024**3), 1),
            "ram_total_gb": round(vm.total / (1024**3), 1),
            "net_rx_kbps": max(0.0, round(rx_kbps, 1)),
            "net_tx_kbps": max(0.0, round(tx_kbps, 1)),
            "net_speed_mbps": get_net_speed_mbps(),
            **_gpu_cache,
        }
    )


@app.route("/api/vpn/ping", methods=["POST"])
def api_vpn_ping():
    data = request.get_json(silent=True) or {}
    profile = data.get("profile", "")
    host = "185.192.44.10" if "TR" in profile else "45.148.120.72"
    param = "-n" if platform.system().lower() == "windows" else "-c"
    try:
        out = subprocess.check_output(
            ["ping", param, "1", host],
            stderr=subprocess.STDOUT,
            timeout=2.5,
        ).decode(errors="ignore")
        for token in out.split():
            if "time=" in token.lower():
                ms = token.split("=")[1].lower().replace("ms", "").replace("<", "")
                return jsonify({"ok": True, "ms": float(ms)})
    except Exception:
        pass
    return jsonify({"ok": False, "ms": None})


@app.route("/api/vpn/<action>", methods=["POST"])
def api_vpn_action(action):
    data = request.get_json(silent=True) or {}
    profile = data.get("profile", "")

    if action == "splitwire_start":
        # Windows'ta yaygın SplitWire-Turkey kurulum yollarını kontrol et
        candidates = [
            os.path.expandvars(r"%LOCALAPPDATA%\SplitWire-Turkey\SplitWire-Turkey.exe"),
            os.path.expandvars(r"%PROGRAMFILES%\SplitWire-Turkey\SplitWire-Turkey.exe"),
            os.path.expandvars(r"%PROGRAMFILES(X86)%\SplitWire-Turkey\SplitWire-Turkey.exe"),
            "SplitWire-Turkey.exe",
        ]
        for exe in candidates:
            try:
                if exe == "SplitWire-Turkey.exe" or os.path.exists(exe):
                    subprocess.Popen([exe], shell=False)
                    return jsonify({"ok": True, "action": action, "launched": exe})
            except Exception as e:
                last_err = str(e)
        return jsonify({
            "ok": False,
            "action": action,
            "error": "SplitWire-Turkey.exe bulunamadı. Yolunu server.py içinde belirtebilirsin."
        }), 404

    if action == "splitwire_stop":
        try:
            if platform.system().lower() == "windows":
                subprocess.run(
                    ["taskkill", "/IM", "SplitWire-Turkey.exe", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            return jsonify({"ok": True, "action": action})
        except Exception as e:
            return jsonify({"ok": False, "action": action, "error": str(e)}), 500

    return jsonify({"ok": True, "action": action, "profile": profile})


@app.route("/api/fivem/launch", methods=["POST"])
def api_fivem_launch():
    """Windows'ta FiveM uygulamasını yerel olarak başlatır."""
    try:
        if platform.system().lower() == "windows":
            os.startfile("fivem://")
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/fivem/connect", methods=["POST"])
def api_fivem_connect():
    """Belirtilen FiveM sunucusuna doğrudan bağlanır."""
    data = request.get_json(silent=True) or {}
    target = str(data.get("target", "")).strip()
    if not target:
        return jsonify({"ok": False, "error": "Sunucu adresi boş"}), 400
    url = target if target.startswith("fivem://") else f"fivem://connect/{target}"
    try:
        if platform.system().lower() == "windows":
            os.startfile(url)
        return jsonify({"ok": True, "url": url})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/boost/pc", methods=["POST"])
def api_boost_pc():
    """Temp/Prefetch temizliği, DNS sıfırlama ve Yüksek Performans güç planını uygular."""
    if platform.system().lower() != "windows":
        return jsonify({"ok": False, "error": "Sadece Windows desteklenir"}), 400
    try:
        cmds = (
            'del /s /f /q "%temp%\\*.*" >nul 2>&1 & '
            'del /s /f /q "C:\\Windows\\Temp\\*.*" >nul 2>&1 & '
            'del /s /f /q "C:\\Windows\\Prefetch\\*.*" >nul 2>&1 & '
            'ipconfig /flushdns >nul 2>&1 & '
            'powercfg -setactive 8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c >nul 2>&1'
        )
        subprocess.Popen(["cmd", "/c", cmds], creationflags=0x08000000)
        return jsonify({"ok": True, "msg": "PC hızlandırma ve temizlik başlatıldı"})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/boost/fivem", methods=["POST"])
def api_boost_fivem():
    """FiveM cache temizliği, DNS sıfırlama ve Yüksek Performans güç planını uygular."""
    if platform.system().lower() != "windows":
        return jsonify({"ok": False, "error": "Sadece Windows desteklenir"}), 400
    try:
        cmds = (
            'del /s /f /q "%temp%\\*.*" >nul 2>&1 & '
            'ipconfig /flushdns >nul 2>&1 & '
            'powercfg -setactive 8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c >nul 2>&1 & '
            'rd /s /q "%localappdata%\\FiveM\\FiveM.app\\data\\cache" >nul 2>&1'
        )
        subprocess.Popen(["cmd", "/c", cmds], creationflags=0x08000000)
        return jsonify({"ok": True, "msg": "FiveM cache temizliği ve FPS Boost başlatıldı"})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/", methods=["GET"])
def serve_panel():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    if os.path.exists(os.path.join(base_dir, "index.html")):
        return send_from_directory(base_dir, "index.html")
    # index.html yoksa klasördeki ilk .html dosyasını otomatik aç
    for f in os.listdir(base_dir):
        if f.lower().endswith(".html"):
            return send_from_directory(base_dir, f)
    return "Klasorde .html dosyasi bulunamadi! index.html dosyasini ayni klasore koy.", 404


def run_server():
    app.run(host="127.0.0.1", port=8000, debug=False, use_reloader=False)


if __name__ == "__main__":
    print("S.L.W. MK-IV Masaüstü Uygulaması başlatılıyor: http://127.0.0.1:8000")
    threading.Thread(target=_gpu_poll_loop, daemon=True).start()
    t = threading.Thread(target=run_server, daemon=True)
    t.start()
    time.sleep(0.8)
    try:
        import webview
        webview.create_window(
            "S.L.W. MK-IV — Sistem Kontrol Paneli",
            "http://127.0.0.1:8000",
            width=1200,
            height=780,
            min_size=(900, 600),
            background_color="#070b12",
        )
        webview.start()
    except ImportError:
        print("pywebview yüklü değil! Kurmak için: pip install pywebview")
        print("Şimdilik sunucu aktif: http://127.0.0.1:8000")
        t.join()