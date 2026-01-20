import time
import json
import requests
import os
import psycopg2
import subprocess
import sys
import signal
import tempfile
from datetime import datetime, timedelta

# --- KONFIGURASI DATABASE REMOTE (READ-ONLY) ---
DB_CONFIG = {
    "host": "10.160.222.189", 
    "port": "5432",
    "database": "openbmp", 
    "user": "openbmp", 
    "password": "openbmp"
}

# --- KONFIGURASI DATABASE LOKAL (READ-WRITE) ---
DB_LOCAL = {
    "host": "127.0.0.1", 
    "port": "5432", 
    "database": "noc_dashboard", 
    "user": "noc", 
    "password": "admin1234"
}

# --- KONFIGURASI SYSTEM & WEBSOCKET BRIDGE ---
INTERVAL_DETIK = 10
FORCE_EMAIL_REDIRECT = "ajiaidil6@gmail.com"
LOCK_FILE = "/tmp/bgp_monitor_v93.pid"
START_TIME = datetime.utcnow()

# WebSocket Internal Bridge Config
INTERNAL_BRIDGE_URL = "http://127.0.0.1:8080/api/internal/push-update"
INTERNAL_BRIDGE_KEY = "TELEMEDIA_NOC_BRIDGE_2025"

# --- PATHS ---
WEBHOOK_URL = "http://localhost:9000/hooks/bgp-notification"
STATE_FILE = "/home/noc/shared-data/monitor_state.json"
MANUAL_HANDLING_FILE = "/home/noc/shared-data/manual_handling.json"
LIVE_STATUS_FILE = "/home/noc/shared-data/live_status.json"
PRIVATE_EMAIL_FILE = "/home/noc/shared-data/email_peer_private.json"
WA_WORKER_PATH = "/home/noc/webhook-server/send_wa_worker.py"

# --- TIME-BASED LOGIC CONFIG ---
HOLD_TIME_DOWN = 300       
HOLD_TIME_RECOVERY = 300   
FLAP_INTERVAL_GAP = 600      # UPDATE: Menjadi 10 Menit sesuai permintaan
FLAP_ALERT_THRESHOLD = 10  
WA_REPORT_INTERVAL = 10800 
SAFETY_SYNC_INTERVAL = 1800 
DB_STABILIZATION_HOLD = 300 
WHITELIST_DAYS = 7         

RETRY_STAGES = [0, 900, 1800]

# ============================================================
# 1. FUNGSI PROTEKSI, SINYAL & MANAJEMEN PID
# ============================================================
def remove_pid_lock():
    if os.path.exists(LOCK_FILE):
        try:
            os.remove(LOCK_FILE)
            print(f"[INFO] PID lock file {LOCK_FILE} dibersihkan.")
        except Exception:
            pass

def handle_exit_signal(sig, frame):
    """Menangani penghentian service secara graceful."""
    print(f"\n[SHUTDOWN] Sinyal {sig} diterima. Membersihkan sistem...")
    remove_pid_lock()
    sys.exit(0)

def check_pid_lock():
    """Mencegah dua instance berjalan bersamaan."""
    if os.path.exists(LOCK_FILE):
        try:
            with open(LOCK_FILE, 'r') as f:
                content = f.read().strip()
                if content:
                    old_pid = int(content)
                    os.kill(old_pid, 0)
                    print(f"[FATAL] Service sudah berjalan di PID {old_pid}. Exit.")
                    sys.exit(1)
        except (OSError, ValueError):
            if os.path.exists(LOCK_FILE):
                os.remove(LOCK_FILE)
    
    try:
        with open(LOCK_FILE, 'w') as f:
            f.write(str(os.getpid()))
    except Exception:
        pass

