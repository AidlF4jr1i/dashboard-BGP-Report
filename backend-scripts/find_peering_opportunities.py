import psycopg2
import requests
import sys
import ipaddress
import json
import os
from datetime import datetime

# --- KONFIGURASI DB ---
DB_REMOTE = {
    "host": "10.160.222.189", "port": "5432",
    "database": "openbmp", "user": "openbmp", "password": "openbmp"
}

DB_LOCAL = {
    "host": "127.0.0.1", "port": "5432",
    "database": "noc_dashboard", "user": "noc", "password": "admin1234"
}

# --- CONFIG API ---
PEERINGDB_API_URL = "https://www.peeringdb.com/api/net"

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

def get_db_connection(config):
    try:
        return psycopg2.connect(**config)
    except Exception as e:
        print(f"[DB ERROR] Gagal connect: {e}")
        return None

def get_hunting_data():
    conn = get_db_connection(DB_REMOTE)
    if not conn:
        return [], set(), set()
    
    potential_peers = []
    existing_asns = set()
    existing_sessions_detail = set() # Set untuk menyimpan (ASN, IP) yang sudah UP

    try:
        cursor = conn.cursor()

        # 1. Ambil Data Session UP (ASN & IP) dari Remote
        print("[-] Mengambil data Existing BGP Sessions (Filter)...")
        cursor.execute("SELECT peer_as, peer_addr FROM bgp_peers WHERE state = 'up'")
        rows_up = cursor.fetchall()
        for row in rows_up:
            asn_up = row[0]
            ip_up = str(row[1])
            existing_asns.add(asn_up)
            existing_sessions_detail.add((asn_up, ip_up)) # Simpan pasangan ASN+IP

        # 2. Cari Tetangga Satu Subnet di PDB Remote
        print("[-] Scanning Potential Neighbors (Smart Subnet Match)...")
        
        query_dump = """
        SELECT peer_asn, peer_name, peer_ipv4, peer_ipv6, ix_name, ix_prefix_v4, ix_prefix_v6
        FROM pdb_exchange_peers 
        WHERE peer_asn != 153087 
        AND (peer_ipv4 IS NOT NULL OR peer_ipv6 IS NOT NULL)
        """
        cursor.execute(query_dump)
        rows = cursor.fetchall()

        for row in rows:
            asn, name, ip_v4, ip_v6, ix_name_db, pfx_v4, pfx_v6 = row
            
            my_conf = None
            for key_ix, val_ips in MY_IXP_IPS.items():
                if key_ix.lower() in ix_name_db.lower() or ix_name_db.lower() in key_ix.lower():
                    my_conf = val_ips
                    break
            
            if not my_conf:
                continue

            # CHECK IPv4
            if ip_v4 and pfx_v4 and "v4" in my_conf:
                try:
                    net_v4 = ipaddress.ip_network(pfx_v4, strict=False)
                    if ipaddress.ip_address(my_conf["v4"]) in net_v4 and ipaddress.ip_address(str(ip_v4)) in net_v4:
                        potential_peers.append({
                            "asn": asn, "name": name, 
                            "ip": str(ip_v4), "ver": "IPv4",
                            "ixp": ix_name_db, "my_ip": my_conf["v4"]
                        })
                except:
                    pass

            # CHECK IPv6
            if ip_v6 and pfx_v6 and "v6" in my_conf:
                try:
                    net_v6 = ipaddress.ip_network(pfx_v6, strict=False)
                    if ipaddress.ip_address(my_conf["v6"]) in net_v6 and ipaddress.ip_address(str(ip_v6)) in net_v6:
                        potential_peers.append({
                            "asn": asn, "name": name, 
                            "ip": str(ip_v6), "ver": "IPv6",
                            "ixp": ix_name_db, "my_ip": my_conf["v6"]
                        })
                except:
                    pass

        cursor.close()
        conn.close()
    except Exception as e:
        print(f"[DATA ERROR] {e}")
    
    return potential_peers, existing_asns, existing_sessions_detail

