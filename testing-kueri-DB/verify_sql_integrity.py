import psycopg2
from datetime import datetime, timedelta

# Config
DB_CONFIG = {"host": "10.160.222.187", "port": "5432", "database": "openbmp", "user": "openbmp", "password": "openbmp"}

def test_query():
    conn = psycopg2.connect(**DB_CONFIG)
    cursor = conn.cursor()
    
    # Timestamp simulasi (Misal: data sejak 24 jam lalu agar banyak data muncul)
    last_timestamp = (datetime.utcnow() - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    
    print(f"[*] Menjalankan Query Incremental (Sejak: {last_timestamp})...")
    
    # Query yang SAMA PERSIS dengan monitor-service.py
    query = """
        SELECT 
            p.peer_as,          -- 0
            e.poc_noc_email,    -- 1
            l.timestamp,        -- 2
            COALESCE(l.local_ip, p.local_ip) as local_ip, -- 3
            p.peer_addr,        -- 4
            x.ix_name,          -- 5
            p.isipv4            -- 6
        FROM 
            peer_event_log l
        JOIN 
            bgp_peers p ON l.peer_hash_id = p.hash_id
        LEFT JOIN 
            pdb_exchange_peers e ON p.peer_as = e.peer_asn
        LEFT JOIN
            pdb_exchange_peers x 
            ON (
                (p.isipv4 = true AND p.peer_addr <<= x.ix_prefix_v4) 
                OR 
                (p.isipv4 = false AND p.peer_addr <<= x.ix_prefix_v6)
            )
        WHERE 
            l.state = 'down' 
            AND l.timestamp > %s
        ORDER BY 
            l.timestamp DESC
        LIMIT 20
    """
    
    cursor.execute(query, (last_timestamp,))
    rows = cursor.fetchall()
    
    print(f"\n{'TIMESTAMP':<22} | {'ASN':<8} | {'EMAIL':<25} | {'IXP':<15} | {'REMOTE IP'}")
    print("-" * 95)
    
    for row in rows:
        ts = row[2].strftime("%Y-%m-%d %H:%M:%S")
        asn = str(row[0])
        email = str(row[1]) if row[1] else "[NONE]" # Ini kunci pengecekan poin 2
        ixp = str(row[5]) if row[5] else "-"
        remote = str(row[4])
        
        print(f"{ts:<22} | {asn:<8} | {email:<25} | {ixp:<15} | {remote}")
        
    conn.close()

if __name__ == "__main__":
    test_query()