# ============================================================
# 2. FUNGSI MANAJEMEN FILE (ATOMIC & ROBUST)
# ============================================================
def load_json(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (json.JSONDecodeError, Exception) as e:
        print(f"[WARN] Gagal membaca {path} (mungkin korup): {e}")
        return {}

def save_json(path, data):
    dir_name = os.path.dirname(path)
    try:
        with tempfile.NamedTemporaryFile('w', dir=dir_name, delete=False, encoding='utf-8') as tf:
            json.dump(data, tf, indent=4)
            temp_name = tf.name
        os.replace(temp_name, path)
    except Exception as e:
        print(f"[ERROR] Gagal menyimpan file {path} secara atomik: {e}")

def load_state():
    default_state = {
        "last_db_timestamp": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S.%f"),
        "history_alert": {}, "pending_down": {}, "pending_recovery": {},
        "last_event_time": {}, "flap_counters": {}, "flapping_buffer": [],
        "last_wa_report": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        "last_successful_sync": "Never", "needs_reactive_sync": False
    }
    state = load_json(STATE_FILE)
    for key, val in default_state.items():
        if key not in state:
            state[key] = val
    return state

def save_live_status(state):
    """
    Checkpoint V9.7: Menambahkan last_seen_iso untuk akurasi sortir mesin di dashboard.
    """
    manual = load_json(MANUAL_HANDLING_FILE)
    uptime = datetime.utcnow() - START_TIME
    
    persistent_flaps = []
    try:
        with psycopg2.connect(**DB_LOCAL) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT 
                        asn, 
                        remote_ip,
                        COUNT(*), 
                        MIN(event_time) AT TIME ZONE 'UTC', 
                        MAX(event_time) AT TIME ZONE 'UTC'
                    FROM flapping_logs
                    WHERE event_time > NOW() - INTERVAL '24 HOURS'
                    GROUP BY asn, remote_ip
                    ORDER BY MAX(event_time) DESC
                """)
                rows = cur.fetchall()
                for r in rows:
                    persistent_flaps.append({
                        "asn": r[0],
                        "remote_ip": r[1],
                        "count": r[2],
                        "first_seen": r[3].strftime("%H:%M:%S UTC") if r[3] else "-",
                        "last_seen": r[4].strftime("%H:%M:%S UTC") if r[4] else "-",
                        "last_seen_iso": r[4].strftime("%Y-%m-%dT%H:%M:%SZ") if r[4] else ""
                    })
    except Exception as e:
        print(f"[SQL LIVE STATUS ERROR] Gagal tarik data flapping: {e}")

    data = {
        "system_vitality": {
            "uptime_seconds": int(uptime.total_seconds()),
            "start_time_utc": START_TIME.strftime("%Y-%m-%d %H:%M:%S"),
            "last_sync_success": state.get("last_successful_sync"),
            "pid": os.getpid()
        },
        "summary": {
            "down_timers": len(state.get("pending_down", {})),
            "recovery_timers": len(state.get("pending_recovery", {})),
            "hard_down_active": len(state.get("history_alert", {})),
            "flapping_buffered": len(persistent_flaps)
        },
        "history_down": state.get("history_alert", {}),
        "pending_recovery": state.get("pending_recovery", {}),
        "flapping_buffer": persistent_flaps,
        "manual_handled": manual,
        "last_update": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    }
    save_json(LIVE_STATUS_FILE, data)

# ============================================================
# 3. FUNGSI HELPER & NOTIFIKASI
# ============================================================
def get_dual_timestamp():
    """Menghasilkan string waktu dalam WIB dan UTC dengan literal Unicode."""
    utc_now = datetime.utcnow()
    wib_now = utc_now + timedelta(hours=7)
    # \u23f0 = ?, \U0001F30D = ??
    return (f"\u23f0 Time: {wib_now.strftime('%Y-%m-%d %H:%M:%S')} WIB\n"
            f"\U0001F30D Time: {utc_now.strftime('%Y-%m-%d %H:%M:%S')} UTC")

def trigger_wa_critical(body_msg, is_fatal=False):
    # \U0001F480 = ??, \u26A0\uFE0F = ??
    emoji = "\U0001F480" if is_fatal else "\u26A0\uFE0F"
    header = "*SYSTEM FATAL ERROR*" if is_fatal else "*SYSTEM CRITICAL ALERT*"
    full_msg = (f"{emoji} {header} {emoji}\n\n{body_msg}\n\n"
                f"------------------\n{get_dual_timestamp()}\n------------------\n"
                f"_Automated System Monitor_")
    try:
        subprocess.run(["python3", WA_WORKER_PATH, "SYSTEM", full_msg, "critical_alert"], check=False)
    except Exception:
        pass

def broadcast_to_dashboard(event_type, data):
    """Event Emitter WebSocket via Internal Bridge."""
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
    except Exception as e:
        print(f"[WS-BRIDGE-ERROR] Gagal kirim {event_type} ke dashboard: {e}")

def trigger_wa_incident(asn, status_text, remote_ip="Unknown"):
    """Format pemanggilan argumen: [ASN] [STATUS] [MODE] [REMOTE_IP]"""
    try:
        subprocess.run(["python3", WA_WORKER_PATH, str(asn), status_text, "single", remote_ip], check=False)
    except Exception as e:
        print(f"[WA-INCIDENT-ERROR] Gagal trigger worker untuk AS{asn}: {e}")

def trigger_wa_report(json_data):
    try:
        subprocess.run(["python3", WA_WORKER_PATH, "BATCH", json_data, "report_flapping"], check=False)
    except Exception:
        pass

# ============================================================
# 4. LOGIKA SINKRONISASI INVENTORI & WHITELIST
# ============================================================
def sync_inventory_from_remote():
    """
    V10.2: Sinkronisasi Master Inventory & Monitoring State.
    Fitur: 
    1. Sanitisasi IP (Strip Slash).
    2. Intelligent IXP Mapping (Mencegah Overwrite 'Unknown' dari Remote).
    """
    print("[SYNC] Updating Master Inventory from OpenBMP (Sanitizing & Mapping)...")
    try:
        # 1. Tarik Data Lengkap dari Remote
        with psycopg2.connect(**DB_CONFIG) as conn_r:
            with conn_r.cursor() as cur_r:
                cur_r.execute("""
                    SELECT DISTINCT 
                        p.peer_as, 
                        p.peer_addr, 
                        p.local_ip, 
                        COALESCE(ia.as_name, ia.org_name, 'Partner'),
                        COALESCE(x.ix_name, 'Unknown IXP'),
                        p.state
                    FROM bgp_peers p
                    LEFT JOIN info_asn ia ON p.peer_as = ia.asn
                    LEFT JOIN pdb_exchange_peers x ON (
                        (p.isipv4 = true AND p.peer_addr <<= x.ix_prefix_v4) OR 
                        (p.isipv4 = false AND p.peer_addr <<= x.ix_prefix_v6)
                    )
                    WHERE p.local_asn = 153087 AND p.peer_as <> 153087
                """)
                remote_data = cur_r.fetchall()

        if remote_data:
            # 2. Update Database Lokal dengan Logika Proteksi
            with psycopg2.connect(**DB_LOCAL) as conn_l:
                with conn_l.cursor() as cur_l:
                    for row in remote_data:
                        asn_v, rem_raw, loc_raw, org_v, ixp_remote, st_v = row
                        
                        # --- LOGIKA A: SANITISASI IP ---
                        rem_v = str(rem_raw).split('/')[0]
                        loc_v = str(loc_raw).split('/')[0] if loc_raw else "Unknown"
                        
                        # --- LOGIKA B: INTELLIGENT IXP MAPPING ---
                        # Jika remote bilang 'Unknown', kita gunakan database internal kita sendiri
                        final_ixp = ixp_remote
                        if ixp_remote == 'Unknown IXP':
                            if rem_v.startswith("218.100.36.") or loc_v == "218.100.36.204":
                                final_ixp = 'OpenIXP / NiCE'
                            elif rem_v.startswith("103.16.102.") or rem_v.startswith("103.16.103."):
                                final_ixp = 'SGIX: Peering LAN'
                            elif rem_v.startswith("2001:7fa:f::"):
                                final_ixp = 'OpenIXP / NiCE'

                        # Simpan ke Master Inventory (peer_inventory)
                        cur_l.execute("""
                            INSERT INTO peer_inventory (asn, remote_ip, local_ip, org_name, ixp_name)
                            VALUES (%s, %s, %s, %s, %s)
                            ON CONFLICT (asn, remote_ip) DO UPDATE 
                            SET local_ip = EXCLUDED.local_ip, 
                                org_name = EXCLUDED.org_name, 
                                ixp_name = EXCLUDED.ixp_name,
                                last_updated = NOW()
                        """, (asn_v, rem_v, loc_v, org_v, final_ixp))

                        # Pastikan entry ada di monitoring_state
                        cur_l.execute("""
                            INSERT INTO monitoring_state (asn, remote_ip, current_state, last_checked)
                            VALUES (%s, %s, %s, NOW())
                            ON CONFLICT (asn, remote_ip) DO UPDATE 
                            SET last_checked = EXCLUDED.last_checked
                        """, (asn_v, rem_v, st_v))
                    
                    conn_l.commit()
            print(f"[SYNC] SUCCESS. {len(remote_data)} sanitized & mapped peers cached.")
    except Exception as e:
        print(f"[SYNC ERROR] Gagal sinkronisasi master inventory: {e}")

def save_flap_to_sql(asn, ip, gap_seconds):
    """Mencatat kejadian flapping ke database lokal per sesi IP."""
    try:
        with psycopg2.connect(**DB_LOCAL) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO flapping_logs (asn, remote_ip, gap_seconds)
                    VALUES (%s, %s, %s)
                """, (int(asn), str(ip), int(gap_seconds)))
            conn.commit()
    except Exception as e:
        print(f"[SQL ERROR] Gagal simpan log flapping AS{asn} ({ip}): {e}")

