import psycopg2
import requests
import sys
import smtplib
import ipaddress
import os
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.image import MIMEImage

# --- CONFIG DB & API ---
DB_CONFIG = {
    "host": "10.160.222.187", "port": "5432",
    "database": "openbmp", "user": "openbmp", "password": "openbmp"
}
PEERINGDB_API_URL = "https://www.peeringdb.com/api/net"

# --- CONFIG EMAIL ---
SMTP_SERVER = "zmail.telemedia.link"
SMTP_PORT = 587
SMTP_USERNAME = "aidil"
SMTP_PASSWORD = "@aidil123"
# Display Name kita buat lebih resmi
EMAIL_PENGIRIM_DISPLAY = f"{SMTP_USERNAME}@telemedia.link"
SENDER_NAME = "Peering Team AS153087" 

LOGO_PATH = "/home/noc/Telemedia-logo.png"

# TARGET TESTING (Safety Mode)
TEST_EMAIL_TARGET = "ajiaidil6@gmail.com"
EMAIL_REPLY_TO = "fajmas552@gmail.com"

# --- DATA ASET PT TELEMEDIA ---
MY_IXP_IPS = {
    "AIX":            {"v4": "43.254.82.173",   "v6": "2401:91e0:31::1530:87:1"},
    "CENTRO-IX":      {"v4": "103.138.70.85",   "v6": "2404:ce40:3::23"},
    "CXC Jakarta":    {"v4": "103.225.173.180", "v6": "2400:9c80:0:173::1530:87"},
    "IIX-Jakarta":    {"v4": "123.108.9.16",    "v6": "2001:7fa:2:5::110"},
    "IIX-Sumsel":     {"v4": "103.225.185.185", "v6": "2001:7fa:2:14:7597::7597"},
    "JKT-IX":         {"v4": "119.11.184.238",  "v6": "2404:c8:0:a:0:13:8814:1"},
    "MONICA IX":      {"v4": "103.142.207.6",   "v6": "2403:eec0:1:1::8428:6"},
    "ODIX Omadata":   {"v4": "218.100.74.92",   "v6": "2403:1a00::92"},
    "OpenIXP / NiCE": {"v4": "218.100.36.204",  "v6": "2001:7fa:f::23c"},
    "SGIX":           {"v4": "103.16.103.57",   "v6": "2001:de8:12:100::103:57"}
}

def get_single_opportunity():
    conn = None
    existing_sessions = set()
    potential_peers = [] 

    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cursor = conn.cursor()

        # 1. Ambil Existing Sessions
        cursor.execute("SELECT peer_as, peer_addr FROM bgp_peers WHERE state = 'up'")
        for row in cursor.fetchall():
            existing_sessions.add(row[0])

        # 2. Ambil Potential Peers (Dual Stack)
        query = """
        SELECT peer_asn, peer_name, peer_ipv4, peer_ipv6, ix_name, ix_prefix_v4, ix_prefix_v6
        FROM pdb_exchange_peers 
        WHERE peer_asn != 153087 AND (peer_ipv4 IS NOT NULL OR peer_ipv6 IS NOT NULL)
        """
        cursor.execute(query)
        rows = cursor.fetchall()

        for row in rows:
            asn, name, ip_v4, ip_v6, ix_name, pfx_v4, pfx_v6 = row
            
            my_conf = None
            for key_ix, val_ips in MY_IXP_IPS.items():
                if key_ix.lower() in ix_name.lower() or ix_name.lower() in key_ix.lower():
                    my_conf = val_ips
                    break
            
            if not my_conf: continue

            # Check v4
            if ip_v4 and pfx_v4 and "v4" in my_conf:
                try:
                    net_v4 = ipaddress.ip_network(pfx_v4, strict=False)
                    if ipaddress.ip_address(my_conf["v4"]) in net_v4 and ipaddress.ip_address(str(ip_v4)) in net_v4:
                        potential_peers.append({
                            "asn": asn, "name": name, "ip": str(ip_v4), "ver": "IPv4",
                            "ixp": ix_name, "my_ip": my_conf["v4"]
                        })
                except: pass
            
            # Check v6
            if ip_v6 and pfx_v6 and "v6" in my_conf:
                try:
                    net_v6 = ipaddress.ip_network(pfx_v6, strict=False)
                    if ipaddress.ip_address(my_conf["v6"]) in net_v6 and ipaddress.ip_address(str(ip_v6)) in net_v6:
                        potential_peers.append({
                            "asn": asn, "name": name, "ip": str(ip_v6), "ver": "IPv6",
                            "ixp": ix_name, "my_ip": my_conf["v6"]
                        })
                except: pass

    except Exception as e:
        print(f"[DB ERROR] {e}")
        return None
    finally:
        if conn: conn.close()
    
    # 3. Filter Content & Priority
    print(f"[*] Analyzing {len(potential_peers)} potential peers (v4/v6) against PeeringDB...")
    
    # Priority 1 Search (Expansion)
    for peer in potential_peers:
        if peer['asn'] in existing_sessions:
            try:
                url = f"{PEERINGDB_API_URL}?asn={peer['asn']}"
                resp = requests.get(url, timeout=5)
                if resp.status_code == 200:
                    data = resp.json().get('data', [])
                    if data and data[0]['info_type'] == 'Content':
                        print(f"[FOUND P1] Target: {peer['name']} (AS{peer['asn']}) - {peer['ver']}")
                        return peer
            except: pass

    # Priority 2 Search (New Acquisition)
    for peer in potential_peers:
        if peer['asn'] not in existing_sessions:
            try:
                url = f"{PEERINGDB_API_URL}?asn={peer['asn']}"
                resp = requests.get(url, timeout=5)
                if resp.status_code == 200:
                    data = resp.json().get('data', [])
                    if data and data[0]['info_type'] == 'Content':
                         print(f"[FOUND P2] Target: {peer['name']} (AS{peer['asn']}) - {peer['ver']}")
                         return peer
            except: pass
            
    return None

