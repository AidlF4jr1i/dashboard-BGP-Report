import time
import json
import requests
import psycopg2
import os
import subprocess
import sys
import signal
from datetime import datetime, timedelta

# --- CONFIG DB LOCAL ---
DB_LOCAL = {
    "host": "127.0.0.1", 
    "port": "5432", 
    "database": "noc_dashboard", 
    "user": "noc", 
    "password": "admin1234"
}

# --- CONFIG DB REMOTE (OpenBMP) ---
DB_CONFIG_REMOTE = {
    "host": "10.160.222.189", 
    "port": "5432", 
    "database": "openbmp", 
    "user": "openbmp", 
    "password": "openbmp"
}

# --- CONFIG WEBHOOK & PATHS ---
WEBHOOK_URL = "http://localhost:9000/hooks/bgp-notification"
PRIVATE_EMAIL_FILE = "/home/noc/shared-data/email_peer_private.json"
WA_WORKER_PATH = "/home/noc/webhook-server/send_wa_worker.py"
FORCE_EMAIL_REDIRECT = "ajiaidil6@gmail.com" 

# --- MANUAL MAPPING (Whitelist IP) ---
MANUAL_IXP_MAPPING = {
    "218.100.36.204": "OpenIXP / NiCE",
    "10.100.100.65": "Private PNI (Abhinawa)",
    "185.230.223.51": "Route Collector (BGP.Tools)",
    "160.25.222.23": "Internal Backbone",
    "160.25.222.3": "Internal Backbone",
    "103.134.185.20": "Private Interconnection (HSP)",
    "2404:2f80:10::89": "Private Interconnection (HSP)",
    "36.37.107.181": "Private Interconnection (LA)",
    "2400:8000:2600::4d": "Private Interconnection (LA)"
}

# --- SLA TIMERS (DETIK) ---
THRESHOLD_PHASE_1 = 2400     # 40 Menit (Untuk Hard Down)
T_PHASE_2         = 604800   # 7 Hari (Interval dari Phase 1)
T_PHASE_3         = 1209600  # 14 Hari (Interval dari Phase 2, Total 21 Hari)

# --- RETRY CONFIG ---
RETRY_STAGES = [0, 300, 900, 2700]

# ============================================================
# 1. FUNGSI PROTEKSI & SINYAL
# ============================================================
def handle_exit_signal(sig, frame):
    """Menangani penghentian service secara graceful."""
    print(f"\n[SHUTDOWN] Sinyal {sig} diterima. Menghentikan SLA Manager...")
    sys.exit(0)

def trigger_wa_critical(body_msg):
    """Mengirim pesan sistem kritis ke WhatsApp."""
    # \u26A0\uFE0F = ??
    full_msg = f"\u26A0\uFE0F *SLA MANAGER ALERT*\n\n{body_msg}"
    try:
        subprocess.run(["python3", WA_WORKER_PATH, "SYSTEM", full_msg, "critical_alert"], check=False)
    except Exception as e:
        print(f"[WA FAIL] {e}")

def trigger_wa_incident(asn, status_text, remote_ip):
    """Kirim notifikasi insiden spesifik sesi ke WhatsApp."""
    try:
        # Menjamin remote_ip dikirim agar tidak muncul 'Unknown' di WA
        subprocess.run(["python3", WA_WORKER_PATH, str(asn), status_text, "single", str(remote_ip)], check=False)
    except Exception as e:
        print(f"[WA-INCIDENT-ERROR] Gagal trigger WA untuk AS{asn}: {e}")

