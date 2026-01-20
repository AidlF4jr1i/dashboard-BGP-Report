import smtplib
import os
import ssl
import psycopg2
import json
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.image import MIMEImage
from datetime import datetime

# ============================================================
# 1. [BARU] AUTO-LOAD ENV
# ============================================================
def load_env_manual(path="/home/noc/.env"):
    """
    Memastikan kredensial SMTP terbaca meskipun script dijalankan 
    oleh systemd atau user yang tidak melakukan 'export' variabel.
    """
    if os.path.exists(path):
        try:
            with open(path, 'r') as f:
                for line in f:
                    if line.strip() and not line.strip().startswith('#'):
                        parts = line.strip().split('=', 1)
                        if len(parts) == 2:
                            key, val = parts[0], parts[1].strip().strip('"').strip("'")
                            if key not in os.environ:
                                os.environ[key] = val
        except Exception as e:
            print(f"[ENV WARN] Gagal baca {path}: {e}")

# Jalankan loader sebelum konfigurasi di bawahnya dibaca
load_env_manual()

# ============================================================
# 2. CONFIG DB LOKAL (Untuk Simpan Log Lengkap)
# ============================================================
DB_CONFIG = {
    "host": "127.0.0.1", "port": "5432",
    "database": "noc_dashboard", "user": "noc", "password": "admin1234"
}

# ============================================================
# 3. CONFIG EMAIL (DIBACA SETELAH AUTO-LOAD ENV)
# ============================================================
SMTP_SERVER = os.environ.get("SMTP_SERVER", "zmail.telemedia.link")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "aidil")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")

EMAIL_PENGIRIM_DISPLAY = os.environ.get(
    "EMAIL_FROM_DISPLAY",
    f"{SMTP_USERNAME}@telemedia.link" if SMTP_USERNAME else "noc@localhost"
)
SENDER_NAME = os.environ.get("PEERING_SENDER_NAME", "Peering Team AS153087")
EMAIL_REPLY_TO = os.environ.get("EMAIL_REPLY_TO", "ajiaidil6@gmail.com")

# PATHS
LOGO_PATH = os.environ.get("EMAIL_LOGO_PATH", "/home/noc/shared-data/Telemedia-logo.png")
LOG_FILE_PATH = os.environ.get("EMAIL_HISTORY_LOG", "/home/noc/shared-data/email_history.log")
TEST_EMAIL_TARGET = os.environ.get("TEST_EMAIL_TARGET", "ajiaidil6@gmail.com")

MY_ASN = "153087"
MY_ORG = "PT Telemedia Prima Nusantara"
PEERINGDB_URL = "https://www.peeringdb.com/net/36967"

# ============================================================
# 4. HELPER FUNCTIONS (LOGGING & VALIDATION)
# ============================================================
def _validate_env():
    missing = []
    if not SMTP_SERVER: missing.append("SMTP_SERVER")
    if not SMTP_USERNAME: missing.append("SMTP_USERNAME")
    if not SMTP_PASSWORD: missing.append("SMTP_PASSWORD")
    if missing:
        raise RuntimeError("Missing env variables: " + ", ".join(missing))

def write_text_log(status, mode, asn, name, recipient, error_msg=""):
    """Hanya mencatat ke file text jika status FAILED."""
    if status == "SUCCESS":
        return

    try:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        mode_label = "NEW-PEER" if mode == 'intro' else "EXPANSION"
        log_text = f"[{timestamp}] [FAILED]  [{mode_label}] Failed to AS{asn} ({name}) | Err: {error_msg}\n"

        with open(LOG_FILE_PATH, "a") as f:
            f.write(log_text)
    except Exception as e:
        print(f"[LOG FILE ERROR] {e}")

def log_to_db(asn, name, email_type, recipient, status, error_message=""):
    """Menyimpan riwayat lengkap (Audit Trail) ke PostgreSQL."""
    conn = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cur = conn.cursor()
        query = """
            INSERT INTO email_logs (asn, peer_name, email_type, recipient, status, error_message)
            VALUES (%s, %s, %s, %s, %s, %s)
        """
        cur.execute(query, (asn, name, email_type, recipient, status, error_message))
        conn.commit()
        cur.close()
    except Exception as e:
        print(f"[SQL LOG ERROR] Gagal simpan log email: {e}")
    finally:
        if conn: conn.close()

