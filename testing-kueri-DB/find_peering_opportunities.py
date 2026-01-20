import psycopg2
import requests
import sys
import ipaddress
import json  # <--- WAJIB IMPORT INI
import os
from datetime import datetime

# --- KONFIGURASI DB ---
DB_CONFIG = {
    "host": "10.160.222.187", "port": "5432",
    "database": "openbmp", "user": "openbmp", "password": "openbmp"
}

# --- CONFIG API ---
PEERINGDB_API_URL = "https://www.peeringdb.com/api/net"

# --- OUTPUT FILE (JEMBATAN KE DASHBOARD) ---
OUTPUT_JSON_FILE = "/home/noc/shared-data/peering_candidates.json"

# --- DATA ASET PT TELEMEDIA ---
MY_IXP_IPS = {
    "AIX":            {"v4": "43.254.82.173",   "v6": "2401:91e0:31::1530:87:1"},
    "CENTRO-IX":      {"v4": "103.138.70.85",   "v6": "2404:ce40:3::23"},
    "CXC Jakarta":    {"v4": "103.225.173.180", "v6": "2400:9c80:0:173::1530:87"},
    "IIX-Jakarta":    {"v4": "123.108.9.16",    "v6": "2001:7fa:2:5::110"},
    "IIX-Sumsel":     {"v4": "103.225.185.185", "v6": "2001:7fa:2:14:7597::7597"},
    "JKT-IX":         {"v4": "119.11.184.238",  "v6": "2404:c8:0:a:0:13:8814:1"},
    "MONICA IX":      {"v4": "103.142.207.6",   "v6": "2403:eec0:1:1::8428:6"},
    "ODIX Omadata":   {"v4": "218.100.74.92",   "v6": "2403:1a00::92"},
    "OpenIXP / NiCE": {"v4": "218.100.36.204",  "v6": "2001:7fa:f::23c"},
    "SGIX":           {"v4": "103.16.103.57",   "v6": "2001:de8:12:100::103:57"}
}

def get_db_data():
    conn = None
    existing_sessions = set() 
    existing_sessions_detail = set() 
    potential_peers = [] 

    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cursor = conn.cursor()

        print("[-] Mengambil data Existing BGP Sessions (Router)...")
        cursor.execute("SELECT peer_as, peer_addr FROM bgp_peers WHERE state = 'up'")
        for row in cursor.fetchall():
            existing_sessions.add(row[0]) 
            existing_sessions_detail.add((row[0], str(row[1])))

        print("[-] Mengambil data Potential Neighbors (Subnet Scan v4 & v6)...")
        query = """
        SELECT peer_asn, peer_name, peer_ipv4, peer_ipv6, ix_name, ix_prefix_v4, ix_prefix_v6
        FROM pdb_exchange_peers 
        WHERE peer_asn != 153087 
        AND (peer_ipv4 IS NOT NULL OR peer_ipv6 IS NOT NULL)
        """
        cursor.execute(query)
        rows = cursor.fetchall()

        for row in rows:
            asn, name, ip_v4, ip_v6, ix_name, pfx_v4, pfx_v6 = row
            
            my_conf = None
            for key_ix, val_ips in MY_IXP_IPS.items():
                if key_ix.lower() in ix_name.lower() or ix_name.lower() in key_ix.lower():
                    my_conf = val_ips
                    break
            
            if not my_conf: continue

            # CHECK IPv4
            if ip_v4 and pfx_v4 and "v4" in my_conf:
                try:
                    net_v4 = ipaddress.ip_network(pfx_v4, strict=False)
                    if ipaddress.ip_address(my_conf["v4"]) in net_v4 and ipaddress.ip_address(str(ip_v4)) in net_v4:
                        potential_peers.append({
                            "asn": asn, "name": name, 
                            "ip": str(ip_v4), "ver": "IPv4",
                            "ixp": ix_name, "my_ip_interface": my_conf["v4"]
                        })
                except: pass

            # CHECK IPv6
            if ip_v6 and pfx_v6 and "v6" in my_conf:
                try:
                    net_v6 = ipaddress.ip_network(pfx_v6, strict=False)
                    if ipaddress.ip_address(my_conf["v6"]) in net_v6 and ipaddress.ip_address(str(ip_v6)) in net_v6:
                        potential_peers.append({
                            "asn": asn, "name": name, 
                            "ip": str(ip_v6), "ver": "IPv6",
                            "ixp": ix_name, "my_ip_interface": my_conf["v6"]
                        })
                except: pass

    except Exception as e:
        print(f"[DB ERROR] {e}")
    finally:
        if conn: conn.close()
    
    return existing_sessions, existing_sessions_detail, potential_peers

def filter_content_via_api(potential_peers):
    all_asns = list(set([p['asn'] for p in potential_peers]))
    content_asns = set()
    
    print(f"[*] Mengecek Tipe Bisnis untuk {len(all_asns)} ASN via PeeringDB API...")
    
    batch_size = 50
    for i in range(0, len(all_asns), batch_size):
        batch = all_asns[i:i + batch_size]
        asn_string = ",".join(map(str, batch))
        
        try:
            url = f"{PEERINGDB_API_URL}?asn__in={asn_string}"
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200:
                data = resp.json().get('data', [])
                for item in data:
                    if item['info_type'] == 'Content':
                        content_asns.add(item['asn'])
        except Exception as e:
            print(f"[API ERROR] {e}")
            
    return content_asns

def generate_report(existing_asns, existing_details, potential, content_asns):
    p1_leads = [] # Expansion
    p2_leads = [] # New Acquisition
    
    for peer in potential:
        asn = peer['asn']
        if asn not in content_asns: continue
            
        is_session_up = (asn, peer['ip']) in existing_details
        if is_session_up: continue 

        # Add Timestamp
        peer['scanned_at'] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if asn in existing_asns:
            p1_leads.append(peer)
        else:
            p2_leads.append(peer)
            
    return p1_leads, p2_leads

# --- FUNGSI UTAMA YANG BERBEDA DARI VERSI LAMA ---
def save_to_json(p1, p2):
    """
    Simpan hasil temuan ke file JSON agar bisa dibaca oleh Web Dashboard.
    """
    data = {
        "last_update": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"),
        "total_expansion": len(p1),
        "total_new": len(p2),
        "priority_1": p1,
        "priority_2": p2
    }
    
    try:
        with open(OUTPUT_JSON_FILE, 'w') as f:
            json.dump(data, f, indent=4)
        print(f"\n[SUCCESS] Data peluang tersimpan di: {OUTPUT_JSON_FILE}")
        print(f"Detail: {len(p1)} Expansion, {len(p2)} New Leads.")
    except Exception as e:
        print(f"[ERROR] Gagal menyimpan JSON: {e}")

if __name__ == "__main__":
    print("--- STARTING PEERING OPPORTUNITY SCAN ---")
    ex_asns, ex_details, pot_peers = get_db_data()
    
    if not pot_peers:
        print("[!] Tidak ada neighbor satu subnet yang ditemukan.")
        sys.exit()
        
    content_asns = filter_content_via_api(pot_peers)
    p1, p2 = generate_report(ex_asns, ex_details, pot_peers, content_asns)
    
    # EKSEKUSI SIMPAN JSON
    save_to_json(p1, p2)