def filter_content_via_api(potential_peers):
    if not potential_peers:
        return set()
    all_asns = list(set([p['asn'] for p in potential_peers]))
    content_asns = set()
    
    print(f"[*] Cek Tipe Bisnis {len(all_asns)} ASN via PeeringDB API...")
    batch_size = 50
    for i in range(0, len(all_asns), batch_size):
        batch = all_asns[i:i + batch_size]
        asn_string = ",".join(map(str, batch))
        try:
            url = f"{PEERINGDB_API_URL}?asn__in={asn_string}"
            resp = requests.get(url, timeout=20)
            if resp.status_code == 200:
                data = resp.json().get('data', [])
                for item in data:
                    if item['info_type'] == 'Content':
                        content_asns.add(item['asn'])
        except:
            pass
    return content_asns

def save_to_sql_local(candidates, content_asns, existing_asns, existing_details):
    conn = get_db_connection(DB_LOCAL)
    if not conn:
        return

    try:
        cursor = conn.cursor()
        
        # 1. Ambil data yang SUDAH TERSIMPAN di tabel lokal (Agar tidak duplikat)
        print("[*] Mengambil daftar kandidat yang sudah ada di database lokal...")
        cursor.execute("SELECT asn, ip_remote FROM peering_candidates")
        rows_saved = cursor.fetchall()
        saved_peers = set()
        for r in rows_saved:
            saved_peers.add((r[0], str(r[1])))
        
        # V2.2: TRUNCATE dihapus agar data lama tetap tersimpan (Incremental Mode)
        
        count_inserted = 0
        count_skipped = 0
        now = datetime.utcnow()

        print("[*] Menyimpan kandidat baru (hanya yang belum terdaftar)...")
        for p in candidates:
            asn = p['asn']
            ip_remote = p['ip']
            
            # Filter 1: Hanya simpan jika tipe bisnis adalah 'Content'
            if asn not in content_asns:
                continue
            
            # Filter 2: Skip jika SESSION SUDAH UP (Aktif di monitor BGP)
            if (asn, ip_remote) in existing_details:
                count_skipped += 1
                continue
            
            # Filter 3: Skip jika data identik SUDAH ADA di tabel peering_candidates lokal
            if (asn, ip_remote) in saved_peers:
                count_skipped += 1
                continue
            
            status_label = 'Expansion' if asn in existing_asns else 'New'
            
            cursor.execute("""
                INSERT INTO peering_candidates 
                (asn, name, ixp, ip_remote, ver, my_ip_interface, scan_date, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (
                asn, p['name'], p['ixp'], ip_remote, p['ver'], p['my_ip'], now, status_label
            ))
            count_inserted += 1

        conn.commit()
        cursor.close()
        conn.close()
        
        # Encoding fix: \u23f0 = ?, \U0001F30D = ??
        print(f"\n\U0001F30D [INCREMENTAL SYNC SUMMARY AT {datetime.now().strftime('%H:%M:%S')}]")
        print(f"   - Total Analyzed: {len(candidates)} peers")
        print(f"   - New Leads Added: {count_inserted} records")
        print(f"   - Skipped (Duplicate/UP): {count_skipped} records")
        print(f"   - Status: \u2705 SUCCESS")
        
    except Exception as e:
        print(f"[SQL SAVE ERROR] {e}")

if __name__ == "__main__":
    # \u23f0 = ?, \U0001F30D = ??
    print("--- \U0001F30D PEERING HUNTER V2.2 (INCREMENTAL READY) ---")
    
    # 1. Ambil Data dari OpenBMP Remote
    potentials, existing_asns, existing_details = get_hunting_data()
    
    if not potentials:
        print("[!] Tidak ada neighbor baru ditemukan di database remote.")
        sys.exit()
    
    # 2. Filter Tipe Bisnis via PeeringDB API
    content_asns = filter_content_via_api(potentials)
    
    # 3. Simpan ke SQL Lokal (Hanya data unik)
    save_to_sql_local(potentials, content_asns, existing_asns, existing_details)