# --- UPDATE: FUNGSI HANDLER THRESHOLD FLAPPING ---
def handle_flapping_threshold(asn, ip, current_count):
    if current_count >= 10: # Threshold 10x
        try:
            with psycopg2.connect(**DB_LOCAL) as conn:
                with conn.cursor() as cur:
                    # Cek apakah sebelumnya sudah ditandai flapping
                    cur.execute("SELECT is_flapping FROM monitoring_state WHERE asn=%s AND remote_ip=%s", (asn, ip))
                    row = cur.fetchone()
                    
                    if row and not row[0]: # Jika baru pertama kali mencapai 10x
                        cur.execute("""
                            UPDATE monitoring_state 
                            SET is_flapping = TRUE, 
                                flap_count = %s,
                                flapping_start = NOW(),
                                flap_alert_phase = 0 
                            WHERE asn = %s AND remote_ip = %s
                        """, (current_count, asn, ip))
                        conn.commit()
                        print(f"[ALERT] AS{asn} ({ip}) marked as FLAPPING SLA CANDIDATE (Count: {current_count})")
        except Exception as e:
            print(f"[DB ERR FLAP THRESHOLD] {e}")

def handle_recovery_probation(asn, ip):
    """Integrasi Whitelist 7 Hari dengan Sinkronisasi Metadata SQL per Sesi."""
    manual_data = load_json(MANUAL_HANDLING_FILE)
    sid = f"{asn}|{ip}"
    if sid not in manual_data:
        return

    try:
        with psycopg2.connect(**DB_LOCAL) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT reply_received FROM monitoring_state WHERE asn = %s AND remote_ip = %s", (asn, ip))
                row = cur.fetchone()
                has_replied = row[0] if row else False
                
                if has_replied:
                    expiry_dt = datetime.utcnow() + timedelta(days=WHITELIST_DAYS)
                    manual_data[sid].update({
                        "status": "whitelisted",
                        "expiry_utc": expiry_dt.strftime("%Y-%m-%d %H:%M:%S")
                    })
                    cur.execute("""
                        UPDATE monitoring_state 
                        SET is_whitelisted = TRUE, whitelist_expiry = %s, reply_received = FALSE 
                        WHERE asn = %s AND remote_ip = %s
                    """, (expiry_dt, asn, ip))
                    print(f"[WHITELIST] {sid} entered probation until {expiry_dt}")
                    
                    broadcast_to_dashboard('bgp_probation', {
                        "asn": asn, 
                        "remote_ip": ip,
                        "expiry": expiry_dt.strftime("%Y-%m-%d %H:%M")
                    })
                else:
                    if sid in manual_data:
                        del manual_data[sid]
                    cur.execute("UPDATE monitoring_state SET is_whitelisted = FALSE, whitelist_expiry = NULL WHERE asn = %s AND remote_ip = %s", (asn, ip))
                    print(f"[CLEANUP] {sid} recovered without NOC reply.")
        
        save_json(MANUAL_HANDLING_FILE, manual_data)
    except Exception as e:
        print(f"[PROBATION ERROR] {e}")

