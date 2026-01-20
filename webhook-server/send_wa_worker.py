import os
import requests
import json
import sys
import codecs
from datetime import datetime, timedelta

# Paksa output terminal ke UTF-8 agar log tidak pecah saat menampilkan emoji
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout = codecs.getwriter("utf-8")(sys.stdout.detach())
    except Exception:
        pass

def load_env_manual(path="/home/noc/.env"):
    """Membaca konfigurasi dari file .env secara manual dengan encoding UTF-8."""
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                for line in f:
                    if line.strip() and not line.strip().startswith('#'):
                        parts = line.strip().split('=', 1)
                        if len(parts) == 2:
                            key, val = parts[0], parts[1]
                            val = val.strip('"').strip("'")
                            if key not in os.environ:
                                os.environ[key] = val
        except Exception as e:
            print(f"[ENV WARN] Gagal baca {path}: {e}")

# Inisialisasi Environment
load_env_manual()

API_KEY = os.environ.get("STARSENDER_API_KEY", "")
URL_SEND = os.environ.get("WA_URL_SEND", "https://api.starsender.online/api/send/grup")
TARGET_GROUP_ID = os.environ.get("WA_TARGET_GROUP_ID", "")

# --- KONSTANTA EMOJI (UTF-8 SAFE LITERALS) ---
ICON_ALERT  = "\U0001F6A8"  # ??
ICON_WARN   = "\u26A0\uFE0F"  # ??
ICON_BUILD  = "\U0001F3E2"  # ??
ICON_INFO   = "\u2139\uFE0F"  # ??
ICON_CLOCK  = "\u23F0"      # ?
ICON_EARTH  = "\U0001F30D"  # ??
ICON_DOWN   = "\U0001F4C9"  # ??
ICON_CHECK  = "\u2705"      # ?
ICON_GREEN  = "\U0001F7E2"  # ??
ICON_DEAD   = "\U0001F480"  # ??
ICON_IP     = "\U0001F310"  # ??

def get_time_info():
    """Helper untuk mendapatkan waktu WIB dan UTC untuk template lokal."""
    utc_now = datetime.utcnow()
    wib_now = utc_now + timedelta(hours=7)
    return {
        "utc": utc_now.strftime("%Y-%m-%d %H:%M:%S UTC"),
        "wib": wib_now.strftime("%Y-%m-%d %H:%M:%S WIB")
    }

def send_message(pesan: str) -> bool:
    """Inti pengiriman pesan ke API StarSender."""
    if not API_KEY or not TARGET_GROUP_ID:
        print("[SKIP] WA not configured. Check your .env file.")
        return False

    headers = {
        "Authorization": API_KEY, 
        "Content-Type": "application/json"
    }
    
    payload = {
        "messageType": "text", 
        "to": TARGET_GROUP_ID, 
        "body": pesan
    }

    try:
        response = requests.post(URL_SEND, headers=headers, json=payload, timeout=15)
        if response.status_code == 200:
            print("[SUCCESS] WA Terkirim.")
            return True
        else:
            print(f"[FAIL] Gagal. HTTP Code: {response.status_code} - {response.text}")
            return False
    except Exception as e:
        print(f"[ERROR] Koneksi StarSender error: {e}")
        return False

def kirim_alert_tunggal(asn, info_text, remote_ip="Unknown"):
    """
    Mengirim alert tunggal untuk BGP Down/Up/Recovery.
    Updated: Sekarang menyertakan Remote IP lawan secara eksplisit.
    """
    waktu = get_time_info()
    pesan = f"""{ICON_ALERT} *NETWORK ALERT* {ICON_ALERT}

{ICON_WARN} *BGP STATUS CHANGE*
------------------
{ICON_BUILD} Target ASN : *{asn}*
{ICON_IP} Remote IP  : *{remote_ip}*
{ICON_INFO} {info_text}
{ICON_CLOCK} Time (WIB) : {waktu['wib']}
{ICON_EARTH} Time (UTC) : {waktu['utc']}
------------------
_Automated Message by WebHook Gateway._"""
    
    print(f"[*] Mengirim Alert untuk AS{asn} ({remote_ip})...")
    send_message(pesan)

def kirim_critical_alert(msg):
    """PASSTHROUGH MODE untuk pesan sistem kritis."""
    print("[*] Mengirim Critical System Alert...")
    send_message(msg)

def kirim_laporan_flapping(json_data):
    """Mengolah data flapping untuk laporan 3 jam sekali."""
    try: 
        items = json.loads(json_data)
    except Exception: 
        items = []
    
    wib_now = (datetime.utcnow() + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M WIB")

    if not items:
        pesan = (f"{ICON_CHECK} *PERIODIC REPORT (3H)*\n\n"
                 f"{ICON_GREEN} *NETWORK STABLE*\n"
                 f"------------------\n"
                 f"Tidak ada aktivitas flapping yang terdeteksi dalam 3 jam terakhir.\n"
                 f"------------------\n"
                 f"{ICON_CLOCK} Time: {wib_now}\n"
                 f"_Automated Message by WebHook Gateway._")
        send_message(pesan)
        return

    stats = {}
    for item in items:
        asn = item.get('asn')
        if asn:
            stats[asn] = stats.get(asn, 0) + 1

    sorted_stats = sorted(stats.items(), key=lambda x: x[1], reverse=True)
    
    pesan = f"{ICON_WARN} *FLAPPING SUMMARY (3H)*\n\nBerikut daftar peer yang tidak stabil:\n------------------\n"
    for asn, count in sorted_stats[:10]:
        pesan += f"{ICON_DOWN} *AS{asn}*: {count}x Flaps\n"
    
    if len(sorted_stats) > 10:
        pesan += f"... dan {len(sorted_stats)-10} peer lainnya.\n"
        
    pesan += f"------------------\n{ICON_CLOCK} Time: {wib_now}\n_Segera cek dashboard._"
    send_message(pesan)

# --- ENTRY POINT ---
if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python3 send_wa_worker.py <ASN/BATCH/SYSTEM> <DATA> [MODE] [REMOTE_IP]")
        sys.exit(1)

    target = sys.argv[1] # ASN atau Label SYSTEM/BATCH
    data = sys.argv[2]   # Pesan atau JSON Data
    mode = sys.argv[3] if len(sys.argv) > 3 else "single"
    
    # Menangkap argumen ke-5 (indeks 4) untuk Remote IP dari monitor-service
    remote_ip = sys.argv[4] if len(sys.argv) > 4 else "Unknown"

    if mode == "report_flapping":
        kirim_laporan_flapping(data)
    elif mode == "critical_alert":
        kirim_critical_alert(data)
    else:
        # Default Alert BGP Individual
        kirim_alert_tunggal(target, data, remote_ip)