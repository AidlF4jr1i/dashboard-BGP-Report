import psycopg2

# --- CONFIG ---
DB_REMOTE = { "host": "10.160.222.187", "port": "5432", "database": "openbmp", "user": "openbmp", "password": "openbmp" }
TARGET_ASN = "14061"

def debug_openbmp():
    print(f"\n=== ?? INVESTIGASI SKEMA & DATA AS{TARGET_ASN} ===")
    conn = None
    try:
        conn = psycopg2.connect(**DB_REMOTE)
        cur = conn.cursor()
        
        # 1. CEK STRUKTUR TABEL (Mencegah Error 'Column not exist')
        print("[*] Memeriksa daftar kolom di tabel 'bgp_peers'...")
        cur.execute("""
            SELECT column_name 
            FROM information_schema.columns 
            WHERE table_name = 'bgp_peers' 
            AND column_name IN ('peer_as', 'remote_as', 'peer_addr', 'local_ip');
        """)
        cols = cur.fetchall()
        print(f"    -> Kolom yang tersedia: {[c[0] for c in cols]}")

        # 2. CARI ASN DI bgp_peers (Pencarian Luas)
        print(f"\n[*] Mencari AS{TARGET_ASN} di tabel 'bgp_peers'...")
        # Kita gunakan peer_as karena ini yang sukses di monitor-service
        cur.execute("SELECT peer_addr, local_ip, hash_id FROM bgp_peers WHERE peer_as = %s", (TARGET_ASN,))
        peers = cur.fetchall()
        
        if peers:
            for p in peers:
                print(f"    ? DITEMUKAN: Remote IP: {p[0]} | Local IP: {p[1]} | Hash: {p[2]}")
        else:
            print(f"    ? TIDAK ADA di bgp_peers. Mencoba cari di log history...")
            
            # 3. CARI DI peer_event_log (Jika session sudah dihapus dari tabel peers)
            cur.execute("""
                SELECT l.local_ip, p.peer_addr, l.timestamp 
                FROM peer_event_log l
                JOIN bgp_peers p ON l.peer_hash_id = p.hash_id
                WHERE p.peer_as = %s 
                ORDER BY l.timestamp DESC LIMIT 1
            """, (TARGET_ASN,))
            log = cur.fetchone()
            if log:
                print(f"    ? DITEMUKAN DI LOG: Local: {log[0]} | Remote: {log[1]} | Terakhir: {log[2]}")
            else:
                print(f"    ? DATA BENAR-BENAR HILANG dari OpenBMP.")

        cur.close()
    except Exception as e:
        print(f"? ERROR: {e}")
    finally:
        if conn: conn.close()

if __name__ == "__main__":
    debug_openbmp()