def archive_and_cleanup_orphans(manual_data):
    if not manual_data:
        return {}
    cleaned_manual = manual_data.copy()
    now_utc = datetime.utcnow()

    try:
        with psycopg2.connect(**DB_CONFIG) as conn_r:
            with psycopg2.connect(**DB_LOCAL) as conn_l:
                with conn_r.cursor() as cur_r:
                    with conn_l.cursor() as cur_l:
                        for sid, info in manual_data.items():
                            parts = sid.split('|')
                            if len(parts) < 2: 
                                continue
                            asn_str, ip_str = parts[0], parts[1]

                            if info.get("status") == "whitelisted":
                                expiry_str = info.get("expiry_utc")
                                if expiry_str:
                                    expiry_dt = datetime.strptime(expiry_str, "%Y-%m-%d %H:%M:%S")
                                    if now_utc > expiry_dt:
                                        cur_l.execute("UPDATE monitoring_state SET is_whitelisted = FALSE, whitelist_expiry = NULL WHERE asn = %s AND remote_ip = %s", (asn_str, ip_str))
                                        broadcast_to_dashboard('bgp_probation_end', {"asn": asn_str, "remote_ip": ip_str})
                                        if sid in cleaned_manual:
                                            del cleaned_manual[sid]
                                        continue

                            cur_r.execute("SELECT peer_as FROM bgp_peers WHERE peer_as = %s AND peer_addr = %s LIMIT 1", (asn_str, ip_str))
                            if not cur_r.fetchone():
                                cur_l.execute("""
                                    INSERT INTO archived_manual_logs 
                                    (asn, peer_name, org_name, peer_ip, ixp_name, mute_reason, muted_at, handled_by, final_status, source_sync)
                                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                                """, (asn_str, info.get('name', 'Unknown'), 'Partner', ip_str, 'Unknown', 
                                      info.get('reason', 'N/A'), info.get('timestamp'), 'SYSTEM_V9.7', 'REMOVED_FROM_ROUTER', 'auto_safety_sync'))
                                if sid in cleaned_manual:
                                    del cleaned_manual[sid]
    except Exception as e:
        print(f"[ARCHIVE ERROR] {e}")
    return cleaned_manual

