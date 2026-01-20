import psycopg2
import json

DB_LOCAL = { "host": "127.0.0.1", "port": "5432", "database": "noc_dashboard", "user": "noc", "password": "admin1234" }

def test_anti_spam_logic(asn):
    print(f"\n--- TESTING AS{asn} ---")
    try:
        conn = psycopg2.connect(**DB_LOCAL)
        cur = conn.cursor()
        cur.execute("SELECT alert_phase FROM monitoring_state WHERE asn = %s", (asn,))
        row = cur.fetchone()
        phase = row[0] if row else 0
        
        if phase > 0:
            print(f"[ACTION] Phase is {phase}. TRIGGERING Recovery Email to Partner...")
            # Di sini skrip asli akan memanggil trigger_webhook_email()
        else:
            print(f"[ACTION] Phase is {phase}. SILENT RECOVERY (Email Skipped).")
            
        cur.close(); conn.close()
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    test_anti_spam_logic(99999) # Harusnya Silent
    test_anti_spam_logic(88888) # Harusnya Trigger