# ============================================================
# 2. DATA ENRICHMENT (SMART SESSION DETECTION)
# ============================================================
def get_peer_detail(asn, remote_ip):
    """
    V10.1: Ambil data dari Local Inventory dengan Proteksi WA Alert.
    """
    detail = {"local": "Unknown", "remote": remote_ip, "ixp": "Unknown", "org": "Partner", "ver": "IPv4"}
    
    try:
        with psycopg2.connect(**DB_LOCAL) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT local_ip, org_name, ixp_name 
                    FROM peer_inventory 
                    WHERE asn = %s AND remote_ip = %s 
                    LIMIT 1
                """, (asn, remote_ip))
                row = cur.fetchone()
                
                if row:
                    detail["local"] = row[0]
                    detail["org"] = row[1]
                    detail["ixp"] = row[2]
                    detail["ver"] = "IPv6" if ":" in str(remote_ip) else "IPv4"
                else:
                    # Tetap beri tahu jika data master kosong (penting untuk debug)
                    print(f"[WARN] AS{asn} ({remote_ip}) MISSING IN LOCAL INVENTORY")
                    
    except Exception as e:
        # Jika DB Lokal Error (misal: Service Postgres mati)
        error_msg = f"SLA Manager gagal akses DB Lokal: {e}"
        print(f"[CRITICAL] {error_msg}")
        trigger_wa_critical(error_msg) # Mempertahankan fitur notifikasi lama
        
    return detail
# ============================================================
# 3. NOTIFIKASI & SLA ENGINE (ENHANCED FOR FLAPPING)
# ============================================================
def trigger_alert(asn, remote_ip, phase, event_type="down"):
    """
    Mengirim data insiden ke Webhook Email dan WhatsApp dengan status dinamis.
    Mendukung event_type: 'down' (Hard Down) atau 'flapping' (Instability).
    """
    detail = get_peer_detail(asn, remote_ip)
    
    email_map = {}
    if os.path.exists(PRIVATE_EMAIL_FILE):
        try:
            with open(PRIVATE_EMAIL_FILE, 'r', encoding='utf-8') as f:
                email_map = json.load(f)
        except Exception:
            pass
    
    target_email = email_map.get(str(asn), "")
    final_target = FORCE_EMAIL_REDIRECT if FORCE_EMAIL_REDIRECT else (target_email if target_email else "MANUAL_ACTION")

    # Penentuan Label Status Berdasarkan Phase dan Tipe Kejadian
    if event_type == "flapping":
        phase_labels = {
            1: "INSTABILITY (10x Flaps Detected)",
            2: "INSTABILITY (Persistent > 7 Days)",
            3: "INSTABILITY (Persistent > 21 Days)"
        }
    else:
        phase_labels = {
            1: "CRITICAL (> 40 Minutes Down)",
            2: "CRITICAL (> 7 Days Down)",
            3: "CRITICAL (> 21 Days Down)"
        }
        
    status_label = phase_labels.get(phase, f"CRITICAL ({event_type.upper()} Phase {phase})")

    print(f"[SLA ACTION] {event_type.upper()} Phase {phase} Triggered -> AS{asn} ({remote_ip}) -> {status_label}")
    
    # 1. Trigger WhatsApp Alert
    # \u2139\uFE0F = ??
    wa_status_text = f"\u2139\uFE0F Status: *{status_label}*"
    trigger_wa_incident(asn, wa_status_text, remote_ip)

    # 2. Trigger Email Webhook
    payload = {
        "asn": asn, 
        "count": phase, 
        "email_target": final_target,
        "details_json": json.dumps([detail]), 
        "event_type": event_type
    }
    
    try:
        r = requests.post(WEBHOOK_URL, json=payload, timeout=10)
        return r.status_code == 200
    except Exception as e:
        print(f"[WEBHOOK ERROR] {e}")
        return False

def check_sla():
    """Fungsi Inti: Mengecek pelanggaran SLA per sesi IP untuk Hard Down & Flapping."""
    now = datetime.utcnow()
    try:
        with psycopg2.connect(**DB_LOCAL) as conn:
            with conn.cursor() as cur:
                # Query diperluas: Ambil yang Hard Down ATAU yang Flapping
                cur.execute("""
                    SELECT 
                        asn, 
                        remote_ip, 
                        down_event_start, 
                        alert_phase, 
                        last_email_sent, 
                        is_flapping, 
                        flap_alert_phase, 
                        flapping_start
                    FROM monitoring_state 
                    WHERE (current_state = 'down' OR is_flapping = TRUE)
                      AND reply_received = FALSE
                      AND is_whitelisted = FALSE
                """)
                rows = cur.fetchall()
                
                for row in rows:
                    asn, ip, d_start, d_phase, last_email, is_flap, f_phase, f_start = row
                    
                    # --- LOGIKA 1: FLAPPING ALERT (DETEKSI 10X FLAPS) ---
                    if is_flap:
                        # Phase 1: Segera kirim saat terdeteksi 10x (flap_alert_phase 0 -> 1)
                        if f_phase == 0:
                            if trigger_alert(asn, ip, 1, event_type="flapping"):
                                cur.execute("""
                                    UPDATE monitoring_state 
                                    SET flap_alert_phase = 1, last_email_sent = %s 
                                    WHERE asn = %s AND remote_ip = %s
                                """, (now, asn, ip))
                        
                        # Phase 2: Jika flapping persisten selama 7 hari sejak email terakhir
                        elif f_phase == 1 and last_email:
                            if (now - last_email).total_seconds() >= T_PHASE_2:
                                if trigger_alert(asn, ip, 2, event_type="flapping"):
                                    cur.execute("""
                                        UPDATE monitoring_state 
                                        SET flap_alert_phase = 2, last_email_sent = %s 
                                        WHERE asn = %s AND remote_ip = %s
                                    """, (now, asn, ip))

                        # Phase 3: Jika flapping persisten selama 14 hari lagi (Total 21 hari)
                        elif f_phase == 2 and last_email:
                            if (now - last_email).total_seconds() >= T_PHASE_3:
                                if trigger_alert(asn, ip, 3, event_type="flapping"):
                                    cur.execute("""
                                        UPDATE monitoring_state 
                                        SET flap_alert_phase = 3, last_email_sent = %s 
                                        WHERE asn = %s AND remote_ip = %s
                                    """, (now, asn, ip))

                    # --- LOGIKA 2: HARD DOWN ALERT (PENANGANAN SESI MATI) ---
                    elif d_start:
                        duration_sec = (now - d_start).total_seconds()
                        
                        # PHASE 1: Sesi mati >= 40 Menit
                        if d_phase == 0 and duration_sec >= THRESHOLD_PHASE_1:
                            if trigger_alert(asn, ip, 1, event_type="down"):
                                cur.execute("""
                                    UPDATE monitoring_state 
                                    SET alert_phase = 1, last_email_sent = %s 
                                    WHERE asn = %s AND remote_ip = %s
                                """, (now, asn, ip))
                                
                        # PHASE 2: Mati 7 Hari sejak Email Terakhir
                        elif d_phase == 1 and last_email:
                            if (now - last_email).total_seconds() >= T_PHASE_2:
                                if trigger_alert(asn, ip, 2, event_type="down"):
                                    cur.execute("""
                                        UPDATE monitoring_state 
                                        SET alert_phase = 2, last_email_sent = %s 
                                        WHERE asn = %s AND remote_ip = %s
                                    """, (now, asn, ip))
                                    
                        # PHASE 3: Mati 14 Hari sejak Email Phase 2 (Total ~21 Hari)
                        elif d_phase == 2 and last_email:
                            if (now - last_email).total_seconds() >= T_PHASE_3:
                                if trigger_alert(asn, ip, 3, event_type="down"):
                                    cur.execute("""
                                        UPDATE monitoring_state 
                                        SET alert_phase = 3, last_email_sent = %s 
                                        WHERE asn = %s AND remote_ip = %s
                                    """, (now, asn, ip))
                
                conn.commit()

    except Exception as e:
        print(f"[SLA LOOP ERROR] {e}")

# ============================================================
# 4. MAIN RUNNER
# ============================================================
def run():
    signal.signal(signal.SIGINT, handle_exit_signal)
    signal.signal(signal.SIGTERM, handle_exit_signal)
    
    # \u23f0 = ?
    print("--- SLA & EMAIL MANAGER V10.0 (DOWN & FLAPPING SLA ACTIVE) RUNNING ---")
    while True:
        try:
            check_sla()
            # Interval pengecekan setiap 30 detik
            time.sleep(30)
        except Exception as e:
            print(f"[MAIN ERROR] {e}")
            time.sleep(10)

if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    run()