def reconcile_missed_recovery(state):
    print("[SYNC] Verifying session snapshots...")
    try:
        sync_inventory_from_remote()
        with psycopg2.connect(**DB_LOCAL) as conn_l:
            with conn_l.cursor() as cur_l:
                cur_l.execute("UPDATE monitoring_state SET last_checked = NOW()")
                cur_l.execute("SELECT asn, remote_ip FROM monitoring_state WHERE current_state = 'down'")
                local_down_sessions = cur_l.fetchall()
        
        manual_handling = load_json(MANUAL_HANDLING_FILE)
        new_manual = archive_and_cleanup_orphans(manual_handling)
        save_json(MANUAL_HANDLING_FILE, new_manual)

        if local_down_sessions:
            with psycopg2.connect(**DB_CONFIG) as conn_r:
                with conn_r.cursor() as cur_r:
                    for asn, ip in local_down_sessions:
                        cur_r.execute("SELECT state FROM bgp_peers WHERE peer_as = %s AND peer_addr = %s AND state = 'up'", (asn, ip))
                        if cur_r.fetchone():
                            sid = f"{asn}|{ip}"
                            if sid in state['pending_down']:
                                del state['pending_down'][sid]
                                broadcast_to_dashboard('bgp_cancel_down', {"asn": asn, "remote_ip": ip})
                                print(f"[SYNC-CANCEL] AS{asn} ({ip}) was pending down but found UP. Canceled.")

                            if sid not in state['pending_recovery']:
                                state['pending_recovery'][sid] = {
                                    "start_time": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                                    "asn": asn,
                                    "remote_ip": ip
                                }
                                if sid in state['history_alert']:
                                    del state['history_alert'][sid]
                                print(f"[SYNC-QUEUED] Session {sid} moved to Recovery Queue.")
        
        state['last_successful_sync'] = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    except Exception as e:
        print(f"[SYNC ERROR] {e}")
    return state

