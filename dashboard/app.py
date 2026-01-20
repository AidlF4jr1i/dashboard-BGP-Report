# 1. Monkey Patch HARUS di baris paling atas sebelum import lainnya
import eventlet
eventlet.monkey_patch()

import sys
import os

# --- TAHAP 1: CROSS-DIRECTORY IMPORT CONFIG ---
sys.path.append('/home/noc/webhook-server')

from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, send_from_directory
from flask_socketio import SocketIO, emit, join_room
import json
import psycopg2
import subprocess
import smtplib
import ssl
import ipaddress
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.image import MIMEImage
from datetime import datetime, timedelta

# Library Investigasi IP (Checkpoint 3)
from ipwhois import IPWhois

# Import logic dari direktori berbeda
try:
    import send_email_worker
except ImportError:
    print("[CRITICAL] Gagal mengimpor send_email_worker.py dari /home/noc/webhook-server")

import email_helper

# Import worker baru untuk security
try:
    import send_email_abuse
except ImportError:
    print("[WARN] Gagal impor send_email_abuse.py")

app = Flask(__name__)

# === Secrets & WebSocket Config ===
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "CHANGE_ME_FLASK_SECRET")
INTERNAL_BRIDGE_KEY = os.environ.get("INTERNAL_BRIDGE_KEY", "TELEMEDIA_NOC_BRIDGE_2025")

ADMIN_USER = os.environ.get("DASHBOARD_ADMIN_USER", "noc")
ADMIN_PASS = os.environ.get("DASHBOARD_ADMIN_PASS", "admin1234")

# Inisialisasi SocketIO
socketio = SocketIO(
    app, 
    cors_allowed_origins="*", 
    async_mode='eventlet', 
    logger=False, 
    engineio_logger=False
)

# --- CONFIG DB LOKAL ---
DB_CONFIG = {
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

# --- PATHS (Sync with .env) ---
FILE_LIVE_STATUS = "/home/noc/shared-data/live_status.json"
PRIVATE_EMAIL_FILE = "/home/noc/shared-data/email_peer_private.json"
SHARED_DATA_DIR = "/home/noc/shared-data"

EMAIL_LOGO_PATH = os.environ.get("EMAIL_LOGO_PATH", "/home/noc/shared-data/Telemedia-logo.png")
WEB_LOGO_PATH = os.environ.get("WEB_LOGO_PATH", "/home/noc/shared-data/Logo-url.png")

# --- CONFIG SMTP (OFFICE CREDENTIALS) ---
SMTP_SERVER = os.environ.get("SMTP_SERVER", "zmail.telemedia.link")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "noreply@telemedia.link")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
EMAIL_FROM_DISPLAY = os.environ.get("EMAIL_FROM_DISPLAY", "noreply@telemedia.link")
EMAIL_REPLY_TO = os.environ.get("EMAIL_REPLY_TO", "ipnoc@telemedia.link")

# ============================================================
# HELPER FUNCTIONS
# ============================================================

def get_db_local():
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        return conn
    except Exception as e:
        print(f"[DB CONNECTION ERROR] {e}")
        return None

def load_json(path):
    if not os.path.exists(path): 
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f: 
            data = json.load(f)
            return data
    except Exception as e:
        print(f"[JSON ERROR] {e}")
        return {}

def check_auth():
    try:
        return session.get('logged_in')
    except RuntimeError:
        return False

def safe_int(val, default=0):
    try:
        return int(val)
    except Exception:
        return default

# ============================================================
# CHECKPOINT 3: RDAP INTELLIGENCE ENGINE
# ============================================================

def get_ip_abuse_intel(ip_address):
    try:
        obj = IPWhois(ip_address)
        results = obj.lookup_rdap(depth=1)
        asn = results.get('asn', 'Unknown')
        network_info = results.get('network', {}) or {}
        org = network_info.get('name') or results.get('asn_description') or "Unknown Organization"
        all_abuse_emails = []
        objects = results.get('objects', {}) or {}

        for handle, obj_data in objects.items():
            roles = [r.lower() for r in (obj_data.get('roles', []) or [])]
            contact = obj_data.get('contact', {}) or {}
            emails = contact.get('email', [])
            if isinstance(emails, list):
                for e_item in emails:
                    email_val = e_item.get('value') if isinstance(e_item, dict) else e_item
                    if email_val and email_val not in all_abuse_emails:
                        if 'abuse' in roles or 'abuse' in str(email_val).lower():
                            all_abuse_emails.insert(0, email_val)
                        else:
                            all_abuse_emails.append(email_val)
            elif isinstance(emails, str) and emails:
                if emails not in all_abuse_emails:
                    if 'abuse' in roles or 'abuse' in emails.lower():
                        all_abuse_emails.insert(0, emails)
                    else:
                        all_abuse_emails.append(emails)

        unique_emails = []
        seen = set()
        for e in all_abuse_emails:
            e_clean = str(e).strip()
            key = e_clean.lower()
            if e_clean and key not in seen:
                unique_emails.append(e_clean)
                seen.add(key)

        primary_email = unique_emails[0] if unique_emails else "Not Found"
        cc_emails = ", ".join(unique_emails[1:]) if len(unique_emails) > 1 else ""
        return asn, org, primary_email, cc_emails
    except Exception as e:
        print(f"[RDAP ERROR] IP {ip_address}: {e}")
        return "N/A", "Lookup Failed", "Not Found", ""