def send_peering_request(target_data):
    if not target_data:
        print("[FAIL] No target data.")
        return

    asn = target_data['asn']
    name = target_data['name']
    ixp = target_data['ixp']
    their_ip = target_data['ip']
    my_ip = target_data['my_ip']
    ver = target_data['ver'] 
    
    # TEMA WARNA: BUSINESS BLUE
    theme_color = "#007bff" 
    
    # --- SUBJECT YANG LEBIH LENGKAP & PROFESIONAL ---
    subject = f"Request Open Peering PT Telemedia Prima Nusantara - AS153087 to {name} AS{asn}"
    
    # Logic Tampilan IP
    if ver == "IPv4":
        ip_display = f"<b>IPv4:</b> {my_ip} (AS153087) &lt;&gt; {their_ip} (AS{asn})"
    else:
        ip_display = f"<b>IPv6:</b> {my_ip} (AS153087) &lt;&gt; {their_ip} (AS{asn})"

    html_content = f"""
    <html>
    <body style='font-family: Helvetica, Arial, sans-serif; color: #333; line-height: 1.6;'>
        
        <div style='background-color: {theme_color}; color: white; padding: 20px; text-align: center;'>
            <h2 style='margin:0;'>PEERING REQUEST</h2>
        </div>

        <div style='padding: 20px; border: 1px solid #ddd; background-color: #fff;'>
            <h3 style='color: #555;'>Dear {name} Peering Team,</h3>
            
            <p>We are <b>PT Telemedia Prima Nusantara - AS153087</b> one of Internet Service Provider in Indonesia.</p>
            
            <p>We noticed that we are present at the same Internet Exchange Point (IXP) but currently do not have a direct peering session. We are very interested in establishing a public peering interconnection with <b>{name}</b> to improve connectivity and latency for our users.</p>

            <div style='background-color: #f0f8ff; padding: 15px; border-left: 5px solid {theme_color}; font-family: monospace; font-size: 13px; color: #333; margin: 20px 0;'>
                <div style='font-weight: bold; color: {theme_color}; margin-bottom: 10px; text-decoration: underline;'>
                    IXP Location: {ixp}
                </div>
                <div style='margin-bottom: 5px;'>
                    {ip_display}
                </div>
            </div>

            <p>We will happily interconnect with {name}. Please let us know if you have any specific requirements.</p>

            <br>
            <p style='margin-bottom: 5px;'>Best regards,</p>
            <p style='font-weight: bold; margin-top: 0;'>Ahmad Aidil<br>Peering Team AS153087</p>

            <div style='margin-top: 15px; margin-bottom: 5px;'>
                <img src="cid:logo_telemedia" alt="Logo" style="height: 40px;">
            </div>

            <p style='margin-top: 0; font-size: 12px; color: #0056b3;'>
                PT. Telemedia Prima Nusantara<br>
                <a href="https://www.peeringdb.com/net/36967">https://www.peeringdb.com/net/36967</a>
            </p>
            
            <p style='font-size: 13px; color: #777; margin-top: 15px;'>
                <span style='font-size: 16px;'>&#9993;</span> <i>Please reply to: <a href="mailto:{EMAIL_REPLY_TO}" style="color: #0056b3; text-decoration: none;">{EMAIL_REPLY_TO}</a></i>
            </p>
            
            <br>
            <hr style='border: 0; border-top: 1px solid #eee;'>
            <p style='font-size: 11px; color: #999; text-align: center;'>
                <i>Generated by Telemedia Peering Automation System.</i>
            </p>
        </div>
    </body>
    </html>
    """
    
    msg = MIMEMultipart('related')
    msg['Subject'] = subject
    # Ganti From Name agar lebih profesional
    msg['From'] = f"{SENDER_NAME} <{EMAIL_PENGIRIM_DISPLAY}>"
    msg['To'] = TEST_EMAIL_TARGET
    msg.add_header('Reply-To', EMAIL_REPLY_TO)
    msg.attach(MIMEText(html_content, 'html', 'utf-8'))

    if os.path.exists(LOGO_PATH):
        try:
            with open(LOGO_PATH, 'rb') as f:
                img = MIMEImage(f.read())
                img.add_header('Content-ID', '<logo_telemedia>')
                msg.attach(img)
        except: pass

    try:
        print(f"[*] Sending Email to {TEST_EMAIL_TARGET}...")
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(SMTP_USERNAME, SMTP_PASSWORD)
            server.send_message(msg)
        print(f"[SUCCESS] Request Email sent for AS{asn} ({ver}).")
    except Exception as e:
        print(f"[ERROR] SMTP Failed: {e}")

if __name__ == "__main__":
    target = get_single_opportunity()
    if target:
        send_peering_request(target)
    else:
        print("[!] Tidak ada peluang peering Content yang ditemukan saat ini.")
