import os
import sys
import smtplib
import json
import ssl
import psycopg2
import codecs
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.image import MIMEImage
from datetime import datetime, timedelta

# Paksa output terminal ke UTF-8 agar aman dari error ASCII/Unicode
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout = codecs.getwriter("utf-8")(sys.stdout.detach())
    except Exception:
        pass

# ============================================================
# 1. FORCE LOAD ENV (Penjamin Kredensial SMTP)
# ============================================================
def load_env_manual(path="/home/noc/.env"):
    if os.path.exists(path):
        try:
            with open(path, 'r') as f:
                for line in f:
                    if '=' in line and not line.strip().startswith('#'):
                        parts = line.strip().split('=', 1)
                        key = parts[0].strip()
                        val = parts[1].strip()
                        os.environ[key] = val.strip('"').strip("'")
        except Exception as e:
            print(f"[ENV WARN] Gagal baca {path}: {e}")

# Jalankan loader sebelum variabel lain dibaca
load_env_manual()

# --- CONFIG DB LOKAL ---
DB_LOCAL = {
    "host": "127.0.0.1", 
    "port": "5432",
    "database": "noc_dashboard", 
    "user": "noc", 
    "password": "admin1234"
}

# --- CONFIG SMTP ---
SMTP_SERVER = os.environ.get("SMTP_SERVER", "zmail.telemedia.link")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "noreply@telemedia.link")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
EMAIL_FROM_DISPLAY = os.environ.get("EMAIL_FROM_DISPLAY", "noreply@telemedia.link")
EMAIL_REPLY_TO = os.environ.get("EMAIL_REPLY_TO", "ipnoc@telemedia.link")
LOGO_PATH = os.environ.get("EMAIL_LOGO_PATH", "/home/noc/shared-data/Telemedia-logo.png")

# --- MAPPING & PRIVATE PEER DATABASE ---
PRIVATE_PEER_IPS = {
    "103.134.185.20", "2404:2f80:10::89",
    "36.37.107.181", "2400:8000:2600::4d"
}

MANUAL_IXP_MAPPING = {
    "123.108.9.16": "IIX-Jakarta",
    "2001:7fa:2:5::110": "IIX-Jakarta",
    "103.16.103.57": "SGIX: Singapore",
    "2001:de8:12:100::103:57": "SGIX: Singapore",
    "119.11.184.238": "JKT-IX: Main",
    "2404:c8:0:a:0:13:8814:1": "JKT-IX: Main",
    "218.100.36.204": "OpenIXP / NiCE",
    "2001:7fa:f::23c": "OpenIXP / NiCE",
    "10.100.100.65": "Private PNI (Abhinawa)",
    "185.230.223.51": "Route Collector (BGP.Tools)",
    "160.25.222.23": "Internal Backbone",
    "160.25.222.3": "Internal Backbone",
    "2404:97c0:222:222::6": "Internal Backbone",
    "2404:97c0:222:222::1": "Internal Backbone"
}

# ============================================================
# 2. LOGGING & UTILITIES
# ============================================================
def log_to_db(asn, peer_name, email_type, recipient, status, error_message=""):
    try:
        with psycopg2.connect(**DB_LOCAL) as conn:
            with conn.cursor() as cur:
                query = """
                    INSERT INTO email_logs (asn, peer_name, email_type, recipient, status, error_message)
                    VALUES (%s, %s, %s, %s, %s, %s)
                """
                cur.execute(query, (asn, peer_name, email_type, recipient, status, error_message))
                conn.commit()
    except Exception as e:
        print(f"[DB LOG ERR] {e}")

