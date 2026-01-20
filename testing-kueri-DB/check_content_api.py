import psycopg2
import requests
import sys

# --- KONFIGURASI DB LOKAL ---
DB_CONFIG = {
    "host": "10.160.222.187", "port": "5432",
    "database": "openbmp", "user": "openbmp", "password": "openbmp"
}

# --- KONFIGURASI API ---
PEERINGDB_API_URL = "https://www.peeringdb.com/api/net"

def get_local_peers():
    """Mengambil daftar ASN dan IP Peer dari Database Lokal"""
    peers = {}
    conn = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cursor = conn.cursor()
        
        # Ambil ASN, Nama (dari DB Lokal), IP, dan Status
        query = """
        SELECT DISTINCT 
            p.peer_as, 
            p.name, 
            p.peer_addr, 
            p.state 
        FROM bgp_peers p
        WHERE p.state = 'up'  -- Kita cek yang UP dulu
        """
        
        cursor.execute(query)
        rows = cursor.fetchall()
        
        for row in rows:
            asn = row[0]
            # Simpan data lokal
            peers[asn] = {
                "local_name": row[1] if row[1] else "Unknown",
                "ip": row[2],
                "state": row[3],
                "pdb_type": "Unknown" # Nanti diisi dari API
            }
            
    except Exception as e:
        print(f"[DB ERROR] {e}")
    finally:
        if conn: conn.close()
    
    return peers

def enrich_with_peeringdb(peers_dict):
    """Menembak API PeeringDB untuk mendapatkan Info Type"""
    asn_list = list(peers_dict.keys())
    
    if not asn_list:
        return

    print(f"[*] Menghubungi PeeringDB API untuk {len(asn_list)} ASN...")

    # PeeringDB API support filtering multiple ASN: ?asn__in=123,456,789
    # Kita pecah jadi batch kecil (misal 50 ASN per request) agar URL tidak kepanjangan
    batch_size = 50
    
    for i in range(0, len(asn_list), batch_size):
        batch = asn_list[i:i + batch_size]
        asn_string = ",".join(map(str, batch))
        
        try:
            url = f"{PEERINGDB_API_URL}?asn__in={asn_string}"
            response = requests.get(url, timeout=10)
            
            if response.status_code == 200:
                data = response.json().get('data', [])
                for item in data:
                    remote_asn = item['asn']
                    info_type = item['info_type'] # Content, ISP, Cable/DSL, etc
                    
                    if remote_asn in peers_dict:
                        peers_dict[remote_asn]['pdb_type'] = info_type
                        # Update nama juga biar lebih resmi dari PeeringDB
                        peers_dict[remote_asn]['real_name'] = item['name']
            else:
                print(f"[API ERROR] Status Code: {response.status_code}")
                
        except Exception as e:
            print(f"[API ERROR] {e}")

def main():
    # 1. Ambil Data Lokal
    print("[-] Mengambil data peer dari Router/OpenBMP...")
    peers = get_local_peers()
    
    if not peers:
        print("[!] Tidak ada peer yang ditemukan (atau DB kosong).")
        return

    # 2. Perkaya dengan API PeeringDB
    enrich_with_peeringdb(peers)

    # 3. Tampilkan Hasil Filter
    print(f"\n{'='*120}")
    print(f"REPORT: REAL CONTENT PEERS (Source: PeeringDB API)")
    print(f"{'='*120}\n")
    print(f"{'ASN':<8} | {'TYPE':<15} | {'NAME (PeeringDB)':<35} | {'IP ADDRESS':<20} | {'STATE'}")
    print("-" * 120)

    count_content = 0
    
    # Urutkan berdasarkan tipe agar yang 'Content' kumpul
    sorted_peers = sorted(peers.items(), key=lambda x: x[1]['pdb_type'])

    for asn, data in sorted_peers:
        p_type = data['pdb_type']
        
        # FILTER HANYA CONTENT
        # (Kalau mau lihat semua, hapus if ini)
        if p_type == "Content":
            real_name = data.get('real_name', data['local_name'])[:35]
            ip = data['ip']
            state = data['state']
            
            print(f"AS{asn:<6} | {p_type:<15} | {real_name:<35} | {ip:<20} | {state}")
            count_content += 1
    
    print("-" * 120)
    print(f"TOTAL CONTENT PEERS FOUND: {count_content}")
    print(f"{'='*120}\n")

if __name__ == "__main__":
    main()
