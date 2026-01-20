import psycopg2
import time
import sys
from datetime import datetime, timedelta

# --- CONFIG DB LOCAL ---
DB_LOCAL = { "host": "127.0.0.1", "port": "5432", "database": "noc_dashboard", "user": "noc", "password": "admin1234" }

ASN_TARGET = 13335 # Cloudflare (Contoh Target)

def get_db():
    return psycopg2.connect(**DB_LOCAL)

def reset_simulation():
    """Mengembalikan status ke UP (Bersih)"""
    conn = get_db()
    cur = conn.cursor()
    print(f"\n[RESET] Membersihkan status AS{ASN_TARGET}...")
    cur.execute("""
        DELETE FROM monitoring_state WHERE asn = %s;
        INSERT INTO monitoring_state (asn, current_state, last_checked) 
        VALUES (%s, 'up', NOW());
    """, (ASN_TARGET, ASN_TARGET))
    conn.commit()
    conn.close()
    print("[RESET] Status sekarang UP. Tunggu SLA Manager membaca...")
    time.sleep(5)

def simulate_phase_1():
    """Simulasi Down 40 Menit yang lalu"""
    conn = get_db()
    cur = conn.cursor()
    print(f"\n[TEST 1] Memaksa AS{ASN_TARGET} DOWN sejak 40 menit lalu...")
    
    # Mundurkan waktu start down 40 menit
    fake_start = datetime.utcnow() - timedelta(minutes=40)
    
    cur.execute("""
        UPDATE monitoring_state 
        SET current_state = 'down', 
            down_event_start = %s,
            alert_phase = 0,
            reply_received = FALSE
        WHERE asn = %s
    """, (fake_start, ASN_TARGET))
    conn.commit()
    conn.close()
    print("[TEST 1] Data dimanipulasi. Cek log SLA Manager!")

def simulate_phase_2():
    """Simulasi sudah Phase 1, dan Email terakhir dikirim 8 Hari lalu"""
    conn = get_db()
    cur = conn.cursor()
    print(f"\n[TEST 2] Simulasi masuk Phase 2 (Email 1 dikirim 8 hari lalu)...")
    
    fake_start = datetime.utcnow() - timedelta(days=9) # Down 9 hari lalu
    fake_email = datetime.utcnow() - timedelta(days=8) # Email 1 dikirim 8 hari lalu
    
    cur.execute("""
        UPDATE monitoring_state 
        SET current_state = 'down', 
            down_event_start = %s,
            alert_phase = 1, 
            last_email_sent = %s,
            reply_received = FALSE
        WHERE asn = %s
    """, (fake_start, fake_email, ASN_TARGET))
    conn.commit()
    conn.close()
    print("[TEST 2] Data dimanipulasi. SLA Manager harusnya kirim Email ke-2.")

def simulate_phase_3():
    """Simulasi sudah Phase 2, dan Email terakhir dikirim 15 Hari lalu"""
    conn = get_db()
    cur = conn.cursor()
    print(f"\n[TEST 3] Simulasi masuk Phase 3 (Email 2 dikirim 15 hari lalu)...")
    
    # Mundurkan waktu:
    # Down sejak 25 hari lalu
    fake_start = datetime.utcnow() - timedelta(days=25) 
    # Email ke-2 dikirim 15 hari lalu (Syarat Phase 3 adalah > 14 hari)
    fake_email = datetime.utcnow() - timedelta(days=15) 
    
    cur.execute("""
        UPDATE monitoring_state 
        SET current_state = 'down', 
            down_event_start = %s,
            alert_phase = 2, 
            last_email_sent = %s,
            reply_received = FALSE
        WHERE asn = %s
    """, (fake_start, fake_email, ASN_TARGET))
    conn.commit()
    conn.close()
    print("[TEST 3] Data dimanipulasi. SLA Manager harusnya kirim Email ke-3 (FINAL/SHUTDOWN).")

def check_status():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT current_state, alert_phase, last_email_sent FROM monitoring_state WHERE asn = %s", (ASN_TARGET,))
    row = cur.fetchone()
    conn.close()
    if row:
        print(f"   -> [DB STATUS] State: {row[0]} | Phase: {row[1]} | Last Email: {row[2]}")
    else:
        print("   -> [DB STATUS] Data Kosong.")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 test_checkpoint2_sla.py <reset|phase1|phase2>")
        sys.exit(1)
    
    mode = sys.argv[1]
    
    if mode == "reset":
        reset_simulation()
        check_status()
    elif mode == "phase1":
        simulate_phase_1()
        check_status()
    elif mode == "phase2":
        simulate_phase_2()
        check_status()
    elif mode == "phase3":
        simulate_phase_3()
        check_status()
    else:
        print("Mode tidak dikenal.")