def get_time_info():
    now_utc = datetime.utcnow()
    # \U0001F30D = ??, \u23f0 = ?
    utc_str = now_utc.strftime("%Y-%m-%d %H:%M:%S UTC")
    wib_str = (now_utc + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M:%S WIB")
    return utc_str, wib_str

def format_details_to_html(json_str, target_asn, theme_color):
    try:
        details = json.loads(json_str)
        if not details or len(details) == 0:
            return "<p><i>No detailed IP information available.</i></p>"
    except Exception:
        return "<p><i>Invalid details format.</i></p>"

    details.sort(key=lambda x: MANUAL_IXP_MAPPING.get(x.get('remote'), x.get('ixp', 'Unknown')))

    html = f"<div style='background-color: #f9f9f9; padding: 15px; border-left: 5px solid {theme_color}; font-family: monospace; font-size: 13px; color: #333;'>"
    last_ixp_header = "INITIAL_STATE"

    for item in details:
        remote_ip = item.get('remote')
        raw_ixp = item.get('ixp', 'Unknown')
        local_ip = item.get('local', 'Unknown')
        current_ixp_header = MANUAL_IXP_MAPPING.get(local_ip, MANUAL_IXP_MAPPING.get(remote_ip, raw_ixp))

        if current_ixp_header != last_ixp_header:
            if last_ixp_header != "INITIAL_STATE": 
                html += "<br>"
            html += f"<div style='font-weight: bold; color: #0056b3; margin-bottom: 5px; text-decoration: underline;'>IXP Location: {current_ixp_header}</div>"
            last_ixp_header = current_ixp_header

        ver = item.get('ver', 'IPv4')
        html += f"<div><b>{ver}:</b> {local_ip} (AS153087) &lt;&gt; {remote_ip} (AS{target_asn})</div>"

    html += "</div>"
    return html

# ============================================================
# 3. CENTRALIZED HTML GENERATOR (V13.6 Anti-Bunching Edition)
# ============================================================
def generate_full_html_body(asn, count, details_json, event_type="down", custom_status=None, is_preview=False):
    """
    V13.6: Perbaikan bug 'Phase 10' dan bug 'Bunched Status'.
    Memisahkan Phase SLA dari Flap Count.
    """
    utc_time, wib_time = get_time_info()
    physical_warning_html = ""
    
    # 1. Parse JSON Detail untuk mengambil Data Riil
    try:
        data_list = json.loads(details_json)
        first_item = data_list[0]
        org_name = first_item.get('org', 'Partner')
        session_count = len(data_list)
        
        # Ekstraksi Flap Count & Phase Riil dari JSON (Jika dikirim app.py)
        # Fallback ke argumen 'count' jika data di dalam item tidak ada
        real_phase = first_item.get('alert_phase') or first_item.get('flap_alert_phase') or count
        real_flap_count = first_item.get('flap_count') or count
        
        # Mencegah 'Phase 10' (Jika phase > 3, paksa jadi phase 1 karena itu flap count)
        try:
            if int(real_phase) > 3:
                real_phase = 1
        except: real_phase = 1
            
    except Exception: 
        org_name = "Partner"
        session_count = 1
        real_phase = count
        real_flap_count = count

    plural_s = "s" if session_count > 1 else ""
    is_are = "are" if session_count > 1 else "is"

    # --- LOGIKA KONTEN BERDASARKAN EVENT ---
    
    if event_type == "recovery":
        theme_color = "#5cb85c"
        header_title = "NETWORK RECOVERY NOTICE"
        intro_text = f"Good news! We are happy to inform you that the BGP session{plural_s} below {is_are} <b>restored</b> and currently stable."
        status_label = "STABLE (Holding Time Passed)"
        subject_prefix = "[RECOVERY]"
        
    elif event_type == "flapping":
        theme_color = "#f0ad4e" # Orange
        status_label = f"INSTABILITY ({real_flap_count} Flaps detected)"
        
        physical_warning_html = """
            <p style='color: #333;'>This indicates a possible physical layer issue or congestion. 
            Please check your router interfaces/cables.</p>
        """
        
        # Template Pengingat atau Baru
        if int(real_phase) > 1:
            header_title = "URGENT REMINDER: PERSISTENT INSTABILITY"
            intro_text = (
                f"Dear {org_name} Network Team,<br><br>"
                f"This is a <b>follow-up reminder</b> regarding the persistent instability on the BGP session{plural_s} below. "
                f"We are still detecting rapid oscillations (Flapping) that remain unresolved."
            )
            subject_prefix = "[FOLLOW UP]"
        else:
            header_title = "BGP INSTABILITY DETECTED"
            intro_text = (
                f"Dear {org_name} Network Team,<br><br>"
                f"<b>Warning:</b> We detected instability (Flapping) on the BGP session{plural_s} below. "
                f"The link is oscillating UP/DOWN rapidly."
            )
            subject_prefix = "[INSTABILITY]"
            
    else: # DEFAULT: DOWN
        theme_color = "#d9534f" # Red
        # Menghilangkan duplikasi kata 'CRITICAL'
        if custom_status and "CRITICAL" in custom_status:
            status_label = custom_status
        else:
            status_label = f"CRITICAL ({custom_status})" if custom_status else "CRITICAL (> 40 Minutes Down)"
        
        if int(real_phase) > 1:
            header_title = "URGENT FOLLOW-UP: SESSION STILL DOWN"
            intro_text = (
                f"Dear {org_name} Network Team,<br><br>"
                f"This is a <b>reminder</b> that our BGP interconnection is <b>still not operational</b>. "
                f"The session remains DOWN and needs immediate attention."
            )
            subject_prefix = "[REMINDER]"
        else:
            header_title = "NETWORK ALERT SYSTEM"
            intro_text = (
                f"Dear {org_name} Network Team,<br><br>"
                f"We have noticed that our BGP session{plural_s} {is_are} currently <b>DOWN</b>."
            )
            subject_prefix = "[ALERT]"

    # Logo Logic
    logo_img_tag = f'<img src="/email-preview-logo" alt="Telemedia Logo" style="height: 40px;">' if is_preview else f'<img src="cid:logo_telemedia" alt="Telemedia Logo" style="height: 40px;">'

    # FIXED: Table structure with explicit width and padding to prevent bunching
    info_table_html = f"""
    <table style='width: 100%; border-collapse: collapse; font-size: 13px; font-family: Arial, sans-serif; margin: 15px 0;'>
        <tr>
            <td style='padding: 8px 0; color: #777; width: 140px; vertical-align: top; border-bottom: 1px solid #eee;'>SLA Phase:</td>
            <td style='padding: 8px 0; border-bottom: 1px solid #eee;'><b>Phase {real_phase}</b></td>
        </tr>
        <tr>
            <td style='padding: 8px 0; color: #777; vertical-align: top; border-bottom: 1px solid #eee;'>Status:</td>
            <td style='padding: 8px 0; border-bottom: 1px solid #eee;'><b>{status_label}</b></td>
        </tr>
        <tr>
            <td style='padding: 8px 0; color: #777; vertical-align: top; border-bottom: 1px solid #eee;'>Time (UTC):</td>
            <td style='padding: 8px 0; font-family: monospace; border-bottom: 1px solid #eee;'>&#x1F30D; {utc_time}</td>
        </tr>
        <tr>
            <td style='padding: 8px 0; color: #777; vertical-align: top; border-bottom: 1px solid #eee;'>Time (WIB):</td>
            <td style='padding: 8px 0; font-family: monospace; border-bottom: 1px solid #eee;'>&#x23F0; {wib_time}</td>
        </tr>
    </table>
    """

    full_html = f"""
    <html>
    <body style='font-family: Helvetica, Arial, sans-serif; color: #333; line-height: 1.6;'>
        <div style='max-width: 600px; margin: 0 auto; border: 1px solid #ddd; border-radius: 8px; overflow: hidden;'>
            <div style='background-color: {theme_color}; color: white; padding: 20px; text-align: center;'>
                <h2 style='margin:0;'>{header_title}</h2>
            </div>
            <div style='padding: 20px; background-color: #fff;'>
                <p>{intro_text}</p>
                <p><b>Session Details:</b></p>
                {format_details_to_html(details_json, asn, theme_color)}
                <br>
                {info_table_html}
                <br>
                {physical_warning_html}
                <p>Please check your router interfaces and let us know if there are any updates.</p>
                <br>
                <p style='margin-bottom: 5px;'>Best regards,</p>
                <p style='font-weight: bold; margin-top: 0;'>Ahmad Aidil<br>Peering Team AS153087</p>
                <div style='margin-top: 15px;'>{logo_img_tag}</div>
                <p style='margin-top: 0; font-size: 12px; color: #0056b3;'>
                    PT. Telemedia Prima Nusantara<br>
                    <a href="https://www.peeringdb.com/net/36967">https://www.peeringdb.com/net/36967</a>
                </p>
                <p style='font-size: 13px; color: #777; margin-top: 20px; border-top: 1px solid #eee; padding-top: 10px;'>
                    <span style='font-size: 16px;'>&#9993;</span> <i>Please reply to: 
                    <a href="mailto:{EMAIL_REPLY_TO}" style="color: #0056b3; text-decoration: none;">{EMAIL_REPLY_TO}</a></i>
                </p>
            </div>
            <div style='background-color: #f1f1f1; padding: 10px; text-align: center; font-size: 11px; color: #999;'>
                <i>Generated by Telemedia Peering Automation System.</i>
            </div>
        </div>
    </body>
    </html>
    """
    
    subject_suffix = " (Multiple Links)" if session_count > 1 else ""
    persistent_flag = " (Persistent Issue)" if int(real_phase) > 1 else ""
    subject = f"{subject_prefix} ASN 153087 <-> ASN {asn}{subject_suffix}{persistent_flag}"
    
    return subject, full_html, org_name

# ============================================================
# 4. ENGINE PENGIRIMAN
# ============================================================
def kirim_email(asn, count, email_target, details_json, event_type="down"):
    if not SMTP_PASSWORD:
        log_to_db(asn, "Unknown", f"auto_{event_type}", email_target, "FAILED", "SMTP_PASSWORD not found in ENV")
        return

    subject, html_body, org_name = generate_full_html_body(asn, count, details_json, event_type, is_preview=False)

    msg_root = MIMEMultipart('related')
    msg_root['Subject'] = subject
    msg_root['From'] = f"Telemedia NOC <{EMAIL_FROM_DISPLAY}>"
    msg_root['To'] = email_target
    msg_root.add_header('Reply-To', EMAIL_REPLY_TO)

    msg_alternative = MIMEMultipart('alternative')
    msg_root.attach(msg_alternative)

    plain_text = f"Dear {org_name} Network Team,\n\nOur BGP session with AS{asn} is currently {event_type.upper()}.\nPlease check your router.\n\nBest regards,\nAhmad Aidil - NOC Telemedia"
    msg_alternative.attach(MIMEText(plain_text, 'plain', 'utf-8'))
    msg_alternative.attach(MIMEText(html_body, 'html', 'utf-8'))

    if os.path.exists(LOGO_PATH):
        try:
            with open(LOGO_PATH, 'rb') as f:
                img = MIMEImage(f.read())
                img.add_header('Content-ID', '<logo_telemedia>')
                img.add_header('Content-Disposition', 'inline', filename="logo.png")
                msg_root.attach(img)
        except Exception as e:
            print(f"[IMAGE ERR] {e}")

    try:
        context = ssl.create_default_context()
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=20) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(SMTP_USERNAME, SMTP_PASSWORD)
            server.send_message(msg_root)
        
        # \U0001F310 = ??
        print(f"[SUCCESS] {event_type.upper()} (Phase {count}) Email Sent to {email_target}")
        log_to_db(asn, org_name, f"auto_{event_type}_p{count}", email_target, "SUCCESS")
    except Exception as e:
        print(f"[ERROR] SMTP Failed: {e}")
        log_to_db(asn, org_name, f"auto_{event_type}_p{count}", email_target, "FAILED", str(e))

if __name__ == "__main__":
    if len(sys.argv) < 5:
        sys.exit(1)
    kirim_email(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] if len(sys.argv) >= 6 else "down")