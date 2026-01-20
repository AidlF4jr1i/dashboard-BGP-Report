import psycopg2
import json
import sys
import requests
from datetime import datetime

# --- KONFIGURASI DEFAULT ---
DEFAULT_TARGET_ASN = 4800

# email target (akan diteruskan ke webhook -> alert_handler -> send_email_worker)
EMAIL_TUJUAN = "ajiaidil6@gmail.com"

# --- KONFIGURASI DB ---
DB_CONFIG = {
    "host": "10.160.222.187", "port": "5432",
    "database": "openbmp", "user": "openbmp", "password": "openbmp"
}

# --- WEBHOOK ENDPOINT (untuk uji Checkpoint 2) ---
WEBHOOK_URL = "http://localhost:9000/hooks/bgp-notification"

def fetch_sample_details(target_asn: int):
    """
    Ambil sample detail REAL dari DB untuk dimasukkan ke payload.
    """
    conn = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cursor = conn.cursor()

        # Ambil data paling baru (tidak harus down saja supaya file ini bisa dipakai kapan saja)
        query = """
        SELECT DISTINCT
            p.peer_as,          -- 0
            l.timestamp,        -- 1
            COALESCE(l.local_ip, p.local_ip) as local_ip, -- 2
            p.peer_addr,        -- 3
            x.ix_name,          -- 4
            p.isipv4,           -- 5
            ia.as_name,         -- 6
            x.peer_name         -- 7
        FROM 
            peer_event_log l
        JOIN 
            bgp_peers p ON l.peer_hash_id = p.hash_id
        LEFT JOIN
            pdb_exchange_peers x 
            ON (x.peer_asn = p.peer_as AND ((p.isipv4 = true AND p.peer_addr <<= x.ix_prefix_v4) OR (p.isipv4 = false AND p.peer_addr <<= x.ix_prefix_v6)))
        LEFT JOIN
            info_asn ia ON p.peer_as = ia.asn
        WHERE 
            p.peer_as = %s
        ORDER BY 
            l.timestamp DESC
        LIMIT 8
        """
        cursor.execute(query, (target_asn,))
        rows = cursor.fetchall()

        if not rows:
            return []

        details_list = []
        seen = set()

        for row in rows:
            local_ip = str(row[2]) if row[2] else "Unknown"
            remote_ip = str(row[3]) if row[3] else "Unknown"
            ip_ver = "IPv4" if row[5] else "IPv6"

            ixp_name = row[4] if row[4] else "Unknown Location"

            as_name = row[6]
            peer_name = row[7]
            if as_name:
                org_name = as_name
            elif peer_name:
                org_name = peer_name
            else:
                org_name = "Partner"

            sig = f"{local_ip}-{remote_ip}-{ip_ver}-{ixp_name}"
            if sig in seen:
                continue

            details_list.append({
                "ixp": ixp_name,
                "ver": ip_ver,
                "local": local_ip,
                "remote": remote_ip,
                "org": org_name
            })
            seen.add(sig)

        return details_list

    finally:
        if conn:
            conn.close()


def send_payload_to_webhook(asn: int, event_type: str, details_list: list):
    """
    Kirim payload ke webhook server supaya alert_handler.sh dieksekusi.
    Ini yang benar-benar menguji Checkpoint 2:
    - WA filter by event_type
    - Telegram & Email template by event_type
    - webhook_run.log bertambah
    """
    details_json = json.dumps(details_list, ensure_ascii=False)

    # CHECKPOINT 2: count yang realistis untuk pengujian
    # - down: pakai hold duration 120 detik (simulasi)
    # - recovery: pakai hold duration 120 detik (simulasi)
    # - flapping: pakai threshold 10 (atau 15 jika mau)
    if event_type == "flapping":
        simulated_count = 10
    elif event_type in ("down", "recovery"):
        simulated_count = 120
    else:
        simulated_count = 0

    payload = {
        "asn": str(asn),
        "count": simulated_count,
        "email_target": EMAIL_TUJUAN,
        "details_json": details_json,
        "event_type": event_type
    }

    print("\n--- TEST WEBHOOK CHECKPOINT 2 ---")
    print(f"Time       : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Target ASN : {asn}")
    print(f"Event Type : {event_type}")
    print(f"Count      : {simulated_count}")
    print(f"Email To   : {EMAIL_TUJUAN}")
    print(f"Webhook    : {WEBHOOK_URL}")
    print(f"Details    : {len(details_list)} entries")

    try:
        r = requests.post(WEBHOOK_URL, json=payload, timeout=10)
        print(f"[HTTP] Status: {r.status_code}")
        if r.text.strip():
            print(f"[HTTP] Body  : {r.text[:300]}")
        print("[DONE] Sekarang cek:")
        print("  1) /home/noc/webhook-server/webhook_run.log")
        print("  2) Telegram group")
        print("  3) Email inbox")
        print("  4) WhatsApp (hanya jika event_type=down)")
    except Exception as e:
        print(f"[ERROR] gagal POST ke webhook: {e}")


def main():
    # Cara pakai:
    # python3 test_email_format.py <ASN> <MODE>
    # MODE: down / recovery / flapping
    target = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_TARGET_ASN
    mode = sys.argv[2].lower() if len(sys.argv) > 2 else "down"

    if mode not in ("down", "recovery", "flapping"):
        print("Mode invalid. Gunakan: down / recovery / flapping")
        sys.exit(1)

    details_list = fetch_sample_details(target)

    # Kalau DB kosong, tetap bisa test dengan dummy
    if not details_list:
        details_list = [{
            "ixp": "Unknown Location",
            "ver": "IPv4",
            "local": "Unknown",
            "remote": "Unknown",
            "org": "Partner"
        }]

    send_payload_to_webhook(target, mode, details_list)


if __name__ == "__main__":
    main()
