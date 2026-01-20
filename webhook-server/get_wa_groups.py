import requests
import json

# --- KONFIGURASI ---
API_KEY = "819724f6-90ba-4608-bf9d-beeb650b3670" # API Key Anda
URL = "https://api.starsender.online/api/whatsapp/groups"

headers = {
    "Authorization": API_KEY
}

try:
    print("[*] Sedang mengambil RAW DATA dari WhatsApp...")
    response = requests.get(URL, headers=headers)

    if response.status_code == 200:
        data = response.json()
        
        # --- DEBUG MODE: TAMPILKAN STRUKTUR ASLI ---
        print("\n=== STRUKTUR JSON ASLI (JANGAN DI-SKIP) ===")
        print(json.dumps(data, indent=4))
        print("===========================================\n")
        
        # Analisa sederhana
        isi_data = data.get('data')
        print(f"Tipe Data 'data': {type(isi_data)}")
        
        if isinstance(isi_data, list):
            if len(isi_data) > 0:
                print(f"Contoh elemen pertama: {isi_data[0]} (Tipe: {type(isi_data[0])})")
        elif isinstance(isi_data, dict):
            print("Data berbentuk Dictionary (Key-Value).")
            
    else:
        print(f"[FAIL] HTTP Error: {response.status_code}")
        print(response.text)

except Exception as e:
    print(f"[ERROR] {e}")
