#!/bin/bash
# ============================================================
# NOC ALERT HANDLER V2.6 - HYBRID PRODUCTION
# ============================================================
set -euo pipefail

# 1. CAPTURE DATA FROM WEBHOOK
ASN="${1:-}"
COUNT="${2:-0}"
EMAIL_TARGET="${3:-}"
DETAILS_JSON="${4:-[]}"
EVENT_TYPE="${5:-down}"

TIMESTAMP_WIB=$(TZ='Asia/Jakarta' date "+%Y-%m-%d %H:%M:%S WIB")
LOG_FILE="/home/noc/webhook-server/webhook_run.log"

# LOGGING START (Restore dari Kode Lama)
echo "[$TIMESTAMP_WIB] WEBHOOK START: $EVENT_TYPE | AS$ASN | Target: $EMAIL_TARGET" >> "$LOG_FILE"

# ==========================================
# 2. TELEGRAM NOTIFICATION (Restore Estetika & Fixed Emoji)
# ==========================================
if [[ -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_CHAT_ID:-}" ]]; then
    if [[ "$EVENT_TYPE" == "recovery" ]]; then
        # Template: Recovery (Visual Lengkap)
        MSG="✅ <b>NETWORK RECOVERY</b> ✅%0A%0A🟢 <b>BGP SESSION ESTABLISHED</b>%0A⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯%0A🏢 <b>Target:</b> AS<code>$ASN</code>%0A⌛ <b>Status:</b> STABLE (Holding Time Passed)%0A⏰ <b>Time:</b> $TIMESTAMP_WIB%0A⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯%0A<i>System automatically verified stability.</i>"
    
    elif [[ "$EVENT_TYPE" == "flapping" ]]; then
        # Template: Flapping (Visual Lengkap)
        MSG="⚠️ <b>FLAPPING ALERT</b> ⚠️%0A%0A🔄 <b>BGP INSTABILITY DETECTED</b>%0A⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯%0A🏢 <b>Target:</b> AS<code>$ASN</code>%0A📈 <b>Flap Threshold:</b> $COUNT%0A⏰ <b>Time:</b> $TIMESTAMP_WIB%0A⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯%0A<i>WA summary will be sent every 3 hours.</i>"
    
    else
        # Template: Down / Escalation (Visual Lengkap)
        MSG="🚨 <b>NETWORK ALERT</b> 🚨%0A%0A⚠️ <b>PEER DOWN ESCALATION</b>%0A⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯%0A🏢 <b>Target:</b> AS<code>$ASN</code>%0A🔥 <b>Email Phase:</b> $COUNT%0A⏰ <b>Time:</b> $TIMESTAMP_WIB%0A⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯⎯%0A<i>Check Email for IP Details.</i>"
    fi

    # Post to Telegram
    curl -s -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
        -d chat_id="${TELEGRAM_CHAT_ID}" -d text="$MSG" -d parse_mode="HTML" \
        >> "$LOG_FILE" 2>&1 || true
else
    echo "[$TIMESTAMP_WIB] [SKIP] Telegram not configured." >> "$LOG_FILE"
fi

# ==========================================
# 3. WHATSAPP NOTIFICATION (Filter: Down Only)
# ==========================================
if [[ "$EVENT_TYPE" == "down" ]]; then
    echo "   [-] Executing WA Worker for AS$ASN..." >> "$LOG_FILE"
    python3 /home/noc/webhook-server/send_wa_worker.py "$ASN" "$COUNT" >> "$LOG_FILE" 2>&1 || true
else
    echo "   [SKIP] WA skipped for event_type=$EVENT_TYPE" >> "$LOG_FILE"
fi

# ==========================================
# 4. EMAIL NOTIFICATION (Restore Logging & Safety)
# ==========================================
if [[ "$EMAIL_TARGET" != "MANUAL_ACTION" && -n "$EMAIL_TARGET" ]]; then
    echo "   [-] Executing Email Worker to $EMAIL_TARGET..." >> "$LOG_FILE"
    # PENTING: Kutipan ganda pada $DETAILS_JSON wajib agar JSON tidak pecah saat ada spasi
    python3 /home/noc/webhook-server/send_email_worker.py "$ASN" "$COUNT" "$EMAIL_TARGET" "$DETAILS_JSON" "$EVENT_TYPE" >> "$LOG_FILE" 2>&1 || true
else
    echo "   [SKIP] Email Worker Skipped (Manual Action or No Target)." >> "$LOG_FILE"
fi

# LOGGING FINISH
echo "[$TIMESTAMP_WIB] WEBHOOK FINISHED." >> "$LOG_FILE"
