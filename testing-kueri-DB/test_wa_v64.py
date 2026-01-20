import subprocess
from datetime import datetime, timedelta

WA_WORKER_PATH = "/home/noc/webhook-server/send_wa_worker.py"

def get_dual_timestamp():
    utc_now = datetime.utcnow()
    wib_now = utc_now + timedelta(hours=7)
    return (
        f"⏰ Time: {wib_now.strftime('%Y-%m-%d %H:%M:%S')} WIB\n"
        f"⏰ Time: {utc_now.strftime('%Y-%m-%d %H:%M:%S')} UTC"
    )

def test_wa_alert():
    # Format pesan sesuai permintaan: Tanpa tengkorak, info retry, dual time
    msg_content = (
        "⚠️ *SYSTEM CRITICAL ALERT* ⚠️\n\n"
        "*DATABASE ACCESS ERROR*\n"
        "Database tidak bisa diakses. Mencoba koneksi ulang setelah 15 Menit (2x).\n\n"
        "------------------\n"
        f"{get_dual_timestamp()}\n"
        "------------------\n"
        "_Automated System Monitor_"
    )
    
    print("--- MENGIRIM PESAN UJICOBA WA (V6.4) ---")
    try:
        # Kita panggil worker langsung dengan data dummy
        subprocess.run(["python3", WA_WORKER_PATH, "SYSTEM", msg_content, "critical_alert"], check=True)
        print("[SUCCESS] Cek WhatsApp Anda sekarang.")
    except Exception as e:
        print(f"[FAILED] Gagal memicu worker: {e}")

if __name__ == "__main__":
    test_wa_alert()
