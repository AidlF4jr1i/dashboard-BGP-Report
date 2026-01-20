import psycopg2
from datetime import datetime

# --- KONFIGURASI DATABASE ---
DB_CONFIG = {
    "host": "10.160.222.187",
    "port": "5432",
    "database": "openbmp",
    "user": "openbmp",
    "password": "openbmp"
}

def fetch_24h_logs():
    conn = None
    try:
        print(f"[*] Menghubungkan ke Database...")
        conn = psycopg2.connect(**DB_CONFIG)
        cursor = conn.cursor()
        
        # QUERY: Ambil Data 24 Jam Terakhir (Tanpa Limit)
        query = """
        SELECT 
            peer_hash_id, 
            state, 
            timestamp
        FROM 
            peer_event_log
        WHERE 
            timestamp >= NOW() - INTERVAL '24 hours'
        ORDER BY 
            timestamp DESC;
        """
        
        print("[*] Mengeksekusi Query (24 Jam Terakhir - No Limit)...")
        cursor.execute(query)
        rows = cursor.fetchall()
        
        jumlah_data = len(rows)
        print(f"[*] Total Data Ditemukan: {jumlah_data} Baris\n")
        
        if jumlah_data > 0:
            # Header Tabel
            print(f"{'TIMESTAMP':<25} | {'STATE':<6} | {'PEER_HASH_ID'}")
            print("-" * 75)
            
            # Print Baris Data
            for row in rows:
                hash_id = str(row[0])
                state = str(row[1])
                # Format waktu string agar rapi
                ts = row[2].strftime("%Y-%m-%d %H:%M:%S")
                
                print(f"{ts:<25} | {state:<6} | {hash_id}")
                
            print("-" * 75)
            print(f"\n[INFO] Selesai menampilkan {jumlah_data} data.")
        else:
            print("[INFO] Tidak ada data log dalam 24 jam terakhir.")

    except Exception as e:
        print(f"[ERROR] {e}")
        
    finally:
        if conn: conn.close()

if __name__ == "__main__":
    fetch_24h_logs()
