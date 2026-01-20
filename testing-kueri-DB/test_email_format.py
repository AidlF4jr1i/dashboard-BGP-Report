import psycopg2
import json
import subprocess
import sys
import os
from datetime import datetime

# --- KONFIGURASI DEFAULT ---
# Gunakan ASN 133339 (CXC) sebagai contoh pengujian yang stabil
DEFAULT_TARGET_ASN = 133339
EMAIL_TUJUAN = "ajiaidil6@gmail.com"

# --- KONFIGURASI DB ---
DB_CONFIG = {
    "host": "10.160.222.187", 
    "port": "5432",
    "database": "openbmp", 
    "user": "openbmp", 
    "password": "openbmp"
}

def get_mock_details(asn):
    """Menyediakan data cadangan jika database tidak memiliki riwayat untuk ASN ini."""
    return [
        {
            "ixp": "OpenIXP / NiCE",
            "ver": "IPv4",
            "local": "218.100.36.204",
            "remote": "103.225.173.129",
            "org": "Mock Peering Partner"
        },
        {
            "ixp": "TCI-IX (Jakarta)",
            "ver": "IPv6",
            "local": "2404:2f80:10::89",
            "remote": "2401:91e0:1::1",
            "org": "Mock Peering Partner"
        }
    ]

def generate_test_email(target_asn, event_type="down"):
    conn = None
    # \u23f0 = ?
    print(f"\n\u23f0 --- MEMULAI TEST FORMAT EMAIL ({event_type.upper()}) ---")

    try:
        print(f"[*] Menghubungkan ke OpenBMP untuk mencari data AS{target_asn}...")
        conn = psycopg2.connect(**DB_CONFIG)
        cursor = conn.cursor()

        # QUERY V9.4 (SESSION-AWARE)
        # Mengambil detail teknis sesi (Local IP, Remote IP, IXP, Org)
        query = """
        SELECT DISTINCT
            p.peer_as,                                 -- 0
            l.timestamp,                               -- 1
            COALESCE(l.local_ip, p.local_ip) as local, -- 2
            p.peer_addr,                               -- 3
            x.ix_name,                                 -- 4
            p.isipv4,                                  -- 5
            ia.as_name,                                -- 6
            x.peer_name                                -- 7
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
        LIMIT 5
        """
        
        cursor.execute(query, (target_asn,))
        rows = cursor.fetchall()

        details_list = []
        seen_sessions = set()

        if not rows:
            print(f"[!] Data history tidak ditemukan di DB. Menggunakan Mock Data untuk pengujian format...")
            details_list = get_mock_details(target_asn)
            org_display = "Testing Organization"
        else:
            print(f"[+] Berhasil menemukan {len(rows)} record sesi di database.")
            for row in rows:
                local_ip = str(row[2]) if row[2] else "10.0.0.1"
                remote_ip = str(row[3])
                ip_ver = "IPv4" if row[5] else "IPv6"
                
                # Penentuan Lokasi / IXP
                location = row[4] if row[4] else "Private Peering / PNI"
                
                # Penentuan Nama Organisasi
                if row[6]:
                    org_name = row[6]
                elif row[7]:
                    org_name = row[7]
                else:
                    org_name = "Partner AS" + str(target_asn)
                
                org_display = org_name

                # Anti-Duplicate Session
                sig = f"{local_ip}-{remote_ip}"
                if sig not in seen_sessions:
                    details_list.append({
                        "ixp": location,
                        "ver": ip_ver,
                        "local": local_ip,
                        "remote": remote_ip,
                        "org": org_name
                    })
                    seen_sessions.add(sig)

        # Konversi ke JSON untuk dikirim ke worker
        details_json = json.dumps(details_list)

        print(f"[*] Persiapan eksekusi send_email_worker.py:")
        print(f"    - ASN       : {target_asn}")
        print(f"    - Target    : {EMAIL_TUJUAN}")
        print(f"    - Event     : {event_type}")
        print(f"    - Sessions  : {len(details_list)} link(s)")

        # Konfigurasi Flap Count
        simulated_count = "12" if event_type == "flapping" else "0"

        # Memanggil Script Utama (send_email_worker.py)
        # Pastikan path ini benar sesuai lokasi file Anda
        worker_path = "/home/noc/webhook-server/send_email_worker.py"
        
        cmd = [
            "python3", worker_path,
            str(target_asn),
            simulated_count,
            EMAIL_TUJUAN,
            details_json,
            event_type
        ]

        # Eksekusi Subprocess
        result = subprocess.run(cmd, capture_output=True, text=True)
        
        if result.returncode == 0:
            print(f"\n[SUCCESS] Script worker berhasil dipanggil.")
            print(f"[*] Silakan periksa inbox: {EMAIL_TUJUAN}")
        else:
            print(f"\n[ERROR] Worker gagal berjalan.")
            print(f"Detail Error: {result.stderr}")

    except Exception as e:
        print(f"\n[FATAL ERROR] {e}")

    finally:
        if conn:
            conn.close()
            print("[*] Koneksi database ditutup.")

if __name__ == "__main__":
    # Penggunaan: python3 tes_email_format.py <ASN> <MODE>
    # Contoh: python3 tes_email_format.py 133339 down
    
    target = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_TARGET_ASN
    mode = sys.argv[2] if len(sys.argv) > 2 else "down" 

    generate_test_email(target, mode)