# ============================================================
# 5. TEMPLATE & ENGINE (LOGIKA INTI)
# ============================================================
def get_email_template(data):
    mode = data.get('action_mode', 'intro')
    asn = data.get('asn')
    name = data.get('name')
    ixp = data.get('ixp')
    remote_ip = data.get('ip')
    my_ip = data.get('my_ip')
    ver = data.get('ver') 

    if mode == 'intro':
        theme_color = "#17a2b8" 
        header_title = "PEERING PROPOSAL"
        subject = f"Peering Invitation: PT Telemedia (AS{MY_ASN}) <> {name} AS{asn}"
        
        paragraph_1 = f"Greetings <b>{name} Network Team</b>,"
        paragraph_2 = f"Allow us to introduce ourselves. We are <b>{MY_ORG} (AS{MY_ASN})</b>, an Internet Service Provider based in Indonesia."
        paragraph_3 = f"We noticed that we share the same presence at <b>{ixp}</b> but do not have a direct interconnection yet. We would love to establish a public peering session with you to improve latency and connectivity experience for our users."
    
    else: 
        theme_color = "#0d6efd" 
        header_title = "PEERING EXPANSION REQUEST"
        subject = f"Peering Expansion: PT Telemedia (AS{MY_ASN}) <> {name} AS{asn} @ {ixp}"
        
        paragraph_1 = f"Dear <b>{name} Peering Team</b>,"
        paragraph_2 = f"We are <b>{MY_ORG} (AS{MY_ASN})</b> from Indonesia."
        paragraph_3 = f"Since we are already partners in other locations, we noticed that we are not yet connected at <b>{ixp}</b>. We would love to expand our interconnection to this exchange for better redundancy."

    ip_display_html = f"<b>{ver}:</b> {my_ip} (AS{MY_ASN}) &lt;&gt; {remote_ip} (AS{asn})"

    html_content = f"""
    <html>
    <body style='font-family: Helvetica, Arial, sans-serif; color: #333; line-height: 1.6;'>
        <div style='max-width: 600px; margin: 0 auto; border: 1px solid #ddd; border-radius: 8px; overflow: hidden;'>
            <div style='background-color: {theme_color}; color: white; padding: 20px; text-align: center;'>
                <h2 style='margin:0;'>{header_title}</h2>
                <p style='margin:5px 0 0 0; font-size: 14px;'>{MY_ORG} (AS{MY_ASN})</p>
            </div>
            
            <div style='padding: 20px; background-color: #fff;'>
                <h3 style='color: #555; margin-top: 0;'>{paragraph_1}</h3>
                <p>{paragraph_2}</p>
                <p>{paragraph_3}</p>
                
                <div style='background-color: #f8f9fa; padding: 15px; border-left: 5px solid {theme_color}; font-family: monospace; font-size: 13px; color: #333; margin: 25px 0;'>
                    <div style='font-weight: bold; color: {theme_color}; margin-bottom: 10px; text-decoration: underline;'>
                        PROPOSED SESSION DETAILS
                    </div>
                    <table style="width: 100%; border-collapse: collapse;">
                        <tr><td style="width: 120px; color: #666;">IXP Location:</td><td><b>{ixp}</b></td></tr>
                        <tr><td style="color: #666;">Session:</td><td>{ip_display_html}</td></tr>
                        <tr><td style="color: #666;">Max Prefix:</td><td>1000 (IPv4) / 200 (IPv6)</td></tr>
                    </table>
                </div>

                <p>We will happily interconnect with {name}. Please let us know if you require any specific configuration.</p>
                <p>You can verify our details on <a href="{PEERINGDB_URL}" style="color: {theme_color};">PeeringDB</a>.</p>
                
                <br>
                <p style='margin-bottom: 5px;'>Best regards,</p>
                <p style='font-weight: bold; margin-top: 0;'>Ahmad Aidil<br>Peering Team AS{MY_ASN}</p>
                
                <div style='margin-top: 15px; margin-bottom: 5px;'>
                    <img src="cid:logo_telemedia" alt="Logo" style="height: 40px;">
                </div>
                
                <p style='margin-top: 0; font-size: 12px; color: {theme_color};'>
                    {MY_ORG}<br>
                    <a href="https://www.peeringdb.com/net/36967" style="color: {theme_color}; text-decoration: none;">https://www.peeringdb.com/net/36967</a>
                </p>
                
                <p style='font-size: 13px; color: #777; margin-top: 20px; border-top: 1px solid #eee; padding-top: 10px;'>
                    <span style='font-size: 16px;'>&#9993;</span> <i>Please reply to: 
                    <a href="mailto:{EMAIL_REPLY_TO}" style="color: {theme_color}; text-decoration: none;">{EMAIL_REPLY_TO}</a></i>
                </p>
            </div>
            
            <div style='background-color: #f1f1f1; padding: 10px; text-align: center; font-size: 11px; color: #999;'>
                <i>Generated by Telemedia Peering Automation System.</i>
            </div>
        </div>
    </body>
    </html>
    """
    
    return subject, html_content

def send_request_email(target_data):
    asn = target_data.get('asn', 'Unknown')
    name = target_data.get('name', 'Unknown')
    mode = data_mode = target_data.get('action_mode', 'intro')

    recipient = TEST_EMAIL_TARGET 

    try:
        _validate_env()
        subject, html_body = get_email_template(target_data)
        
        msg = MIMEMultipart('related')
        msg['Subject'] = subject
        msg['From'] = f"{SENDER_NAME} <{EMAIL_PENGIRIM_DISPLAY}>"
        msg['To'] = recipient
        msg.add_header('Reply-To', EMAIL_REPLY_TO)
        msg.attach(MIMEText(html_body, 'html', 'utf-8'))

        if os.path.exists(LOGO_PATH):
            try:
                with open(LOGO_PATH, 'rb') as f:
                    img = MIMEImage(f.read())
                    img.add_header('Content-ID', '<logo_telemedia>')
                    msg.attach(img)
            except: pass

        context = ssl.create_default_context()
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=20) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(SMTP_USERNAME, SMTP_PASSWORD)
            server.send_message(msg)

        # Log Sukses ke DB
        log_to_db(asn, name, data_mode, recipient, "SUCCESS", "Sent successfully")
        
        return True, f"Email sent to {recipient}"

    except Exception as e:
        # Jika Gagal: Catat di DB DAN File Text
        log_to_db(asn, name, mode, recipient, "FAILED", str(e))
        write_text_log("FAILED", mode, asn, name, recipient, str(e))
        print(f"[EMAIL ERROR] {e}")
        return False, str(e)