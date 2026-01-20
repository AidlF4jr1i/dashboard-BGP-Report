import smtplib
import ssl
import os

# Manual Load (Simulasi send_email_worker)
with open("/home/noc/.env") as f:
    for line in f:
        if '=' in line:
            k, v = line.strip().split('=', 1)
            os.environ[k] = v.strip('"').strip("'")

server_addr = os.environ.get("SMTP_SERVER")
user = os.environ.get("SMTP_USERNAME")
pw = os.environ.get("SMTP_PASSWORD")
port = 587

print(f"[*] Mencoba login ke {server_addr} sebagai {user}...")

try:
    context = ssl.create_default_context()
    with smtplib.SMTP(server_addr, port, timeout=10) as server:
        server.starttls(context=context)
        server.login(user, pw)
        print("[SUCCESS] Login Berhasil! Kredensial Valid.")
except Exception as e:
    print(f"[FAILED] Login Gagal. Error: {e}")
