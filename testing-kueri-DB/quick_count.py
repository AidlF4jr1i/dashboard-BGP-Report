import psycopg2
from datetime import datetime, timedelta

# --- KONFIGURASI DATABASE ---
DB_CONFIG = {
    "host": "10.160.222.187",
    "port": "5432",
    "database": "openbmp",
    "user": "openbmp",
    "password": "openbmp"
}

def analyze_24h_down():
    conn = None
    try:
        print(f"[*] Menghubungkan ke Database...")
        conn = psycopg2.connect(**DB_CONFIG)
        cursor = conn.cursor()
        
        # Query Agregasi (GROUP BY)
        # Menghitung jumlah kejadian down per ASN dalam 24 jam terakhir
        query = """
        SELECT 
            p.peer_as,
            COUNT(*) as total_down,
            MAX(l.timestamp) as last_seen,
            MIN(l.timestamp) as first_seen,
            e.poc_noc_email
        FROM 
            peer_event_log l
        JOIN 
            bgp_peers p ON l.peer_hash_id = p.hash_id
        LEFT JOIN 
            pdb_exchange_peers e ON p.peer_as = e.peer_asn
        WHERE 
            l.state = 'down' 
            AND l.timestamp >= NOW() - INTERVAL '24 hours'
        GROUP BY
            p.peer_as, e.poc_noc_email
        ORDER BY 
            total_down DESC;
        """
        
        print("[*] Mengambil dan menghitung data 24 jam terakhir...")
        cursor.execute(query)
        rows = cursor.fetchall()
        
        print(f"\n{'='*90}")
        print(f"{'ASN':<10} | {'COUNT (24H)':<12} | {'TERAKHIR DOWN':<20} | {'EMAIL NOC'}")
        print(f"{'-'*90}")
        
        if not rows:
            print("[INFO] Tidak ada data down dalam 24 jam terakhir.")
        else:
            for row in rows:
                asn = str(row[0])
                count = row[1]
                last_time = row[2].strftime("%H:%M:%S")
                email = row[4] if row[4] else "-"
                
                print(f"{asn:<10} | {count:<12} | {last_time:<20} | {email}")
        
        print(f"{'='*90}\n")

    except Exception as e:
        print(f"[ERROR] {e}")
    finally:
        if conn: conn.close()

if __name__ == "__main__":
    analyze_24h_down()
