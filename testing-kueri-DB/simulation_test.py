# -*- coding: utf-8 -*-

import time
import json
import os
import psycopg2
import shutil
import subprocess
import sys
import random
import requests
from datetime import datetime, timedelta

# ============================================================
# CONFIG & CONSTANTS (Synchronized with app.py V3.4)
# ============================================================

DUMMY_PEERS = [
    {"asn": 999001, "name": "SIM_PEER_ALPHA"},
    {"asn": 999002, "name": "SIM_PEER_BRAVO"},
    {"asn": 999003, "name": "SIM_PEER_CHARLIE"},
    {"asn": 999004, "name": "SIM_PEER_DELTA"},
    {"asn": 999005, "name": "SIM_PEER_ECHO"},
]

DB_LOCAL = {
    "host": "127.0.0.1", 
    "port": "5432", 
    "database": "noc_dashboard", 
    "user": "noc", 
    "password": "admin1234"
}

# Paths & Simulation Controls
LIVE_STATUS_FILE = "/home/noc/shared-data/live_status.json"
LIVE_STATUS_BACKUP = "/home/noc/shared-data/live_status.json.bak"
SIM_STEP_FILE = "/tmp/sim_step_trigger.txt"
SIM_FLAG_FILE = "/tmp/sim_active.txt"
WA_WORKER_PATH = "/home/noc/webhook-server/send_wa_worker.py"

# WebSocket Bridge Config
INTERNAL_BRIDGE_URL = "http://127.0.0.1:8080/api/internal/push-update"
INTERNAL_BRIDGE_KEY = "TELEMEDIA_NOC_BRIDGE_2025"

# Colors for Console
GREEN, YELLOW, RED, CYAN, MAGENTA, RESET = "\033[92m", "\033[93m", "\033[91m", "\033[96m", "\033[95m", "\033[0m"

INTERACTIVE = True

# ============================================================
# HELPER FUNCTIONS & WS EMITTER
# ============================================================

def broadcast_sim(event_type, data):
    """Mengirim event simulasi secara real-time ke Dashboard via Bridge."""
    headers = {
        "X-Internal-Key": INTERNAL_BRIDGE_KEY,
        "Content-Type": "application/json"
    }
    payload = {
        "event": event_type,
        "data": data
    }
    try:
        requests.post(INTERNAL_BRIDGE_URL, json=payload, headers=headers, timeout=2)
    except:
        pass

def db_exec(query, params=()):
    try:
        conn = psycopg2.connect(**DB_LOCAL)
        with conn:
            with conn.cursor() as cur:
                cur.execute(query, params)
        conn.close()
    except Exception as e:
        print(f"{RED}[DB ERROR] {e}{RESET}")

def db_exec_many(query, rows):
    if not rows:
        return
    try:
        conn = psycopg2.connect(**DB_LOCAL)
        with conn:
            with conn.cursor() as cur:
                cur.executemany(query, rows)
        conn.close()
    except Exception as e:
        print(f"{RED}[DB ERROR MANY] {e}{RESET}")

def wait_user(step_label):
    """
    Mekanisme Interaktif (Checkpoint 2):
    Menunggu sampai file trigger dibuat oleh tombol 'Next Step' di dashboard.
    """
    broadcast_sim('sim_step_update', {'label': step_label})
    
    if not INTERACTIVE:
        print(f"{YELLOW}>>> {step_label} (Auto-mode 5s)...{RESET}")
        time.sleep(5)
        return

    print(f"\n{MAGENTA}[PAUSE] Dashboard: {step_label}{RESET}")
    print(f"{CYAN}Menunggu klik 'Next Step' dari Web Dashboard...{RESET}")
    
    while True:
        if os.path.exists(SIM_STEP_FILE):
            try:
                os.remove(SIM_STEP_FILE)
            except:
                pass
            print(f"{GREEN}>>> Trigger diterima! Lanjut ke tahap berikutnya.{RESET}")
            break
        
        # Cek jika simulasi dihentikan paksa (Flag dihapus)
        if not os.path.exists(SIM_FLAG_FILE):
            print(f"{RED}>>> Simulasi dihentikan oleh user. Teardown...{RESET}")
            teardown()
            sys.exit(0)
            
        time.sleep(0.5)

# ============================================================
# DATA POPULATION LOGIC
# ============================================================

def populate_report_dummy():
    """Checkpoint 4: Mengisi data untuk demo Yearly Report."""
    print(f"{GREEN}[STEP] Mengisi Data Laporan Tahunan (999xxx range)...{RESET}")
    now = datetime.utcnow()
    
    # 1. Recovery Logs (MTTR Records)
    rows_rec = [
        (999001, "SIM_ALPHA", now - timedelta(hours=2), now - timedelta(hours=1, minutes=58), 2),
        (999002, "SIM_BRAVO", now - timedelta(days=2), now - timedelta(days=1, hours=20), 240),
        (999003, "SIM_CHARLIE", now - timedelta(hours=5), now - timedelta(hours=4), 60)
    ]
    db_exec_many("""
        INSERT INTO recovery_logs (asn, peer_name, down_start, up_time, duration_minutes)
        VALUES (%s, %s, %s, %s, %s)
    """, rows_rec)

    # 2. Flapping Logs
    rows_flap = []
    for i in range(20):
        rows_flap.append((999004, 10)) # AS999004 sering kedip
    db_exec_many("INSERT INTO flapping_logs (asn, gap_seconds) VALUES (%s, %s)", rows_flap)

