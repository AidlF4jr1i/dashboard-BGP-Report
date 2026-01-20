import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import datetime

# --- CONFIG SMTP ---
SMTP_SERVER = "zmail.telemedia.link"
SMTP_PORT = 587
SMTP_USERNAME = "aidil"
SMTP_PASSWORD = "@aidil123"
EMAIL_PENGIRIM_DISPLAY = f"{SMTP_USERNAME}@telemedia.link"

# --- TARGET CONFIG (SIMULASI) ---
# Data ini nanti didapat dinamis dari Database/Dashboard saat tombol diklik
TARGET_DATA = {
    "asn": "396986",
    "name": "ByteDance",
    "email_target": "ajiaidil6@gmail.com", # Email Asli tujuan (Testing ke diri sendiri dulu)
    "ixp_name": "AIX",
    "my_ipv4": "43.254.82.173",
    "peer_ipv4": "43.254.83.4",
    # IPv6 Opsional (Jika ada di DB)
    "my_ipv6": "2401:91e0:31::1530:87:1", 
    "peer_ipv6": "2401:91e0:31::396:986:1" 
}

def send_peering_request(data):
    # 1. Subject Format
    subject = f"Request Open Peering PT Telemedia Prima Nusantara - AS153087 to {data['name']} AS{data['asn']}"
    
    # 2. Body Formatting
    # Menyusun baris IP. Jika IPv6 ada, tampilkan. Jika tidak, skip.
    ip_lines = f"{data['my_ipv4']} (AS153087) <> {data['peer_ipv4']} (AS{data['asn']})"
    if data.get('my_ipv6') and data.get('peer_ipv6'):
        ip_lines += f"\n{data['my_ipv6']} (AS153087) <> {data['peer_ipv6']} (AS{data['asn']})"

    body_content = f"""
Dear {data['name']} Peering Team,

We are PT Telemedia Prima Nusantara - AS153087 one of Internet Service Provider in Indonesia,
and we are very interested to joining Public Peering Exchange Points in {data['name']} via the following IXP Locations:

IXP Locations: {data['ixp_name']}

{ip_lines}

We will happily interconnect with {data['name']}, thanks!

Best regards,

Ahmad Aidil
Peering Team AS153087

PT. Telemedia Prima Nusantara
https://www.peeringdb.com/net/36967
"""

    # 3. Construct Email
    msg = MIMEMultipart()
    msg['From'] = f"Peering Team <{EMAIL_PENGIRIM_DISPLAY}>"
    msg['To'] = data['email_target']
    msg['Subject'] = subject

    msg.attach(MIMEText(body_content, 'plain'))

    # 4. Send
    try:
        print(f"[*] Mengirim Request Peering ke {data['name']} via {data['email_target']}...")
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(SMTP_USERNAME, SMTP_PASSWORD)
            server.send_message(msg)
        print("[SUCCESS] Email Request Terkirim!")
        print(f"   Subject: {subject}")
    except Exception as e:
        print(f"[ERROR] SMTP Failed: {e}")

if __name__ == "__main__":
    send_peering_request(TARGET_DATA)
