import psycopg2
import sys

# --- KONFIGURASI DATABASE ---
DB_CONFIG = {
    "host": "10.160.222.187", "port": "5432",
    "database": "openbmp", "user": "openbmp", "password": "openbmp"
}

def check_ixp_data():
    conn = None
    try:
        print(f"[*] Menghubungkan ke Database...")
        conn = psycopg2.connect(**DB_CONFIG)
        
        # Gunakan CURSOR SERVER-SIDE (Bernama 'ixp_cursor')
        # Ini mencegah RAM meledak karena data tidak diload sekaligus
        cursor = conn.cursor(name='ixp_cursor') 
        
        # Query Cerdas: Mencocokkan IP Peer dengan Subnet IXP
        # Kita filter ASN 153087 (Perusahaan Anda) agar relevan dengan screenshot
        query = """
        SELECT 
            p.peer_as AS remote_asn,
            p.peer_addr AS remote_ip,
            l.local_ip AS local_ip,
            e.ix_name AS ixp_location
        FROM 
            peer_event_log l
        JOIN 
            bgp_peers p ON l.peer_hash_id = p.hash_id
        LEFT JOIN 
            pdb_exchange_peers e 
            ON (
                (p.isipv4 = true AND p.peer_addr <<= e.ix_prefix_v4) 
                OR 
                (p.isipv4 = false AND p.peer_addr <<= e.ix_prefix_v6)
            )
        WHERE 
            l.state = 'down'
        ORDER BY 
            l.timestamp DESC
        LIMIT 50;  -- Ambil 50 sampel saja untuk validasi
        """
        
        print("[*] Menjalankan Query Pencocokan IXP...")
        cursor.execute(query)
        
        print(f"\n{'REMOTE IP':<18} | {'LOCAL IP':<15} | {'ASN':<8} | {'LOKASI IXP (HASIL JOIN)'}")
        print("-" * 90)
        
        found_ixp = False
        
        # Fetch data per 10 baris (Hemat Memori)
        while True:
            rows = cursor.fetchmany(10)
            if not rows:
                break
                
            for row in rows:
                remote_ip = str(row[1])
                local_ip = str(row[2]) if row[2] else "-"
                asn = str(row[0])
                ixp_name = row[3]
                
                # Tampilkan Data
                if ixp_name:
                    found_ixp = True
                    display_ixp = f"[OK] {ixp_name}"
                else:
                    display_ixp = "[UNKNOWN] (Subnet tidak match)"
                
                print(f"{remote_ip:<18} | {local_ip:<15} | {asn:<8} | {display_ixp}")

        print("-" * 90)
        
        if found_ixp:
            print("\n✅ VALIDASI SUKSES: Database mengenali Lokasi IXP.")
            print("   Kita bisa lanjut update script monitoring.")
        else:
            print("\n❌ WARNING: Nama IXP tidak muncul.")
            print("   Kemungkinan data subnet IXP di tabel 'pdb_exchange_peers' belum lengkap.")

        cursor.close()

    except Exception as e:
        print(f"[ERROR] {e}")
    finally:
        if conn: conn.close()

if __name__ == "__main__":
    check_ixp_data()
