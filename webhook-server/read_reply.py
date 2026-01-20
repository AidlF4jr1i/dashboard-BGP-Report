import imaplib
import email
from email.header import decode_header
import re
import json
import os
import time
import psycopg2  # Tambahan untuk koneksi SQL
from datetime import datetime

# --- KONFIGURASI GMAIL ---
IMAP_SERVER = "imap.gmail.com"
IMAP_PORT = 993
USERNAME = os.environ.get("EMAIL_REPLY_LISTENER_USER", "fajmas552@gmail.com")
PASSWORD = os.environ.get("EMAIL_REPLY_LISTENER_PASS", "nzqj menx xxga ciut")
MY_ASN = os.environ.get("MY_ASN", "153087")

# --- CONFIG DB & FILE ---
MANUAL_HANDLING_FILE = "/home/noc/shared-data/manual_handling.json"
DB_LOCAL = { 
    "host": "127.0.0.1", 
    "port": "5432", 
    "database": "noc_dashboard", 
    "user": "noc", 
    "password": "admin1234" 
}

def get_db():
    try: return psycopg2.connect(**DB_LOCAL)
    except Exception as e:
        print(f"[DB CONN ERROR] {e}")
        return None

def load_manual_list():
    if not os.path.exists(MANUAL_HANDLING_FILE): return {}
    try:
        with open(MANUAL_HANDLING_FILE, 'r') as f: return json.load(f)
    except: return {}

def save_manual_list(data):
    with open(MANUAL_HANDLING_FILE, 'w') as f: json.dump(data, f, indent=4)

def clean_subject(subject_raw):
    if not subject_raw: return ""
    decoded_list = decode_header(subject_raw)
    subject = ""
    for decoded_part, encoding in decoded_list:
        if isinstance(decoded_part, bytes):
            try: subject += decoded_part.decode(encoding or 'utf-8')
            except: subject += decoded_part.decode('utf-8', errors='ignore')
        else: subject += str(decoded_part)
    return subject

def extract_peer_asn(subject: str):
    if not subject: return None
    found = re.findall(r'ASN\s+(\d+)', subject, flags=re.IGNORECASE)
    if not found: return None
    filtered = [asn for asn in found if asn != str(MY_ASN)]
    return filtered[0] if filtered else found[0]

def update_sql_reply(asn):
    """
    Memberitahu SLA Manager via SQL bahwa reply sudah diterima.
    Ini akan menghentikan timer Phase 2 / Phase 3.
    """
    conn = get_db()
    if not conn: return
    try:
        cur = conn.cursor()
        print(f"[SQL] Updating AS{asn} -> reply_received = TRUE")
        
        # Update kolom reply_received agar SLA Manager berhenti menghitung mundur
        cur.execute("""
            UPDATE monitoring_state 
            SET reply_received = TRUE 
            WHERE asn = %s
        """, (asn,))
        
        conn.commit()
        cur.close()
        conn.close()
    except Exception as e:
        print(f"[SQL UPDATE ERROR] {e}")

def check_inbox():
    print(f"--- MEMERIKSA INBOX GMAIL ({datetime.now()}) ---")
    try:
        mail = imaplib.IMAP4_SSL(IMAP_SERVER, IMAP_PORT)
        mail.login(USERNAME, PASSWORD)
        mail.select("inbox")

        status, messages = mail.search(None, '(UNSEEN)')
        email_ids = messages[0].split()

        if not email_ids:
            print("[INFO] Tidak ada email baru.")
            mail.close(); mail.logout(); return

        manual_list = load_manual_list()
        update_happened = False

        for e_id in email_ids:
            res, msg_data = mail.fetch(e_id, '(RFC822)')
            for response_part in msg_data:
                if not isinstance(response_part, tuple): continue
                msg = email.message_from_bytes(response_part[1])
                subject = clean_subject(msg.get("Subject", ""))
                sender = msg.get("From", "")
                
                print(f"   -> Subject: {subject}")
                peer_asn = extract_peer_asn(subject)

                if peer_asn:
                    print(f"      [MATCH] Reply detected for AS{peer_asn}")
                    
                    # 1. Update JSON (Untuk Legacy / Backward Compatibility)
                    manual_list[peer_asn] = {
                        "status": "HANDLED_BY_REPLY",
                        "reply_from": str(sender),
                        "reply_time": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"),
                        "original_subject": subject
                    }
                    update_happened = True
                    
                    # 2. Update SQL (UNTUK SLA MANAGER BARU)
                    update_sql_reply(peer_asn)
                else:
                    print("      [SKIP] No Valid ASN found in subject.")

            try: mail.store(e_id, '+FLAGS', '\\Seen')
            except: pass

        if update_happened:
            save_manual_list(manual_list)

        mail.close(); mail.logout()

    except Exception as e:
        print(f"[IMAP ERROR] {e}")

if __name__ == "__main__":
    # Loop check tiap 60 detik
    while True:
        check_inbox()
        time.sleep(60)
