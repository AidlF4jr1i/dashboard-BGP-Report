import psycopg2
import json
import os
import tabulate

# --- KONFIGURASI DATABASE REMOTE ---
DB_REMOTE = {
    "host": "10.160.222.187", "port": "5432",
    "database": "openbmp", "user": "openbmp", "password": "openbmp"
}

# --- DATA HARDCODED (DARI KONFIGURASI KAMU) ---
# 1. Private Peer (HSP & LA dari config Juniper)
PRIVATE_PEER_IPS = {
    "103.134.185.20", "2404:2f80:10::89",  # RS-HSP
    "36.37.107.181",  "2400:8000:2600::4d" # RS-LA
}

# 2. Manual Mapping (Dari file send_email_worker.py kamu)
MANUAL_IXP_MAPPING = {
    "218.100.36.204": "OpenIXP / NiCE"
}

def check_ixp_coverage():
    conn = None
    try:
        print("\n[*] Menghubungkan ke Database Remote (OpenBMP)...")
        conn = psycopg2.connect(**DB_REMOTE)
        cursor = conn.cursor()

        # Query hanya mengambil IP dan Nama dari DB (Smart Match)
        query = """
        SELECT 
            p.peer_as,
            p.peer_addr,
            COALESCE(ia.as_name, 'Unknown Name'),
            x.ix_name
        FROM bgp_peers p
        LEFT JOIN info_asn ia ON p.peer_as = ia.asn
        LEFT JOIN pdb_exchange_peers x 
            ON p.peer_as = x.peer_asn 
            AND (
                (p.isipv4 = true AND p.peer_addr::inet <<= x.ix_prefix_v4::cidr) 
                OR 
                (p.isipv4 = false AND p.peer_addr::inet <<= x.ix_prefix_v6::cidr)
            )
        WHERE p.state = 'up'
        ORDER BY p.peer_as ASC;
        """

        print("[*] Mengambil data dan Mencocokkan dengan WhiteList...")
        cursor.execute(query)
        rows = cursor.fetchall()
        
        table_data = []
        
        count_db_ok = 0
        count_private = 0
        count_manual = 0
        count_unknown = 0
        
        unknown_list = []

        for row in rows:
            asn = str(row[0])
            ip = row[1]
            name = (row[2][:25] + '..') if len(row[2]) > 25 else row[2]
            db_ixp = row[3] # Hasil deteksi SQL
            
            final_source = ""
            final_ixp_name = ""
            status = ""

            # LOGIKA PENENTUAN SUMBER DATA
            if db_ixp:
                final_ixp_name = db_ixp
                final_source = "DATABASE (Auto)"
                status = "✅ OK"
                count_db_ok += 1
            
            elif ip in PRIVATE_PEER_IPS:
                final_ixp_name = "Private Interconnection"
                final_source = "CONFIG (Private)"
                status = "🔒 PRIV"
                count_private += 1
                
            elif ip in MANUAL_IXP_MAPPING:
                final_ixp_name = MANUAL_IXP_MAPPING[ip]
                final_source = "CONFIG (Manual)"
                status = "🔧 MAN"
                count_manual += 1
                
            else:
                final_ixp_name = "UNKNOWN LOCATION"
                final_source = "MISSING"
                status = "❌ NULL"
                count_unknown += 1
                unknown_list.append([asn, ip, name])

            # Kita tampilkan di tabel jika statusnya BUKAN DATABASE (Auto)
            # Agar kita fokus pada pengecualian
            if status != "✅ OK":
                table_data.append([asn, ip, name, final_ixp_name, final_source])

        print(f"\n--- DETAIL PEER NON-DATABASE ---")
        headers = ["ASN", "IP Peer", "Name", "Detected Location", "Source"]
        print(tabulate.tabulate(table_data, headers=headers, tablefmt="simple"))
        
        print(f"\n[STATISTIK DETEKSI LOKASI]")
        print(f"1. Terdeteksi Otomatis (SQL Smart) : {count_db_ok}")
        print(f"2. Terdeteksi Private (Config)     : {count_private}")
        print(f"3. Terdeteksi Manual (Config)      : {count_manual}")
        print(f"4. Benar-benar Unknown             : {count_unknown}")
        print(f"---------------------------------------------")
        print(f"TOTAL PEER UP                      : {len(rows)}")

        if count_unknown > 0:
            print(f"\n⚠️ ADA {count_unknown} PEER YANG LOKASINYA TIDAK DIKENALI!")
            print("Silakan tambahkan IP berikut ke 'MANUAL_IXP_MAPPING' di script sla_manager.py:")
            print("-" * 60)
            for item in unknown_list:
                print(f'"{item[1]}": "NAMA_IXP_DISINI", # AS{item[0]} - {item[2]}')
            print("-" * 60)
        else:
            print("\n✅ SEMPURNA! Semua IP Peer berhasil dikenali lokasinya (Baik via DB, Private, atau Manual).")

    except Exception as e:
        print(f"[ERROR] {e}")
    finally:
        if conn: conn.close()

if __name__ == "__main__":
    check_ixp_coverage()
