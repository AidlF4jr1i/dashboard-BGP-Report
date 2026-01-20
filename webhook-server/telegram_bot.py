import requests
import time
import json
import os
from datetime import datetime, timedelta
import html

# --- KONFIGURASI ---
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()

LIVE_STATUS_FILE = "/home/noc/shared-data/live_status.json"
MANUAL_HANDLING_FILE = "/home/noc/shared-data/manual_handling.json"

TG_LONGPOLL_TIMEOUT = 90
HTTP_TIMEOUT = 120

def esc(s: str) -> str:
    return html.escape(str(s))

def get_updates(offset=None):
    if not BOT_TOKEN:
        return {}

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates"
    params = {"timeout": TG_LONGPOLL_TIMEOUT}
    if offset is not None:
        params["offset"] = offset

    try:
        resp = requests.get(url, params=params, timeout=HTTP_TIMEOUT)
        return resp.json()
    except:
        return {}

def send_message(chat_id, text):
    if not BOT_TOKEN:
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    params = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    try:
        requests.post(url, params=params, timeout=30)
    except:
        pass

def load_json(filepath):
    if not os.path.exists(filepath):
        return {}
    try:
        with open(filepath, 'r') as f:
            return json.load(f)
    except:
        return {}

def fmt_utc_short(ts: str):
    if not ts:
        return "-"
    raw = ts.replace(" UTC", "").strip()
    try:
        dt = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
        return dt.strftime("%d-%b %H:%M")
    except:
        return ts

def generate_status_report():
    live_data = load_json(LIVE_STATUS_FILE)
    manual_list = load_json(MANUAL_HANDLING_FILE)

    summary = live_data.get("summary", {}) if live_data else {}
    history_down = live_data.get("history_down", {}) if live_data else {}
    last_update = live_data.get("last_update", "-") if live_data else "-"

    now_utc = datetime.utcnow()
    now_wib = now_utc + timedelta(hours=7)

    down_timers = summary.get("down_timers", 0)
    rec_timers = summary.get("recovery_timers", 0)
    hard_down = summary.get("hard_down_active", 0)
    flap_buf = summary.get("flapping_events_buffered", 0)

    msg = ""
    msg += "📊 <b>STATUS BGP MONITORING</b>\n"
    msg += f"🕒 <i>Now:</i> {esc(now_utc.strftime('%Y-%m-%d %H:%M:%S'))} UTC | {esc(now_wib.strftime('%Y-%m-%d %H:%M:%S'))} WIB\n"
    msg += f"🧾 <i>Last Update:</i> {esc(last_update)}\n"
    msg += "━━━━━━━━━━━━━━━━━━━━\n"

    msg += "🧾 <b>SUMMARY</b>\n"
    msg += f"• ⏳ Down timers       : <b>{down_timers}</b>\n"
    msg += f"• ⏳ Recovery timers   : <b>{rec_timers}</b>\n"
    msg += f"• 🚨 Hard down active  : <b>{hard_down}</b>\n"
    msg += f"• 🔁 Flap buffered     : <b>{flap_buf}</b>\n"
    msg += "━━━━━━━━━━━━━━━━━━━━\n"

    msg += "🚨 <b>HARD DOWN ACTIVE</b>\n"
    if history_down:
        for asn, since in list(history_down.items())[:15]:
            msg += f"• <b>AS{esc(asn)}</b> since <code>{esc(since)}</code> UTC\n"
        if len(history_down) > 15:
            msg += f"• …and <b>{len(history_down) - 15}</b> more\n"
    else:
        msg += "• ✅ None\n"
    msg += "━━━━━━━━━━━━━━━━━━━━\n"

    msg += "✅ <b>MANUAL HANDLED</b>\n"
    if manual_list:
        for asn, info in list(manual_list.items())[:15]:
            t = fmt_utc_short(info.get("reply_time", "-"))
            # Ringkas: cukup info reply + cooldown cancelled
            msg += f"• <b>AS{esc(asn)}</b>: Replied <code>{esc(t)}</code> UTC (cooldown cancelled)\n"
        if len(manual_list) > 15:
            msg += f"• …and <b>{len(manual_list) - 15}</b> more\n"
    else:
        msg += "• ✅ None\n"

    msg += "\n<i>Automated Message by Webhook Gateway.</i>"
    return msg

def run_bot():
    print("--- TELEGRAM BOT LISTENER AKTIF ---")
    last_update_id = None

    while True:
        updates = get_updates(last_update_id)

        if "result" in updates:
            for item in updates["result"]:
                last_update_id = item["update_id"] + 1

                msg_obj = item.get("message")
                if not msg_obj:
                    continue

                chat_id = msg_obj.get("chat", {}).get("id")
                text = (msg_obj.get("text") or "").lower()

                if not chat_id:
                    continue

                if "/status" in text:
                    print(f"[BOT] /status from {chat_id}")
                    laporan = generate_status_report()
                    send_message(chat_id, laporan)

                elif text.startswith("/ping"):
                    send_message(chat_id, "✅ Pong.")

        time.sleep(1)

if __name__ == "__main__":
    run_bot()