def populate_hunter_test():
    """Menambahkan data untuk uji coba Peering Discovery."""
    now = datetime.utcnow()
    rows = []
    for i in range(1, 51):
        rows.append((999500 + i, f"STRESS_TEST_NET_{i}", "IXP-SIM", f"10.255.0.{i}", "IPv4", "10.255.0.254", "New", now))
    
    db_exec_many("""
        INSERT INTO peering_candidates (asn, name, ixp, ip_remote, ver, my_ip_interface, status, scan_date)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
    """, rows)

# ============================================================
# SYSTEM SETUP / TEARDOWN
# ============================================================

def setup():
    print(f"{YELLOW}[SETUP] Inisialisasi Lingkungan Simulasi...{RESET}")
    # Berhenti monitor asli
    subprocess.run(["sudo", "systemctl", "stop", "bgp-monitor.service"], check=False)
    
    # Backup JSON
    if os.path.exists(LIVE_STATUS_FILE):
        shutil.copy(LIVE_STATUS_FILE, LIVE_STATUS_BACKUP)
    
    # Bersihkan sisa simulasi lama
    cleanup_db()

def cleanup_db():
    db_exec("DELETE FROM monitoring_state WHERE asn >= 999000")
    db_exec("DELETE FROM recovery_logs WHERE asn >= 999000")
    db_exec("DELETE FROM email_logs WHERE asn >= 999000")
    db_exec("DELETE FROM peering_candidates WHERE asn >= 999000")
    db_exec("DELETE FROM sim_flapping_stats")

def teardown():
    print(f"\n{YELLOW}[TEARDOWN] Membersihkan Data & Restorasi Service...{RESET}")
    cleanup_db()
    
    if os.path.exists(LIVE_STATUS_BACKUP):
        shutil.move(LIVE_STATUS_BACKUP, LIVE_STATUS_FILE)
    
    if os.path.exists(SIM_FLAG_FILE):
        os.remove(SIM_FLAG_FILE)
    if os.path.exists(SIM_STEP_FILE):
        os.remove(SIM_STEP_FILE)
        
    subprocess.run(["sudo", "systemctl", "start", "bgp-monitor.service"], check=False)
    print(f"{GREEN}[SUCCESS] Sistem kembali ke Mode Produksi.{RESET}")

# ============================================================
# MAIN SCENARIO (7 STAGES)
# ============================================================

def run_simulation():
    setup()
    try:
        print(f"{GREEN}=== TELEMEDIA SIMULATION PROTOCOL V6.0 ACTIVE ==={RESET}")

        # --- STAGE 1: BASELINE ---
        wait_user("STAGE 1: Baseline Integrity (41 Peers Up)")
        db_exec_many("""
            INSERT INTO monitoring_state (asn, current_state, last_checked) 
            VALUES (%s, 'up', NOW())
        """, [(p["asn"],) for p in DUMMY_PEERS])
        
        # --- STAGE 2: INSTANT FLAPPING ---
        wait_user("STAGE 2: Rapid Flapping (WebSocket Alert)")
        # Tambah ke log
        db_exec("INSERT INTO flapping_logs (asn, gap_seconds) VALUES (999001, 5)")
        # Emit ke WS
        broadcast_sim('flapping_event', {'asn': 999001, 'gap': 5, 'time': datetime.now().strftime("%H:%M:%S")})

        # --- STAGE 3: MASS OUTAGE (PENDING -> HARD) ---
        wait_user("STAGE 3: Massive Outage (Vonis Phase 0)")
        now = datetime.utcnow()
        db_exec("UPDATE monitoring_state SET current_state = 'down', down_event_start = %s WHERE asn IN (999001, 999002)", (now,))
        broadcast_sim('bgp_down', {'asn': 999001, 'since': now.strftime("%H:%M")})
        broadcast_sim('bgp_down', {'asn': 999002, 'since': now.strftime("%H:%M")})

        # --- STAGE 4: INTERVENTION ---
        wait_user("STAGE 4: NOC Intervention (Muting Alert)")
        db_exec("UPDATE monitoring_state SET is_whitelisted = TRUE, whitelist_expiry = %s WHERE asn = 999001", (now + timedelta(days=7),))
        broadcast_sim('bgp_probation', {'asn': 999001, 'expiry': (now + timedelta(days=7)).strftime("%Y-%m-%d")})

        # --- STAGE 5: RECOVERY ---
        wait_user("STAGE 5: Link Recovery & Stabilization")
        db_exec("UPDATE monitoring_state SET current_state = 'up', down_event_start = NULL WHERE asn = 999002")
        broadcast_sim('bgp_recovery', {'asn': 999002})

        # --- STAGE 6: STRESS TEST HUNTER ---
        wait_user("STAGE 6: Hunter Discovery Stress Test")
        populate_hunter_test()

        # --- STAGE 7: FINAL REPORTING ---
        wait_user("STAGE 7: Yearly Report Generation (SIMULASI)")
        populate_report_dummy()
        print(f"{CYAN}>>> Menu 'Yearly Report (SIMULASI)' sekarang siap didownload.{RESET}")
        
        wait_user("FINISH: Press Next to Teardown and Exit")

    except KeyboardInterrupt:
        pass
    except Exception as e:
        print(f"{RED}[FATAL ERROR] {e}{RESET}")
    finally:
        teardown()

if __name__ == "__main__":
    if "--auto" in sys.argv:
        INTERACTIVE = False
    
    # Harus sudo karena systemctl stop/start
    if os.geteuid() != 0:
        print(f"{RED}Harus dijalankan dengan sudo!{RESET}")
        sys.exit(1)
        
    run_simulation()