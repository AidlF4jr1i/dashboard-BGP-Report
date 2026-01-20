import psycopg2
from tabulate import tabulate # install: pip install tabulate

# Konfigurasi Database Remote (OpenBMP)
DB_REMOTE = {
    "host": "10.160.222.187", "port": "5432",
    "database": "openbmp", "user": "openbmp", "password": "openbmp"
}

def check_status():
    asns = (150748, 13335, 32590, 42, 19679, 32934, 45102, 13150, 20940, 49544, 55518, 139341, 2906, 16509, 14061)
    
    try:
        conn = psycopg2.connect(**DB_REMOTE)
        cur = conn.cursor()
        
        query = """
            SELECT p.peer_as, p.state, p.timestamp, p.peer_addr, ia.as_name
            FROM bgp_peers p
            LEFT JOIN info_asn ia ON p.peer_as = ia.asn
            WHERE p.peer_as IN %s
            ORDER BY p.state DESC, p.peer_as ASC
        """
        cur.execute(query, (asns,))
        rows = cur.fetchall()
        
        headers = ["ASN", "Status BMP", "Last Event (UTC)", "Peer IP", "AS Name"]
        print(f"\n=== REAL-TIME STATUS FROM OPENBMP DATABASE ===")
        print(tabulate(rows, headers=headers, tablefmt="grid"))
        
        cur.close()
        conn.close()
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    check_status()