# ============================================================
# RELIABILITY LAYER (HEARTBEAT TASK)
# ============================================================

def heartbeat_task():
    while True:
        utc_now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        # \u23f0 = ?, \U0001F30D = ??
        socketio.emit('heartbeat', {
            'server_time': utc_now,
            'is_sim': False
        }, room='noc_room')
        eventlet.sleep(60)

# ============================================================
# WEBSOCKET EVENT HANDLERS & INTERNAL BRIDGE
# ============================================================

@socketio.on('connect')
def handle_connect():
    if check_auth():
        join_room('noc_room')
        print(f"[WS] Client Connected")

@app.route('/api/internal/push-update', methods=['POST'])
def internal_push_update():
    client_ip = request.remote_addr
    internal_key = request.headers.get('X-Internal-Key')
    if client_ip not in ['127.0.0.1', '::1']:
        return jsonify({"status": "forbidden", "reason": "local only"}), 403
    if internal_key != INTERNAL_BRIDGE_KEY:
        return jsonify({"status": "forbidden", "reason": "invalid key"}), 401
    payload = request.json
    if not payload:
        return jsonify({"status": "error", "reason": "empty payload"}), 400
    event_name = payload.get("event")
    event_data = payload.get("data")
    socketio.emit(event_name, event_data, room='noc_room')
    return jsonify({"status": "broadcast_success", "event": event_name}), 200

# ============================================================
# ROUTES DASHBOARD (MAIN)
# ============================================================

@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        if request.form['username'] == ADMIN_USER and request.form['password'] == ADMIN_PASS:
            session['logged_in'] = True
            session['user'] = ADMIN_USER
            return redirect(url_for('index'))
        else:
            error = 'Invalid Credentials.'
    return render_template('login.html', error=error)

@app.route('/logout')
def logout():
    session.pop('logged_in', None)
    return redirect(url_for('login'))

@app.route('/')
def index():
    if not check_auth(): 
        return redirect(url_for('login'))
    live = load_json(FILE_LIVE_STATUS)
    sla_list, reply_list = [], []
    p1_count, p2_count, whitelisted_count = 0, 0, 0
    conn = get_db_local()
    if conn:
        try:
            with conn.cursor() as cur:
                query = """
                    SELECT
                        asn, remote_ip, alert_phase, flap_alert_phase,
                        down_event_start, flapping_start, is_flapping,
                        is_whitelisted, reply_received, whitelist_expiry
                    FROM monitoring_state
                    WHERE current_state = 'down'
                       OR is_flapping = TRUE
                       OR reply_received = TRUE
                       OR is_whitelisted = TRUE
                    ORDER BY is_whitelisted DESC, down_event_start DESC, flapping_start DESC
                """
                cur.execute(query)
                rows = cur.fetchall()
                now = datetime.utcnow()
                for row in rows:
                    asn, ip, d_phase, f_phase, d_start, f_start, is_flap, is_white, has_reply, expiry = row
                    active_phase = f_phase if is_flap else d_phase
                    active_start = f_start if is_flap else d_start
                    duration_str, start_str = "-", "-"
                    if active_start:
                        delta = now - active_start
                        duration_str = f"{delta.days}d {delta.seconds // 3600}h {(delta.seconds // 60) % 60}m"
                        start_str = active_start.strftime("%Y-%m-%d %H:%M")
                    item = {
                        "asn": asn, "remote_ip": ip, "phase": active_phase,
                        "start": start_str, "duration": duration_str,
                        "is_whitelisted": is_white, "is_flapping": is_flap,
                        "expiry": expiry.strftime("%Y-%m-%d %H:%M") if expiry else "-"
                    }
                    if is_white: whitelisted_count += 1
                    if is_white or has_reply:
                        if len(reply_list) < 10: reply_list.append(item)
                    elif active_phase > 0 and len(sla_list) < 5:
                        sla_list.append(item)
                cur.execute("SELECT status, COUNT(*) FROM peering_candidates GROUP BY status")
                for row in cur.fetchall():
                    if row[0] == 'Expansion': p1_count = row[1]
                    elif row[0] == 'New': p2_count = row[1]
            conn.close()
        except Exception as e:
            print(f"[SQL ERROR INDEX] {e}")
    summary = live.get('summary', {})
    return render_template('index.html', down=summary.get('hard_down_active', 0), rec=summary.get('recovery_timers', 0), whitelisted=whitelisted_count, p1=p1_count, p2=p2_count, last_update=live.get('last_update', '-'), sla_list=sla_list, reply_list=reply_list, is_sim=False)