# ============================================================
# 5. SINKRONISASI SQL & DATA INCREMENTAL
# ============================================================
def sync_to_sql(asn, ip, state_val):
    try:
        with psycopg2.connect(**DB_LOCAL) as conn:
            with conn.cursor() as cursor:
                now = datetime.utcnow()
                cursor.execute("SELECT current_state FROM monitoring_state WHERE asn = %s AND remote_ip = %s", (asn, ip))
                row = cursor.fetchone()
                if not row:
                    cursor.execute("INSERT INTO monitoring_state (asn, remote_ip, current_state, down_event_start, last_checked) VALUES (%s, %s, %s, %s, %s)", 
                                   (asn, ip, state_val, now if state_val == 'down' else None, now))
                else:
                    if row[0] != state_val:
                        if state_val == 'down':
                            cursor.execute("UPDATE monitoring_state SET current_state = 'down', down_event_start = %s, last_checked = %s WHERE asn = %s AND remote_ip = %s", (now, now, asn, ip))
                        else:
                            cursor.execute("SELECT down_event_start FROM monitoring_state WHERE asn = %s AND remote_ip = %s", (asn, ip))
                            res = cursor.fetchone()
                            if res and res[0]:
                                dur = int((now - res[0]).total_seconds() / 60)
                                cursor.execute("INSERT INTO recovery_logs (asn, remote_ip, peer_name, down_start, up_time, duration_minutes) VALUES (%s,%s,%s,%s,%s,%s)", 
                                               (asn, ip, f"AS{asn}", res[0], now, dur))
                            
                            # UPDATE: Saat UP, reset juga semua flag flapping
                            cursor.execute("""
                                UPDATE monitoring_state 
                                SET current_state = 'up', 
                                    down_event_start = NULL, 
                                    alert_phase = 0, 
                                    last_checked = %s,
                                    is_flapping = FALSE,
                                    flap_count = 0,
                                    flap_alert_phase = 0,
                                    flapping_start = NULL
                                WHERE asn = %s AND remote_ip = %s
                            """, (now, asn, ip))
                    else:
                        cursor.execute("UPDATE monitoring_state SET last_checked = %s WHERE asn = %s AND remote_ip = %s", (now, asn, ip))
                conn.commit()
    except Exception as e:
        print(f"[SQL SYNC ERROR] {e}")

def get_incremental_data_detailed(last_ts, retry_count=0):
    data_events = []
    try:
        with psycopg2.connect(**DB_CONFIG) as conn:
            with conn.cursor() as cursor:
                query = """
                SELECT DISTINCT
                    p.peer_as, p.peer_addr, l.timestamp, l.state,
                    COALESCE(ia.as_name, ia.org_name, 'Partner')
                FROM 
                    peer_event_log l
                JOIN 
                    bgp_peers p ON l.peer_hash_id = p.hash_id
                LEFT JOIN
                    info_asn ia ON p.peer_as = ia.asn
                WHERE l.state IN ('down', 'up') AND l.timestamp > %s
                ORDER BY l.timestamp ASC LIMIT 1000
                """
                cursor.execute(query, (last_ts,))
                rows = cursor.fetchall()
                new_ts = last_ts
                for row in rows:
                    asn, ip, ts, status, org = str(row[0]), str(row[1]), row[2].strftime("%Y-%m-%d %H:%M:%S.%f"), row[3], row[4]
                    new_ts = ts
                    data_events.append({"asn": asn, "remote_ip": ip, "state": status, "timestamp": ts, "org": org})
                return data_events, new_ts, True, retry_count 
    except psycopg2.OperationalError:
        if retry_count < len(RETRY_STAGES):
            wait = RETRY_STAGES[retry_count]
            time.sleep(wait)
            return get_incremental_data_detailed(last_ts, retry_count + 1)
        else:
            remove_pid_lock()
            sys.exit(1)
    except Exception as e:
        print(f"[MAIN DB ERROR] {e}")
        return [], last_ts, False, 0

