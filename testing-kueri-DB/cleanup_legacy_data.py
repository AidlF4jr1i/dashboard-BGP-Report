import psycopg2
import sys
from datetime import datetime

# --- KONFIGURASI DATABASE REMOTE (Sumber Data Asli - OpenBMP) ---
DB_CONFIG = {
    "host": "10.160.222.187", 
    "port": "5432",
    "database": "openbmp", 
    "user": "openbmp", 
    "password": "openbmp"
}

# --- KONFIGURASI DATABASE LOKAL (Target Pembersihan - NOC Dashboard) ---
DB_LOCAL = {
    "host": "127.0.0.1", 
    "port": "5432",
    "database": "noc_dashboard", 
    "user": "noc", 
    "password": "admin1234"
}

def get_bmp_inventory():
    """
    Mengambil seluruh daftar sesi yang dikenal oleh OpenBMP (baik UP maupun DOWN)
    untuk mencocokkan total populasi sesi yang seharusnya dipantau.
    """
    inventory = {}
    print("[1/4] Mengambil inventori sesi penuh dari OpenBMP...")
    try:
        with psycopg2.connect(**DB_CONFIG) as conn:
            with conn.cursor() as cur:
                # Ambil semua peer yang pernah terlihat berinteraksi dengan local_asn kita
                cur.execute("""
                    SELECT DISTINCT peer_as, peer_addr, state 
                    FROM bgp_peers 
                    WHERE local_asn = 153087 
                      AND peer_as <> 153087
                """)
                rows = cur.fetchall()
                for asn, ip, state in rows:
                    asn_str = str(asn)
                    if asn_str not in inventory:
                        inventory[asn_str] = []
                    inventory[asn_str].append({
                        "ip": str(ip),
                        "state": state
                    })
        print(f"[INFO] Ditemukan {len(rows)} sesi di router.")
        return inventory
    except Exception as e:
        print(f"[ERROR BMP] Gagal akses OpenBMP: {e}")
        sys.exit(1)

def perform_deep_cleanup():
    inventory = get_bmp_inventory()
    valid_session_keys = set() # Untuk melacak sesi yang sah (ASN|IP)
    
    print("[2/4] Memulai sinkronisasi dan pembersihan sesi (monitoring_state)...")
    try:
        with psycopg2.connect(**DB_LOCAL) as conn:
            with conn.cursor() as cur:
                
                # --- A. PENANGANAN DATA 0.0.0.0 DAN UPDATE SESI AKTIF ---
                for asn, sessions in inventory.items():
                    for sess in sessions:
                        ip = sess['ip']
                        state = sess['state']
                        valid_session_keys.add(f"{asn}|{ip}")
                        
                        # Masukkan atau Update data sesi ke database lokal
                        # Ini otomatis akan 'menambal' data yang tadinya 0.0.0.0
                        cur.execute("""
                            INSERT INTO monitoring_state (asn, remote_ip, current_state, last_checked)
                            VALUES (%s, %s, %s, NOW())
                            ON CONFLICT (asn, remote_ip) DO UPDATE 
                            SET last_checked = NOW(),
                                current_state = EXCLUDED.current_state
                        """, (asn, ip, state))

                # --- B. PEMBERSIHAN DATA 'GHOST' / ORPHAN ---
                # Hapus data yang ada di lokal tapi TIDAK ada di inventori BMP (router)
                cur.execute("SELECT asn, remote_ip FROM monitoring_state")
                local_data = cur.fetchall()
                deleted_count = 0
                
                for l_asn, l_ip in local_data:
                    key = f"{l_asn}|{l_ip}"
                    if key not in valid_session_keys:
                        # Jika sesi 0.0.0.0 ditemukan dan ASN-nya punya IP valid di inventori,
                        # maka 0.0.0.0 sudah tidak diperlukan lagi.
                        if l_ip == '0.0.0.0' or key not in valid_session_keys:
                            cur.execute("DELETE FROM monitoring_state WHERE asn = %s AND remote_ip = %s", (l_asn, l_ip))
                            deleted_count += 1
                
                print(f"[OK] Sesi Orphan dibersihkan: {deleted_count} record.")

                # --- C. MEMBERSIHKAN LOG HISTORIS (unknown) ---
                print("[3/4] Memperbaiki label 'unknown' pada tabel log...")
                for table in ['recovery_logs', 'flapping_logs']:
                    cur.execute(f"SELECT DISTINCT asn FROM {table} WHERE remote_ip = 'unknown'")
                    asns_to_fix = cur.fetchall()
                    
                    for (asn_fix,) in asns_to_fix:
                        asn_fix_str = str(asn_fix)
                        if asn_fix_str in inventory:
                            # Gunakan IP pertama yang terdaftar di inventori untuk ASN tersebut
                            target_ip = inventory[asn_fix_str][0]['ip']
                            cur.execute(f"UPDATE {table} SET remote_ip = %s WHERE asn = %s AND remote_ip = 'unknown'", (target_ip, asn_fix))
                            print(f"[OK] {table}: AS{asn_fix} diperbarui ke {target_ip}")

            conn.commit()
            print("[4/4] Sinkronisasi selesai. Database lokal kini bersih dan akurat.")
            
    except Exception as e:
        print(f"[ERROR LOCAL] Gagal proses database lokal: {e}")
        sys.exit(1)

if __name__ == "__main__":
    print("======================================================")
    print("   NOC DATABASE DEEP CLEANUP & RECONCILE V9.1")
    print("======================================================")
    perform_deep_cleanup()
