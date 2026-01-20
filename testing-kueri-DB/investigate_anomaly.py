import psycopg2
import sys

# --- CONFIG ---
DB_CONFIG = {
    "host": "10.160.222.187", "port": "5432",
    "database": "openbmp", "user": "openbmp", "password": "openbmp"
}

def investigate_asn(target_asn):
    conn = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cursor = conn.cursor()

        print(f"\n{'='*100}")
        print(f"???  ANOMALY INVESTIGATION: AS{target_asn}")
        print(f"{'='*100}")

        # 1. CEK TOTAL COUNT (Raw)
        query_count = "SELECT COUNT(*) FROM peer_event_log l JOIN bgp_peers p ON l.peer_hash_id = p.hash_id WHERE p.peer_as = %s AND l.state = 'down' AND l.timestamp > (NOW() - INTERVAL '7 days')"
        cursor.execute(query_count, (target_asn,))
        total = cursor.fetchone()[0]
        print(f"?? Total Raw 'DOWN' Logs (7 Days): {total}")
        print("-" * 100)

        # 2. LIHAT 20 LOG TERAKHIR (Untuk melihat pola waktu)
        print(f"{'TIMESTAMP':<30} | {'STATE':<10} | {'ERROR TEXT / INFO'}")
        print("-" * 100)

        query_detail = """
        SELECT 
            l.timestamp, 
            l.state, 
            COALESCE(l.error_text, 'No Error Text') as err
        FROM peer_event_log l 
        JOIN bgp_peers p ON l.peer_hash_id = p.hash_id 
        WHERE p.peer_as = %s 
        ORDER BY l.timestamp DESC 
        LIMIT 20
        """
        cursor.execute(query_detail, (target_asn,))
        rows = cursor.fetchall()

        for row in rows:
            ts = row[0]
            state = row[1]
            err = row[2]
            print(f"{str(ts):<30} | {state:<10} | {err}")

        print("-" * 100)
        
        # 3. ANALISIS SINGKAT
        if rows:
            t1 = rows[0][0]
            t2 = rows[1][0] if len(rows) > 1 else t1
            diff = (t1 - t2).total_seconds()
            print(f"??  Selisih waktu antar log terakhir: {int(abs(diff))} detik")
            
            if diff < 60:
                print("??  KESIMPULAN: Terdeteksi FLAPPING PARAH (Jeda detik).")
                print("    OpenBMP mencatat setiap kali sesi drop. Ini bukan bug dashboard,")
                print("    tapi memang networknya sangat tidak stabil.")
            else:
                print("??  KESIMPULAN: Jeda log cukup lama. Mungkin ada duplikasi log lain.")

    except Exception as e:
        print(f"[ERROR] {e}")
    finally:
        if conn: conn.close()

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 investigate_anomaly.py <ASN_YANG_ANEH>")
        # Default ke ASN terbanyak di grafik kamu (contoh AS20940)
        print("Defaulting to AS20940...")
        investigate_asn(20940)
    else:
        investigate_asn(sys.argv[1])