# ============================================================
# 6. MAIN LOOP (ENGINE V9.8 - FLAPPING SLA SUPPORT)
# ============================================================
def run_monitor():
    check_pid_lock()
    signal.signal(signal.SIGINT, handle_exit_signal)
    signal.signal(signal.SIGTERM, handle_exit_signal)
    sync_inventory_from_remote()
    
    print(f"--- MONITORING V9.8 (FLAPPING SLA TRIGGER ACTIVE) ---")
    state = load_state()
    last_safety_sync = datetime.utcnow()

    try:
        while True:
            now_utc = datetime.utcnow()
            if (now_utc - last_safety_sync).total_seconds() >= SAFETY_SYNC_INTERVAL:
                state = reconcile_missed_recovery(state)
                last_safety_sync = now_utc

            new_events, latest_ts, success, retries = get_incremental_data_detailed(state['last_db_timestamp'])
            if not success:
                state['needs_reactive_sync'] = True
                time.sleep(INTERVAL_DETIK)
                continue

            if state.get('needs_reactive_sync') and retries > 0:
                trigger_wa_critical("\u2705 *DATABASE CONNECTION RESTORED*\nMenunggu stabilisasi 5 menit.")
                time.sleep(DB_STABILIZATION_HOLD)
                state = reconcile_missed_recovery(state)
                state['needs_reactive_sync'] = False

            state['last_db_timestamp'] = latest_ts

            for event in new_events:
                asn, ip, evt_state, evt_ts = event['asn'], event['remote_ip'], event['state'], event['timestamp']
                sid = f"{asn}|{ip}"
                
                try:
                    evt_dt = datetime.strptime(evt_ts, "%Y-%m-%d %H:%M:%S.%f")
                except Exception:
                    evt_dt = now_utc
                
                last_ts_str = state['last_event_time'].get(sid)
                is_flap = False
                gap = (evt_dt - datetime.strptime(last_ts_str, "%Y-%m-%d %H:%M:%S.%f")).total_seconds() if last_ts_str else 999

                manual = load_json(MANUAL_HANDLING_FILE)
                if sid in manual:
                    state['last_event_time'][sid] = evt_ts
                    continue

                if evt_state == 'down':
                    if sid in state['pending_recovery']:
                        del state['pending_recovery'][sid]
                    
                    if gap < FLAP_INTERVAL_GAP:
                        is_flap = True
                        save_flap_to_sql(asn, ip, gap)
                        
                        # --- UPDATE: HITUNG TOTAL FLAP DAN TRIGGER SLA ---
                        try:
                            with psycopg2.connect(**DB_LOCAL) as conn_count:
                                with conn_count.cursor() as cur_count:
                                    cur_count.execute("""
                                        SELECT COUNT(*) FROM flapping_logs 
                                        WHERE asn = %s AND remote_ip = %s 
                                          AND event_time > NOW() - INTERVAL '24 HOURS'
                                    """, (int(asn), ip))
                                    res_count = cur_count.fetchone()
                                    current_count = res_count[0] if res_count else 0
                                    handle_flapping_threshold(asn, ip, current_count)
                        except Exception as e_count:
                            print(f"[COUNT ERR] {e_count}")

                        broadcast_to_dashboard('flapping_event', {
                            "asn": asn, 
                            "remote_ip": ip, 
                            "gap": int(gap), 
                            "time": evt_dt.strftime("%H:%M:%S UTC"),
                            "time_iso": evt_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
                        })
                        state['flapping_buffer'].append({"asn": asn, "remote_ip": ip, "time": evt_dt.strftime("%H:%M:%S UTC")})
                    
                    state['last_event_time'][sid] = evt_ts
                    if not is_flap:
                        if sid not in state['history_alert'] and sid not in state['pending_down']:
                            state['pending_down'][sid] = {
                                "start_time": now_utc.strftime("%Y-%m-%d %H:%M:%S"), 
                                "asn": asn, 
                                "remote_ip": ip
                            }
                            trigger_wa_incident(asn, "Status: *PENDING DOWN (Observation 5m)*", ip)
                            broadcast_to_dashboard('bgp_pending_down', {
                                "asn": asn, 
                                "remote_ip": ip,
                                "start_time": now_utc.isoformat()
                            })

                elif evt_state == 'up':
                    if sid in state['pending_down']:
                        start_pend = datetime.strptime(state['pending_down'][sid]['start_time'], "%Y-%m-%d %H:%M:%S")
                        dead_gap = (now_utc - start_pend).total_seconds()
                        del state['pending_down'][sid]
                        broadcast_to_dashboard('bgp_cancel_down', {"asn": asn, "remote_ip": ip})
                        
                        broadcast_to_dashboard('flapping_event', {
                            "asn": asn, 
                            "remote_ip": ip, 
                            "gap": int(dead_gap), 
                            "time": now_utc.strftime("%H:%M:%S UTC"),
                            "time_iso": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                        })
                        
                        save_flap_to_sql(asn, ip, dead_gap)
                        state['flapping_buffer'].append({"asn": asn, "remote_ip": ip, "time": now_utc.strftime("%H:%M:%S UTC")})
                        print(f"[CANCEL-FLAP] AS{asn} ({ip}) recovered after {int(dead_gap)}s. Pending Down Canceled.")
                        state['last_event_time'][sid] = evt_ts
                        continue

                    state['last_event_time'][sid] = evt_ts
                    if sid in state['history_alert'] and sid not in state['pending_recovery']:
                        state['pending_recovery'][sid] = {
                            "start_time": now_utc.strftime("%Y-%m-%d %H:%M:%S"), 
                            "asn": asn, 
                            "remote_ip": ip
                        }
                        trigger_wa_incident(asn, "Status: *PENDING RECOVERY (Observation 5m)*", ip)
                        broadcast_to_dashboard('bgp_pending_recovery', {
                            "asn": asn, 
                            "remote_ip": ip,
                            "start_time": now_utc.isoformat()
                        })

            # Proses Vonis Mati per Sesi
            for sid, data in list(state['pending_down'].items()):
                if (now_utc - datetime.strptime(data['start_time'], "%Y-%m-%d %H:%M:%S")).total_seconds() >= HOLD_TIME_DOWN:
                    sync_to_sql(data['asn'], data['remote_ip'], 'down')
                    state['history_alert'][sid] = now_utc.strftime("%Y-%m-%d %H:%M:%S")
                    del state['pending_down'][sid]
                    trigger_wa_incident(data['asn'], "Status: *VONIS: HARD DOWN (40m Email Alert active)*", data['remote_ip'])
                    broadcast_to_dashboard('bgp_down', {
                        "asn": data['asn'], 
                        "remote_ip": data['remote_ip'], 
                        "since": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                    })

            # Proses Vonis Sembuh per Sesi
            for sid, data in list(state['pending_recovery'].items()):
                if (now_utc - datetime.strptime(data['start_time'], "%Y-%m-%d %H:%M:%S")).total_seconds() >= HOLD_TIME_RECOVERY:
                    sync_to_sql(data['asn'], data['remote_ip'], 'up')
                    if sid in state['history_alert']:
                        del state['history_alert'][sid]
                    del state['pending_recovery'][sid]
                    handle_recovery_probation(data['asn'], data['remote_ip']) 
                    trigger_wa_incident(data['asn'], "Status: *VONIS: RECOVERED (Alert Cleaned)*", data['remote_ip'])
                    broadcast_to_dashboard('bgp_recovery', {
                        "asn": data['asn'], 
                        "remote_ip": data['remote_ip']
                    })

            # Periodic Report (WhatsApp 3H)
            last_rep = datetime.strptime(state.get('last_wa_report', "2000-01-01 00:00:00"), "%Y-%m-%d %H:%M:%S")
            if (now_utc - last_rep).total_seconds() >= WA_REPORT_INTERVAL:
                trigger_wa_report(json.dumps(state['flapping_buffer']))
                state['flapping_buffer'], state['last_wa_report'] = [], now_utc.strftime("%Y-%m-%d %H:%M:%S")

            save_json(STATE_FILE, state)
            save_live_status(state)
            time.sleep(INTERVAL_DETIK)

    except Exception as e:
        print(f"[MAIN ERROR] {e}")
        time.sleep(5)
    finally:
        remove_pid_lock()

if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    run_monitor()