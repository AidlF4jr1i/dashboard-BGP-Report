import psycopg2
import sys
from datetime import datetime

# --- KONFIGURASI DATABASE ---
DB_CONFIG = {
    "host": "10.160.222.187",
    "port": "5432",
    "database": "openbmp",
    "user": "openbmp",
    "password": "openbmp"
}

def analyze_asn(target_asn):
    conn = None
    try:
        print(f"[*] Menghubungkan ke Database... Menganalisis AS{target_asn}")
        conn = psycopg2.connect(**DB_CONFIG)
        cursor = conn.cursor()
        
        # QUERY DETEKTIF:
        # Mengelompokkan berdasarkan Pasangan IP (Kita vs Lawan)
        # Khusus untuk ASN yang diminta
        query = """
        SELECT 
            l.local_ip,         -- IP Kita (PT Telemedia)
            p.peer_addr,        -- IP Lawan (Meta/Target)
            COUNT(*) as jumlah_down,
            MAX(l.timestamp) as terakhir_kejadian
        FROM 
            peer_event_log l
        JOIN 
            bgp_peers p ON l.peer_hash_id = p.hash_id
        WHERE 
            p.peer_as = %s      -- Filter ASN sesuai input
            AND l.state = 'down' 
            AND l.timestamp >= NOW() - INTERVAL '24 hours'
        GROUP BY
            l.local_ip, p.peer_addr
        ORDER BY 
            jumlah_down DESC;
        """
        
        cursor.execute(query, (target_asn,))
        rows = cursor.fetchall()
        
        print(f"\n=== HASIL INVESTIGASI: AS{target_asn} (24 Jam Terakhir) ===")
        print(f"{'IP LOKAL (KITA)':<20} | {'IP REMOTE (LAWAN)':<20} | {'JUMLAH DOWN':<12} | {'TERAKHIR'}")
        print("-" * 80)
        
        if not rows:
            print("[INFO] Tidak ada data down untuk ASN ini dalam 24 jam terakhir.")
        else:
            for row in rows:
                local_ip = str(row[0]) if row[0] else "Unknown"
                remote_ip = str(row[1])
                count = str(row[2])
                last_time = row[3].strftime("%H:%M:%S")
                
                print(f"{local_ip:<20} | {remote_ip:<20} | {count:<12} | {last_time}")
        
        print("-" * 80)
        print("ANALISIS:")
        print("1. Jika 'JUMLAH DOWN' sangat tinggi, berarti link fisik/VLAN IP tersebut FLAPPING.")
        print("2. Jika ada IP Lokal 'Unknown', berarti data sesi BGP lama mungkin tidak lengkap.\n")

    except Exception as e:
        print(f"[ERROR] {e}")
    finally:
        if conn: conn.close()

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Gunakan perintah: python3 investigate_asn.py <NOMOR_ASN>")
        print("Contoh: python3 investigate_asn.py 32934")
    else:
        asn_input = sys.argv[1]
        analyze_asn(asn_input)
