import psycopg2
import sys

# --- KONFIGURASI DATABASE ---
DB_CONFIG = {
    "host": "10.160.222.189",
    "port": "5432",
    "database": "openbmp",
    "user": "openbmp",
    "password": "openbmp"
}

def audit_emails():
    conn = None
    try:
        print(f"[*] Menghubungkan ke Database...")
        conn = psycopg2.connect(**DB_CONFIG)
        
        # Cursor
        cursor = conn.cursor(name='audit_cursor')
        
        # [UPDATE QUERY]
        # Menggunakan COALESCE untuk memilih nama terbaik yang tersedia
        # Urutan: Info ASN -> PeeringDB -> Router Name -> Unknown
        query = """
        SELECT 
            p.peer_as,
            COALESCE(
                MAX(ia.as_name),      -- Prioritas 1: Nama Resmi (Info ASN)
                MAX(e.peer_name),     -- Prioritas 2: Nama PeeringDB
                MAX(p.name),          -- Prioritas 3: Hostname Router
                'Unknown Name'        -- Fallback
            ) as final_name
        FROM 
            bgp_peers p
        LEFT JOIN 
            pdb_exchange_peers e ON p.peer_as = e.peer_asn
        LEFT JOIN
            info_asn ia ON p.peer_as = ia.asn  -- JOIN BARU
        WHERE 
            e.poc_noc_email IS NULL 
            OR e.poc_noc_email = ''
        GROUP BY 
            p.peer_as
        ORDER BY 
            p.peer_as ASC;
        """
        
        print("[*] Menjalankan Audit (Mencari ASN tanpa Email NOC)...")
        cursor.execute(query)
        
        # Header Output
        print(f"\n{'ASN':<10} | {'NAMA ORGANISASI / PEER'}")
        print("-" * 60)
        
        total_missing = 0
        
        while True:
            rows = cursor.fetchmany(50)
            if not rows:
                break
            
            for row in rows:
                asn = str(row[0])
                name = str(row[1])
                
                # Rapikan nama (hilangkan newline, batasi panjang)
                name = name.replace('\n', ' ').strip()[:45]
                
                print(f"{asn:<10} | {name}")
                total_missing += 1
                
        print("-" * 60)
        print(f"\n[KESIMPULAN] Ditemukan {total_missing} ASN yang tidak memiliki Email NOC.")
        print("SARAN: Segera lengkapi data kontak di tabel 'pdb_exchange_peers'.")
        
        cursor.close()

    except Exception as e:
        print(f"[ERROR] {e}")
    finally:
        if conn: conn.close()

if __name__ == "__main__":
    audit_emails()
