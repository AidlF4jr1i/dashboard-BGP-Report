import json
import os

# --- KONFIGURASI ---
# Mengarah ke file JSON asli yang kita buat sebelumnya
PRIVATE_EMAIL_FILE = "/home/noc/email_peer_private.json"

def load_private_emails():
    """Fungsi untuk membaca file JSON (Sama persis dengan logic monitor-service)"""
    if not os.path.exists(PRIVATE_EMAIL_FILE):
        print(f"[ERROR] File {PRIVATE_EMAIL_FILE} tidak ditemukan!")
        return {}
    
    try:
        with open(PRIVATE_EMAIL_FILE, 'r') as f:
            data = json.load(f)
            print(f"[SUCCESS] Berhasil memuat {len(data)} data dari file JSON.")
            return data
    except Exception as e:
        print(f"[ERROR] Gagal membaca JSON: {e}")
        return {}

def test_logic(asn, db_email_input):
    """
    Fungsi ini MENIRU logika yang ada di dalam monitor-service.py
    """
    print(f"\n--- TESTING ASN: {asn} ---")
    print(f"1. Input dari Database: '{db_email_input}'")
    
    # Load data (Simulasi preload di script utama)
    private_emails_map = load_private_emails()
    
    # === INI LOGIKA INTI YANG KITA TES ===
    if not db_email_input:
        print("2. Status: Email DB Kosong -> MENCOBA FALLBACK KE JSON...")
        final_email = private_emails_map.get(str(asn), "")
        
        if final_email:
            print(f"3. HASIL: Ditemukan di JSON! -> {final_email}")
        else:
            print(f"3. HASIL: Tidak ditemukan di JSON juga. (Tetap Kosong)")
    else:
        print("2. Status: Email DB Ada -> MENGGUNAKAN DATA DB.")
        final_email = db_email_input
        print(f"3. HASIL: {final_email}")
    
    return final_email

if __name__ == "__main__":
    print("=== MULAI PENGUJIAN LOGIKA FALLBACK ===\n")

    # SKENARIO 1: ASN Alibaba (45102)
    # Kondisi: Di DB Kosong (None), Di JSON Ada
    # Harapan: Muncul email dari JSON
    test_logic(45102, None)

    # SKENARIO 2: ASN Google (15169)
    # Kondisi: Di DB Ada isinya
    # Harapan: Tetap pakai email dari DB (JSON diabaikan)
    test_logic(15169, "noc@google.com")

    # SKENARIO 3: ASN Hantu (999999)
    # Kondisi: Di DB Kosong, Di JSON Tidak Ada
    # Harapan: Hasil akhir tetap kosong
    test_logic(999999, "")
    
    print("\n=== PENGUJIAN SELESAI ===")
