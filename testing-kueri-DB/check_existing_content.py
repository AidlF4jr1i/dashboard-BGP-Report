import psycopg2
import sys

# --- KONFIGURASI DB ---
DB_CONFIG = {
    "host": "10.160.222.187", "port": "5432",
    "database": "openbmp", "user": "openbmp", "password": "openbmp"
}

def check_existing_content():
    conn = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cursor = conn.cursor()

        print(f"\n{'='*110}")
        print(f"REPORT: EXISTING 'CONTENT' PEERS (AS153087)")
        print(f"Filter: Peer yang terdeteksi sebagai 'Content' di PeeringDB dan sesi ada di Router.")
        print(f"{'='*110}\n")

        print(f"{'ASN':<8} | {'ORG NAME':<30} | {'IP ADDRESS':<20} | {'IXP LOCATION':<25} | {'STATE':<10}")
        print("-" * 110)

        # QUERY LOGIC:
        # 1. Ambil data dari bgp_peers (Data Router)
        # 2. JOIN dengan pdb_exchange_peers (Data PeeringDB) berdasarkan ASN
        #    (Kita pakai ASN & Subnet matching agar akurat per IXP)
        # 3. Filter info_type = 'Content'
        
        query = """
        SELECT DISTINCT
            p.peer_as,              -- 0
            pdb.peer_name,          -- 1
            p.peer_addr,            -- 2
            pdb.ix_name,            -- 3
            p.state,                -- 4
            pdb.info_type           -- 5
        FROM bgp_peers p
        JOIN pdb_exchange_peers pdb 
            ON (p.peer_as = pdb.peer_asn)
        WHERE 
            -- Filter hanya yang tipe Content
            pdb.info_type = 'Content'
            
            -- Pastikan IP di router cocok dengan subnet IXP di PeeringDB
            -- (Supaya tidak double detect jika satu ASN ada di banyak IXP)
            AND (
                (p.isipv4 = true AND p.peer_addr <<= pdb.ix_prefix_v4)
                OR
                (p.isipv4 = false AND p.peer_addr <<= pdb.ix_prefix_v6)
            )
            
            -- Kita ingin lihat yang terkonfigurasi (UP atau DOWN)
            -- Hapus filter ini jika hanya ingin lihat yang UP saja
            -- AND p.state = 'up' 
            
        ORDER BY p.state DESC, pdb.peer_name ASC
        """

        cursor.execute(query)
        rows = cursor.fetchall()

        if rows:
            count = 0
            for row in rows:
                asn = row[0]
                name = row[1][:30] # Potong biar rapi
                ip = row[2]
                ixp = row[3][:25] if row[3] else "Unknown/Private"
                state = row[4]
                
                # Warnai output sederhana
                status_icon = "✅ UP" if state == 'up' else "🔻 DOWN"
                
                print(f"AS{asn:<6} | {name:<30} | {ip:<20} | {ixp:<25} | {status_icon}")
                count += 1
            
            print("-" * 110)
            print(f"TOTAL EXISTING CONTENT PEERS: {count}")
        else:
            print("[INFO] Tidak ditemukan peer dengan tipe 'Content'.")
            print("Kemungkinan database PeeringDB belum sync atau memang belum ada peering Content.")

        print(f"{'='*110}\n")

    except Exception as e:
        print(f"[ERROR] {e}")
    finally:
        if conn: conn.close()

if __name__ == "__main__":
    check_existing_content()
