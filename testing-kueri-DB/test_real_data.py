import psycopg2
import sys

# --- KONFIGURASI DATABASE ---
DB_HOST = "10.160.222.187"
DB_PORT = "5432"
DB_NAME = "openbmp"
DB_USER = "openbmp"
DB_PASS = "openbmp"

def test_query():
    conn = None
    try:
        print(f"[*] Menghubungkan ke Database {DB_HOST}...")
        conn = psycopg2.connect(
            host=DB_HOST, port=DB_PORT, database=DB_NAME, user=DB_USER, password=DB_PASS
        )
        cursor = conn.cursor()
        print("[SUCCESS] Koneksi Berhasil.\n")

        # =================================================================
        # QUERY JOIN KOMPLEKS
        # Mengambil Data Down + ASN + Email dalam satu tarikan napas
        # =================================================================
        query = """
        SELECT 
            l.timestamp,        -- Waktu Kejadian
            p.peer_as,          -- Nomor ASN (Hasil Join)
            p.peer_addr,        -- IP Address Peer
            l.state,            -- Status (up/down)
            e.poc_noc_email     -- Email NOC (Hasil Join ke tabel Exchange)
        FROM 
            peer_event_log l
        JOIN 
            bgp_peers p ON l.peer_hash_id = p.hash_id
        LEFT JOIN 
            pdb_exchange_peers e ON p.peer_as = e.peer_asn
        WHERE 
            l.state = 'down'    -- FOKUS HANYA YANG DOWN
        ORDER BY 
            l.timestamp DESC
        LIMIT 10;               -- Ambil 10 sampel terbaru saja
        """

        print("[*] Menjalankan Query Data Down & Email...")
        cursor.execute(query)
        rows = cursor.fetchall()

        print(f"[*] Ditemukan {len(rows)} data event 'down' terbaru:\n")
        
        print(f"{'WAKTU':<25} | {'ASN':<8} | {'IP PEER':<15} | {'EMAIL NOC'}")
        print("-" * 80)

        found_email = False
        
        for row in rows:
            timestamp = str(row[0])
            asn = row[1]
            ip = str(row[2])
            # state = row[3] (Pasti down, tidak perlu diprint)
            email = row[4]

            # Handling jika email kosong (None)
            email_display = email if email else "[TIDAK ADA EMAIL]"
            
            if email:
                found_email = True

            print(f"{timestamp:<25} | {asn:<8} | {ip:<15} | {email_display}")

        print("-" * 80)
        
        # --- KESIMPULAN ---
        print("\n=== ANALISIS DATA ===")
        if not rows:
            print("❌ TIDAK ADA DATA DOWN. Mungkin database bersih atau query salah.")
        else:
            print("✅ Data DOWN berhasil diambil (Relasi Log <-> Peers sukses).")
            
            if found_email:
                print("✅ Email NOC ditemukan untuk beberapa ASN (Relasi Peers <-> Exchange sukses).")
            else:
                print("⚠️  Email NOC semuanya [TIDAK ADA].")
                print("   Kemungkinan: Tabel 'pdb_exchange_peers' belum lengkap atau tidak ada ASN yang cocok.")

    except Exception as e:
        print(f"[CRITICAL ERROR] {e}")
    finally:
        if conn: conn.close()

if __name__ == "__main__":
    test_query()
