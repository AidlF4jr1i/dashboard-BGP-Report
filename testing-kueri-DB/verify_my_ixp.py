import psycopg2
import sys

# --- KONFIGURASI DB ---
DB_CONFIG = {
    "host": "10.160.222.187", "port": "5432",
    "database": "openbmp", "user": "openbmp", "password": "openbmp"
}

# --- DATA ASET PT TELEMEDIA (AS153087) ---
MY_EXCHANGES = [
    {"name": "AIX",            "v4": "43.254.82.173",   "v6": "2401:91e0:31::1530:87:1"},
    {"name": "CENTRO-IX",      "v4": "103.138.70.85",   "v6": "2404:ce40:3::23"},
    {"name": "CXC Jakarta",    "v4": "103.225.173.180", "v6": "2400:9c80:0:173::1530:87"},
    {"name": "IIX-Jakarta",    "v4": "123.108.9.16",    "v6": "2001:7fa:2:5::110"},
    {"name": "IIX-Sumsel",     "v4": "103.225.185.185", "v6": "2001:7fa:2:14:7597::7597"},
    {"name": "JKT-IX",         "v4": "119.11.184.238",  "v6": "2404:c8:0:a:0:13:8814:1"},
    {"name": "MONICA IX",      "v4": "103.142.207.6",   "v6": "2403:eec0:1:1::8428:6"},
    {"name": "ODIX Omadata",   "v4": "218.100.74.92",   "v6": "2403:1a00::92"},
    {"name": "OpenIXP / NiCE", "v4": "218.100.36.204",  "v6": "2001:7fa:f::23c"},
    {"name": "SGIX",           "v4": "103.16.103.57",   "v6": "2001:de8:12:100::103:57"}
]

def check_coverage():
    conn = None
    try:
        conn = psycopg2.connect(**DB_CONFIG)
        cursor = conn.cursor()
        
        print(f"{'IXP NAME':<20} | {'VER':<5} | {'IP ADDRESS':<35} | {'STATUS':<10} | {'DETECTED NAME IN DB'}")
        print("-" * 110)

        for item in MY_EXCHANGES:
            # --- CEK IPv4 ---
            query_v4 = "SELECT ix_name FROM pdb_exchange_peers WHERE %s::inet <<= ix_prefix_v4 LIMIT 1"
            cursor.execute(query_v4, (item['v4'],))
            res_v4 = cursor.fetchone()
            
            status_v4 = "✅ OK" if res_v4 else "❌ MISSING"
            db_name_v4 = res_v4[0] if res_v4 else "-"
            print(f"{item['name']:<20} | IPv4  | {item['v4']:<35} | {status_v4:<10} | {db_name_v4}")

            # --- CEK IPv6 ---
            query_v6 = "SELECT ix_name FROM pdb_exchange_peers WHERE %s::inet <<= ix_prefix_v6 LIMIT 1"
            cursor.execute(query_v6, (item['v6'],))
            res_v6 = cursor.fetchone()

            status_v6 = "✅ OK" if res_v6 else "❌ MISSING"
            db_name_v6 = res_v6[0] if res_v6 else "-"
            print(f"{item['name']:<20} | IPv6  | {item['v6']:<35} | {status_v6:<10} | {db_name_v6}")
            
            print("-" * 110)

    except Exception as e:
        print(f"[ERROR] Database Connection Failed: {e}")
    finally:
        if conn: conn.close()

if __name__ == "__main__":
    check_coverage()