@app.route('/monitor')
def monitor():
    if not check_auth(): return redirect(url_for('login'))
    data = load_json(FILE_LIVE_STATUS)
    now, conn = datetime.utcnow(), get_db_local()
    enriched_down, enriched_recovery, enriched_probation = [], [], []
    if conn:
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT asn, remote_ip, down_event_start, alert_phase
                    FROM monitoring_state
                    WHERE current_state = 'down' AND is_whitelisted = FALSE
                """)
                for asn_val, ip_val, start_ts, phase in cur.fetchall():
                    if start_ts:
                        cur.execute("SELECT COUNT(*) FROM email_logs WHERE asn = %s AND sent_at >= %s", (asn_val, start_ts))
                        e_count = cur.fetchone()[0]
                        since_iso_fixed = start_ts.strftime('%Y-%m-%dT%H:%M:%SZ')
                        enriched_down.append({"asn": asn_val, "remote_ip": ip_val, "duration_mins": int((now - start_ts).total_seconds() / 60), "email_count": e_count, "since_str": start_ts.strftime("%Y-%m-%d %H:%M:%S"), "since_iso": since_iso_fixed})
                for sid, rec_info in data.get('pending_recovery', {}).items():
                    try:
                        start_rec = datetime.strptime(rec_info.get('start_time'), "%Y-%m-%d %H:%M:%S")
                        enriched_recovery.append({"asn": rec_info.get('asn'), "remote_ip": rec_info.get('remote_ip'), "remaining_min": round(max(0, 300 - (now - start_rec).total_seconds()) / 60, 1), "start_iso": start_rec.strftime('%Y-%m-%dT%H:%M:%SZ')})
                    except Exception: pass
                cur.execute("SELECT asn, remote_ip, whitelist_expiry FROM monitoring_state WHERE is_whitelisted = TRUE")
                for rw in cur.fetchall():
                    diff = rw[2] - now if rw[2] else timedelta(0)
                    enriched_probation.append({"asn": rw[0], "remote_ip": rw[1], "expiry_str": rw[2].strftime("%Y-%m-%d %H:%M") if rw[2] else "-", "remaining": f"{diff.days}d {diff.seconds // 3600}h"})
            conn.close()
        except Exception as e:
            print(f"[MONITOR SQL ERROR] {e}")
    return render_template('monitor.html', data=data, enriched_down=enriched_down, enriched_recovery=enriched_recovery, enriched_probation=enriched_probation, flapping_summary=data.get('flapping_buffer', []), is_sim=False)

@app.route('/api/peer_details/<asn>/<remote_ip>')
def api_peer_details(asn, remote_ip):
    if not check_auth(): return jsonify({"error": "Unauthorized"}), 401
    result = {"asn": asn, "remote_ip": remote_ip, "org_name": "Partner Org", "local_ip": "Unknown", "ixp_name": "Unknown", "state": "unknown", "since_utc": "-", "since_wib": "-", "duration": "-"}
    try:
        with psycopg2.connect(**DB_CONFIG) as conn_l:
            with conn_l.cursor() as cur_l:
                cur_l.execute("SELECT local_ip, org_name, ixp_name FROM peer_inventory WHERE asn = %s AND remote_ip = %s LIMIT 1", (asn, remote_ip))
                row_inv = cur_l.fetchone()
                if row_inv:
                    result["local_ip"], result["org_name"], result["ixp_name"] = str(row_inv[0]), row_inv[1], row_inv[2]
                cur_l.execute("SELECT current_state, down_event_start FROM monitoring_state WHERE asn = %s AND remote_ip = %s", (asn, remote_ip))
                row_m = cur_l.fetchone()
                if row_m:
                    result["state"], start_time = row_m[0], row_m[1]
                    if start_time:
                        result["since_utc"] = start_time.strftime("%Y-%m-%d %H:%M:%S")
                        result["since_wib"] = (start_time + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M:%S")
                        delta = datetime.utcnow() - start_time
                        result["duration"] = f"{delta.days}d {delta.seconds // 3600}h {(delta.seconds // 60) % 60}m"
    except Exception as e: print(f"[API LOCAL ERROR] {e}")
    if result["local_ip"] == "Unknown":
        try:
            with psycopg2.connect(**DB_CONFIG_REMOTE) as conn_r:
                with conn_r.cursor() as cur_r:
                    cur_r.execute("SELECT COALESCE(ia.as_name, ia.org_name, 'Partner Org'), p.local_ip FROM bgp_peers p LEFT JOIN info_asn ia ON p.peer_as = ia.asn WHERE p.peer_as = %s AND p.peer_addr = %s LIMIT 1", (asn, remote_ip))
                    row = cur_r.fetchone()
                    if row: result["org_name"], result["local_ip"] = row[0], str(row[1])
        except Exception as e: print(f"[API REMOTE ERROR] {e}")
    return jsonify(result)

# ============================================================
# CHECKPOINT 3: API INVESTIGASI SECURITY (RDAP)
# ============================================================

@app.route('/api/security/analyze/<path:ip>')
def api_security_analyze(ip):
    if not check_auth(): return jsonify({"error": "Unauthorized"}), 401
    try:
        ip_obj = ipaddress.ip_address(ip.strip())
        ip_norm = str(ip_obj)
    except ValueError: return jsonify({"status": "error", "reason": "invalid_ip"}), 400
    asn, org, email, email_cc = get_ip_abuse_intel(ip_norm)
    evidence = "Unauthorized access attempt detected."
    intel_status_label = "ANALYZED via RDAP"
    try:
        conn_r = psycopg2.connect(**DB_CONFIG_REMOTE)
        with conn_r.cursor() as cur_r:
            cur_r.execute("""
                SELECT substring(message from '^.*[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}'), received_at
                FROM router_logs WHERE message LIKE %s ORDER BY received_at DESC LIMIT 1
            """, (f"%{ip_norm}%",))
            row_e = cur_r.fetchone()
            if row_e:
                evidence, last_hit = (row_e[0] or evidence), row_e[1]
                if last_hit:
                    time_diff = datetime.utcnow() - last_hit
                    if time_diff <= timedelta(hours=6): intel_status_label = "New Attack (Last 6 Hours)"
                    elif time_diff <= timedelta(hours=24): intel_status_label = "Recent Attack (Last 24 Hours)"
                    else: intel_status_label = "Stale Attack (Older Than 24 Hours)"
        conn_r.close()
    except Exception as e: print(f"[EV-LOOKUP-ERR] {e}")
    try:
        with psycopg2.connect(**DB_CONFIG) as conn_l:
            with conn_l.cursor() as cur_l:
                cur_l.execute("""
                    INSERT INTO security_abuse_logs (attacker_ip, asn, org_name, abuse_email, abuse_email_cc, clean_evidence, status, last_detected)
                    VALUES (%s, %s, %s, %s, %s, %s, 'ANALYZED', NOW())
                    ON CONFLICT (attacker_ip) DO UPDATE SET asn = EXCLUDED.asn, org_name = EXCLUDED.org_name, abuse_email = EXCLUDED.abuse_email, abuse_email_cc = EXCLUDED.abuse_email_cc, clean_evidence = EXCLUDED.clean_evidence, status = 'ANALYZED', last_detected = NOW()
                """, (ip_norm, asn, org, email, email_cc, evidence))
            conn_l.commit()
    except Exception as e: print(f"[SQL-ANALYZE-ERR] {e}")
    return jsonify({"status": "success", "asn": asn, "org": org, "email": email, "email_cc": email_cc, "intel_status": intel_status_label})

@app.route('/api/security/preview/<path:ip>')
def api_security_preview(ip):
    if not check_auth(): return jsonify({"error": "Unauthorized"}), 401
    try:
        with psycopg2.connect(**DB_CONFIG) as conn_l:
            with conn_l.cursor() as cur_l:
                cur_l.execute("SELECT asn, org_name, abuse_email, abuse_email_cc, clean_evidence FROM security_abuse_logs WHERE attacker_ip = %s", (ip,))
                row = cur_l.fetchone()
                if not row: return jsonify({"error": "Data not analyzed yet"}), 404
                asn, org, email_to, email_cc, evidence = row
                subject, html_content = send_email_abuse.generate_abuse_html_body(ip, asn, org, evidence, is_preview=True)
                return jsonify({"status": "success", "recipient": email_to, "cc": email_cc, "subject": subject, "html_content": html_content})
    except Exception as e: return jsonify({"error": str(e)}), 500

@app.route('/api/security/send', methods=['POST'])
def api_security_send():
    if not check_auth(): return jsonify({"error": "Unauthorized"}), 401
    data = request.json or {}
    ip, to, cc, html = data.get('ip'), data.get('recipient'), data.get('cc'), data.get('html_content')
    if not ip or not to or not html: return jsonify({"status": "error", "message": "Missing fields"}), 400
    success, msg = False, "Unknown"
    try: success, msg = send_email_abuse.send_abuse_report(ip, "", "", to, cc, html)
    except Exception as e: success, msg = False, str(e)
    if success:
        sent_count = 1
        try:
            with psycopg2.connect(**DB_CONFIG) as conn_l:
                with conn_l.cursor() as cur_l:
                    cur_l.execute("UPDATE security_abuse_logs SET status = 'REPORTED', reported_at = NOW(), reported_by = %s, total_attacks = COALESCE(total_attacks, 0) + 1 WHERE attacker_ip = %s RETURNING total_attacks", (session.get('user'), ip))
                    row = cur_l.fetchone()
                    if row: sent_count = row[0]
                conn_l.commit()
        except Exception as e: print(f"[SECURITY SEND ERR] {e}")
        return jsonify({"status": "success", "message": "Abuse Report Dispatch Completed!", "sent_count": sent_count})
    return jsonify({"status": "error", "message": msg}), 500

# ============================================================
# FINAL GLUE: MANUAL ALERT PREVIEW & SENDING (DYNAMICAL BGP)
# ============================================================

@app.route('/api/manual_alert/preview/<asn>/<remote_ip>')
def api_manual_preview(asn, remote_ip):
    """
    V13.2: Inteligensi Status Dinamis (Down vs Flapping) & Anti-Unknown Data.
    Mengambil data dari monitoring_state untuk menentukan template email yang tepat.
    """
    if not check_auth(): 
        return jsonify({"error": "Unauthorized"}), 401
    
    email_map = load_json(PRIVATE_EMAIL_FILE)
    target_email = email_map.get(str(asn), "")
    wants_all = request.args.get('all', 'false').lower() == 'true'
    
    down_ips, can_consolidate = [], False
    current_phase, duration_status, event_type = 1, "CRITICAL (Manual Trigger)", "down"

    # 1. Ambil State Riil dari Database Lokal
    try:
        with psycopg2.connect(**DB_CONFIG) as conn_l:
            with conn_l.cursor() as cur_l:
                cur_l.execute("""
                    SELECT remote_ip, alert_phase, down_event_start, is_flapping, flap_count, flap_alert_phase
                    FROM monitoring_state 
                    WHERE asn = %s AND (current_state = 'down' OR is_flapping = TRUE)
                """, (asn,))
                rows = cur_l.fetchall()
                if rows:
                    if len(rows) > 1: 
                        can_consolidate = True
                    
                    # Cari baris spesifik untuk IP yang diklik
                    target_row = next((r for r in rows if r[0] == remote_ip), rows[0])
                    
                    # Logika Switch: Jika sedang Flapping, gunakan template Flapping
                    if target_row[3]: # is_flapping == True
                        event_type = "flapping"
                        current_phase = max(1, target_row[4]) # Kirim flap_count sebagai 'count'
                    else:
                        event_type = "down"
                        current_phase = max(1, target_row[1])

                    # Hitung durasi untuk status label
                    start_ts = target_row[2]
                    if start_ts:
                        delta = datetime.utcnow() - start_ts
                        duration_status = f"> {delta.days}d {delta.seconds // 3600}h Down"
                    
                    if wants_all: down_ips = [r[0] for r in rows]
                    else: down_ips = [remote_ip]
    except Exception as e:
        print(f"[PREVIEW STATE ERR] {e}")

    # 2. Ambil Informasi Teknis Sesi (Anti-Unknown)
    detail_data_list = []
    try:
        with psycopg2.connect(**DB_CONFIG) as conn_l:
            with conn_l.cursor() as cur_l:
                for ip_item in down_ips:
                    cur_l.execute("""
                        SELECT org_name, local_ip, ixp_name 
                        FROM peer_inventory 
                        WHERE asn = %s AND remote_ip = %s 
                        LIMIT 1
                    """, (asn, ip_item))
                    row = cur_l.fetchone()
                    if row:
                        detail_data_list.append({
                            "asn": asn, "remote": ip_item, "org": row[0],
                            "local": str(row[1]), "ver": "IPv6" if ":" in str(ip_item) else "IPv4",
                            "ixp": row[2]
                        })
                    else:
                        detail_data_list.append({
                            "asn": asn, "remote": ip_item, "org": "Partner",
                            "local": "Unknown", "ver": "IPv6" if ":" in str(ip_item) else "IPv4",
                            "ixp": "Unknown"
                        })
    except Exception as e:
        print(f"[PREVIEW INVENTORY ERR] {e}")

    # 3. Generate Draf HTML via Worker
    subject, html_content, _ = send_email_worker.generate_full_html_body(
        asn, 
        str(current_phase), 
        json.dumps(detail_data_list), 
        event_type, 
        custom_status=duration_status, 
        is_preview=True
    )

    return jsonify({
        "asn": asn, "remote_ip": remote_ip, "recipient": target_email,
        "subject": subject, "html_content": html_content, "can_consolidate": can_consolidate
    })

@app.route('/api/manual_alert/send', methods=['POST'])
def api_manual_send():
    if not check_auth(): return jsonify({"error": "Unauthorized"}), 401
    data = request.json or {}
    asn, ip, recipient, subject, content, is_cons = data.get('asn'), data.get('remote_ip'), data.get('recipient'), data.get('subject'), data.get('html_content'), data.get('is_consolidated', False)
    if not SMTP_PASSWORD: return jsonify({"error": "SMTP Password not found"}), 500
    try:
        clean_html = content.replace('src="/email-preview-logo"', 'src="cid:logo_telemedia"')
        msg_root = MIMEMultipart('related')
        msg_root['Subject'], msg_root['From'], msg_root['To'] = subject, f"Telemedia Alert <{EMAIL_FROM_DISPLAY}>", recipient
        msg_root.add_header('Reply-To', EMAIL_REPLY_TO)
        msg_alt = MIMEMultipart('alternative')
        msg_root.attach(msg_alt)
        msg_alt.attach(MIMEText("Check BGP session in HTML client.", 'plain', 'utf-8'))
        msg_alt.attach(MIMEText(clean_html, 'html', 'utf-8'))
        if os.path.exists(EMAIL_LOGO_PATH):
            try:
                with open(EMAIL_LOGO_PATH, 'rb') as f:
                    img = MIMEImage(f.read())
                    img.add_header('Content-ID', '<logo_telemedia>')
                    img.add_header('Content-Disposition', 'inline', filename="logo.png")
                    msg_root.attach(img)
            except: pass
        context = ssl.create_default_context()
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=20) as server:
            server.ehlo(); server.starttls(context=context); server.ehlo(); server.login(SMTP_USERNAME, SMTP_PASSWORD); server.send_message(msg_root)
        try:
            with psycopg2.connect(**DB_CONFIG) as conn:
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO manual_email_logs (asn, remote_ip, recipient, subject, content_sent, sent_by) VALUES (%s, %s, %s, %s, %s, %s)", (asn, ip if not is_cons else 'MULTIPLE_IPS', recipient, subject, clean_html, session.get('user', 'NOC_AIDIL')))
                conn.commit()
        except: pass
        return jsonify({"status": "success", "message": f"Alert sent to {recipient}"})
    except Exception as e: return jsonify({"error": str(e)}), 500

@app.route('/refresh_scan')
def refresh_scan():
    if not check_auth(): return redirect(url_for('login'))
    script_path = "/home/noc/backend-scripts/find_peering_opportunities.py"
    try:
        result = subprocess.run(["python3", script_path], check=True, capture_output=True, text=True)
        flash("PeeringDB Database Scan Completed Successfully!", "success")
    except Exception as e: flash(f"Scan Failed: {str(e)}", "danger")
    return redirect(url_for('hunter'))

@app.route('/send_bulk_request', methods=['POST'])
def send_bulk_request():
    if not check_auth(): return redirect(url_for('login'))
    items, mode, s_count, f_count = request.form.getlist('selected_peers'), request.form.get('bulk_action_mode'), 0, 0
    for item in items:
        p = item.split('|')
        if len(p) < 6: continue
        ok, _ = email_helper.send_request_email({"asn": p[0], "name": p[1], "ixp": p[2], "ip": p[3], "my_ip": p[4], "ver": p[5], "action_mode": mode})
        if ok: s_count += 1
        else: f_count += 1
    flash(f"Bulk Result: {s_count} Sent, {f_count} Failed.", "info")
    return redirect(url_for('hunter'))

@app.route('/intrusion')
def intrusion_intelligence():
    if not check_auth(): return redirect(url_for('login'))
    attackers = []
    conn_r = None
    try:
        conn_r = psycopg2.connect(**DB_CONFIG_REMOTE)
        with conn_r.cursor() as cur_r:
            query = """
                WITH raw_events AS (
                    SELECT received_at,
                        substring(message from '([0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3})')::inet as src_ip,
                        substring(message from '^.*[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}') as clean_msg
                    FROM router_logs
                    WHERE (message LIKE '%SSHD_LOGIN_FAILED%' OR message LIKE '%Disconnected%' OR message LIKE '%Connection closed%')
                      AND received_at > NOW() - INTERVAL '48 HOURS'
                )
                SELECT src_ip, COUNT(*) as hit_count, MAX(received_at) as last_hit, MAX(clean_msg) as evidence
                FROM raw_events
                WHERE src_ip IS NOT NULL AND NOT (src_ip <<= '160.25.222.0/23' OR src_ip <<= '160.25.0.0/16')
                GROUP BY src_ip ORDER BY hit_count DESC LIMIT 10
            """
            cur_r.execute(query)
            rows = cur_r.fetchall()
            for r in rows:
                current_ip, sent_count = str(r[0]), 0
                conn_l = get_db_local()
                if conn_l:
                    try:
                        with conn_l.cursor() as cur_l:
                            cur_l.execute("SELECT COALESCE(total_attacks, 0) FROM security_abuse_logs WHERE attacker_ip = %s LIMIT 1", (current_ip,))
                            row_sc = cur_l.fetchone()
                            if row_sc: sent_count = row_sc[0]
                    finally: conn_l.close()
                attackers.append({"ip": current_ip, "hits": r[1], "last_seen": r[2].strftime("%Y-%m-%d %H:%M:%S"), "evidence": r[3], "sent_count": sent_count})
    except Exception as e: flash(f"Failed: {str(e)}", "danger")
    finally:
        if conn_r: conn_r.close()
    return render_template('intrusion.html', attackers=attackers, server_time=datetime.utcnow())

@app.route('/hunter')
def hunter():
    if not check_auth(): return redirect(url_for('login'))
    p1, p2, formatted_time, is_stale = [], [], "Never", False
    conn = get_db_local()
    if conn:
        try:
            with conn.cursor() as cur:
                def fmt(r): return {"asn": r[0], "name": r[1], "ixp": r[2], "ip": r[3], "ver": r[4], "my_ip": r[5], "scan_date_iso": r[6].isoformat() if r[6] else "", "scan_date_str": r[6].strftime("%Y-%m-%d") if r[6] else ""}
                cur.execute("SELECT asn, name, ixp, ip_remote, ver, my_ip_interface, scan_date FROM peering_candidates WHERE status = 'Expansion' ORDER BY name ASC")
                p1 = [fmt(r) for r in cur.fetchall()]
                cur.execute("SELECT asn, name, ixp, ip_remote, ver, my_ip_interface, scan_date FROM peering_candidates WHERE status = 'New' ORDER BY name ASC")
                p2 = [fmt(r) for r in cur.fetchall()]
                all_dates = [r['scan_date_iso'] for r in p1 + p2 if r['scan_date_iso']]
                if all_dates:
                    last_scan_dt = datetime.fromisoformat(max(all_dates))
                    formatted_time, is_stale = last_scan_dt.strftime("%Y-%m-%d %H:%M:%S"), (datetime.utcnow() - last_scan_dt).days > 30
            conn.close()
        except: pass
    return render_template('hunter.html', p1=p1, p2=p2, last_scan=formatted_time, is_stale=is_stale, is_sim=False)

@app.route('/analytics')
def analytics():
    if not check_auth(): return redirect(url_for('login'))
    p1, p2, p3 = [], [], []
    conn = get_db_local()
    if conn:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT asn, remote_ip, alert_phase, flap_alert_phase, down_event_start, flapping_start, is_flapping FROM monitoring_state WHERE (current_state = 'down' OR is_flapping = TRUE) AND (alert_phase > 0 OR flap_alert_phase > 0) AND is_whitelisted = FALSE ORDER BY alert_phase ASC, flap_alert_phase ASC, down_event_start ASC")
                now = datetime.utcnow()
                for asn, ip, d_phase, f_phase, d_start, f_start, is_flap in cur.fetchall():
                    active_phase, active_start = (f_phase, f_start) if is_flap else (d_phase, d_start)
                    duration = f"{(now-active_start).days}d {(now-active_start).seconds//3600}h" if active_start else "-"
                    item = {"asn": asn, "remote_ip": ip, "start": active_start.strftime("%Y-%m-%d %H:%M") if active_start else "-", "duration": duration, "phase": active_phase, "is_flapping": is_flap}
                    if active_phase == 1: p1.append(item)
                    elif active_phase == 2: p2.append(item)
                    else: p3.append(item)
            conn.close()
        except: pass
    return render_template('analytics.html', phase1=p1, phase2=p2, phase3=p3, is_sim=False)

@app.route('/api/stats/flapping')
def api_flapping():
    if not check_auth(): return jsonify([])
    t_range, m_type = request.args.get('range', '24h'), request.args.get('type', 'down')
    sql_interval = {"24h": "24 HOURS", "7d": "7 DAYS", "30d": "30 DAYS", "90d": "90 DAYS"}.get(t_range, "24 HOURS")
    data = []
    if conn := get_db_local():
        try:
            with conn.cursor() as cur:
                table, time_col = ("flapping_logs", "event_time") if m_type == 'flap' else ("recovery_logs", "up_time")
                cur.execute(f"SELECT asn, remote_ip, COUNT(*) FROM {table} WHERE {time_col} > NOW() - INTERVAL '{sql_interval}' GROUP BY asn, remote_ip ORDER BY COUNT(*) DESC LIMIT 10")
                data = [{"asn": r[0], "ip": r[1], "count": r[2]} for r in cur.fetchall()]
            conn.close()
        except: pass
    return jsonify(data)

@app.route('/api/stats/flapping_historical')
def api_flapping_historical():
    if not check_auth(): return jsonify([])
    data = []
    if conn := get_db_local():
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT asn, remote_ip, COUNT(*) as total, MIN(event_time) as first_seen, MAX(event_time) as last_seen FROM flapping_logs GROUP BY asn, remote_ip ORDER BY last_seen DESC")
                for r in cur.fetchall():
                    data.append({"asn": r[0], "remote_ip": r[1], "count": r[2], "first": r[3].strftime("%Y-%m-%d %H:%M") if r[3] else "-", "last": r[4].strftime("%H:%M:%S UTC") if r[4] else "-", "last_iso": r[4].strftime("%Y-%m-%dT%H:%M:%SZ") if r[4] else ""})
            conn.close()
        except: pass
    return jsonify(data)

@app.route('/api/stats/sla')
def api_sla():
    if not check_auth(): return jsonify({})
    data = {"Phase 0 (Baru)": 0, "Phase 1 (45m+)": 0, "Phase 2 (7d+)": 0, "Phase 3 (14d+)": 0}
    if conn := get_db_local():
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT alert_phase, COUNT(*) FROM monitoring_state WHERE current_state='down' AND is_whitelisted = FALSE GROUP BY alert_phase")
                for r in cur.fetchall():
                    key = {0: "Phase 0 (Baru)", 1: "Phase 1 (45m+)", 2: "Phase 2 (7d+)"}.get(r[0], "Phase 3 (14d+)")
                    data[key] = r[1]
            conn.close()
        except: pass
    return jsonify(data)

@app.route('/logs')
def email_logs():
    if not check_auth(): return redirect(url_for('login'))
    logs = []
    if conn := get_db_local():
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT sent_at, asn, peer_name, email_type, status, error_message FROM email_logs WHERE status != 'SUCCESS' ORDER BY sent_at DESC LIMIT 100")
                logs = [{"time": r[0].strftime("%Y-%m-%d %H:%M"), "asn": r[1], "name": r[2], "type": r[3], "status": r[4], "error": r[5]} for r in cur.fetchall()]
            conn.close()
        except: pass
    return render_template('logs.html', logs=logs, is_sim=False)

@app.route('/report')
def report():
    if not check_auth(): return redirect(url_for('login'))
    stats, gt = {"most_down":[], "most_flapping":[], "fastest_recovery":[], "slowest_recovery":[], "phase3_candidates":[], "most_stable":[], "full_performance":[]}, {"flapping": 0, "hard_down": 0, "recover": 0, "email_sent": 0, "replies_received": 0}
    if conn := get_db_local():
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT asn, MAX(remote_ip), MIN(down_event_start) FROM monitoring_state WHERE alert_phase >= 3 GROUP BY asn"); stats["phase3_candidates"] = [{"asn": r[0], "ip": r[1], "since": r[2].strftime("%Y-%m-%d") if r[2] else "N/A"} for r in cur.fetchall()]
                cur.execute("SELECT asn, MAX(remote_ip), MIN(duration_minutes) FROM recovery_logs GROUP BY asn ORDER BY MIN(duration_minutes) ASC LIMIT 5"); stats["fastest_recovery"] = [{"asn": r[0], "ip": r[1], "min": r[2]} for r in cur.fetchall()]
                cur.execute("SELECT asn, MAX(remote_ip), MAX(duration_minutes) FROM recovery_logs GROUP BY asn ORDER BY MAX(duration_minutes) DESC LIMIT 5"); stats["slowest_recovery"] = [{"asn": r[0], "ip": r[1], "min": r[2]} for r in cur.fetchall()]
                cur.execute("SELECT asn, MAX(remote_ip), COUNT(*) FROM flapping_logs WHERE event_time > NOW() - INTERVAL '30 days' GROUP BY asn ORDER BY COUNT(*) DESC LIMIT 5"); stats["most_flapping"] = [{"asn": r[0], "ip": r[1], "cnt": r[2]} for r in cur.fetchall()]
                cur.execute("SELECT m.asn, (SELECT COUNT(*) FROM flapping_logs f WHERE f.asn = m.asn), (SELECT COUNT(*) FROM monitoring_state ms WHERE ms.asn = m.asn AND ms.current_state = 'down'), (SELECT COUNT(*) FROM recovery_logs r WHERE r.asn = m.asn), (SELECT COUNT(*) FROM email_logs e WHERE e.asn = m.asn), (SELECT MAX(CASE WHEN ms2.reply_received = TRUE THEN 1 ELSE 0 END) FROM monitoring_state ms2 WHERE ms2.asn = m.asn) FROM (SELECT DISTINCT asn FROM monitoring_state) m ORDER BY m.asn ASC")
                for r in cur.fetchall():
                    item = {"asn": r[0], "flapping": r[1], "hard_down": r[2], "recover": r[3], "email_sent": r[4], "email_reply": r[5]}
                    stats["full_performance"].append(item)
                    gt["flapping"] += r[1]; gt["hard_down"] += r[2]; gt["recover"] += r[3]; gt["email_sent"] += r[4]; gt["replies_received"] += r[5]
            conn.close()
        except Exception as e: print(f"[REPORT ERROR] {e}")
    return render_template('report.html', stats=stats, date=datetime.now().strftime("%d %B %Y"), is_sim=False, grand_total=gt)

@app.route('/send_request', methods=['POST'])
def send_request():
    if not check_auth(): return redirect(url_for('login'))
    ok, msg = email_helper.send_request_email({k: request.form.get(k) for k in ['asn', 'name', 'ixp', 'ip', 'my_ip', 'ver', 'action_mode']})
    flash(f"{'Success!' if ok else 'Failed!'} {msg}", "success" if ok else "danger")
    return redirect(url_for('hunter'))

# ============================================================
# STATIC ASSETS & ROUTES
# ============================================================

@app.route('/favicon.ico')
def serve_dashboard_favicon():
    return send_from_directory(SHARED_DATA_DIR, os.path.basename(WEB_LOGO_PATH))

@app.route('/email-preview-logo')
def serve_email_logo_preview():
    return send_from_directory(SHARED_DATA_DIR, os.path.basename(EMAIL_LOGO_PATH))

@app.route('/login-bg')
def login_bg():
    return send_from_directory(SHARED_DATA_DIR, 'background-login-noc.jpg')

if __name__ == '__main__':
    sys.stdout.reconfigure(line_buffering=True)
    # \u23f0 = ?, \U0001F30D = ??
    print(f"[*] Menjalankan NOC Dashboard V13.2 (BGP Dynamic State + Refined Inventory)...")
    socketio.start_background_task(heartbeat_task)
    socketio.run(app, host='0.0.0.0', port=8080, debug=False)