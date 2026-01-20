import os
import smtplib
import ssl
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.image import MIMEImage
from datetime import datetime

# --- FORCE LOAD ENV ---
def load_env_manual(path="/home/noc/.env"):
    if os.path.exists(path):
        try:
            with open(path, 'r') as f:
                for line in f:
                    if '=' in line and not line.strip().startswith('#'):
                        parts = line.strip().split('=', 1)
                        os.environ[parts[0]] = parts[1].strip('"').strip("'")
        except Exception as e:
            print(f"[ENV WARN] {e}")

load_env_manual()

SMTP_SERVER = os.environ.get("SMTP_SERVER", "zmail.telemedia.link")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "noreply@telemedia.link")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
EMAIL_FROM_DISPLAY = os.environ.get("EMAIL_FROM_DISPLAY", "noreply@telemedia.link")
EMAIL_REPLY_TO = os.environ.get("EMAIL_REPLY_TO", "ipnoc@telemedia.link")
LOGO_PATH = os.environ.get("EMAIL_LOGO_PATH", "/home/noc/shared-data/Telemedia-logo.png")


def generate_abuse_html_body(ip, asn, org, evidence, is_preview=False):
    """Template Email Khusus Laporan Abuse (Security Theme)"""
    now_utc = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    theme_color = "#d9534f"  # Red Danger

    logo_tag = f'<img src="/email-preview-logo" style="height: 40px;">' if is_preview else '<img src="cid:logo_telemedia" style="height: 40px;">'

    html = f"""
    <html>
    <body style='font-family: Arial, sans-serif; color: #333; line-height: 1.6;'>
        <div style='max-width: 600px; margin: 0 auto; border: 1px solid #ddd; border-radius: 8px; overflow: hidden;'>
            <div style='background-color: {theme_color}; color: white; padding: 20px; text-align: center;'>
                <h2 style='margin:0;'>SECURITY ABUSE REPORT</h2>
            </div>
            <div style='padding: 20px;'>
                <p>Dear Abuse Department (<b>{org} / AS{asn}</b>),</p>
                <p>Our network security system has detected multiple unauthorized access attempts originating from an IP address under your infrastructure.</p>

                <div style='background-color: #f8d7da; padding: 15px; border-left: 5px solid {theme_color}; font-family: monospace;'>
                    <b>Incident Detail:</b><br>
                    Source IP: {ip}<br>
                    Target: Core Infrastructure (AS153087)<br>
                    Timestamp: {now_utc}
                </div>

                <p><b>Evidence Log:</b></p>
                <div style='background-color: #eee; padding: 10px; font-family: monospace; font-size: 12px;'>
                    {evidence}
                </div>

                <p>Please investigate this source and take necessary actions to prevent further malicious activity. We appreciate your prompt cooperation in keeping the internet safe.</p>

                <br>
                <p style='margin-bottom: 5px;'>Regards,</p>
                <p style='font-weight: bold; margin-top: 0;'>NOC Team<br>PT. Telemedia Prima Nusantara</p>
                <div style='margin-top: 15px;'>{logo_tag}</div>
                <p style='font-size: 12px; color: #777; margin-top: 20px; border-top: 1px solid #eee; padding-top: 10px;'>
                    Reply to: <a href="mailto:{EMAIL_REPLY_TO}">{EMAIL_REPLY_TO}</a>
                </p>
            </div>
        </div>
    </body>
    </html>
    """
    subject = f"Abuse Report: Malicious Activity from {ip}"
    return subject, html


def _looks_like_html(s: str) -> bool:
    if not s:
        return False
    s_low = s.lower()
    return ("<html" in s_low) or ("<body" in s_low) or ("</div>" in s_low) or ("<table" in s_low)


def send_abuse_report(ip, asn, org, email_to, email_cc, evidence_or_html, subject_override=None):
    """
    SMTP sender (Production)
    - Backward compatible:
        * Kalau param terakhir berisi evidence (plain), akan generate HTML sendiri.
        * Kalau param terakhir sudah HTML (hasil edit modal), akan dipakai apa adanya.
    - subject_override optional: kalau dikirim dari app.py di masa depan, bisa override subject.
    """
    if not SMTP_PASSWORD:
        return False, "No SMTP Pass"

    # Decide body mode
    if _looks_like_html(str(evidence_or_html)):
        html_body = str(evidence_or_html)
        subject = subject_override or f"Abuse Report: Malicious Activity from {ip}"
    else:
        # Old style: evidence text
        subject, html_body = generate_abuse_html_body(ip, asn, org, evidence_or_html, is_preview=False)
        if subject_override:
            subject = subject_override

    msg_root = MIMEMultipart('related')
    msg_root['Subject'] = subject
    msg_root['From'] = f"Telemedia NOC <{EMAIL_FROM_DISPLAY}>"
    msg_root['To'] = email_to
    if email_cc:
        msg_root['Cc'] = email_cc
    msg_root.add_header('Reply-To', EMAIL_REPLY_TO)

    # Add alternative parts
    msg_alt = MIMEMultipart('alternative')
    msg_root.attach(msg_alt)
    msg_alt.attach(MIMEText("Please view this report in an HTML-capable email client.", 'plain', 'utf-8'))
    msg_alt.attach(MIMEText(html_body, 'html', 'utf-8'))

    # Attach inline logo if exists
    if os.path.exists(LOGO_PATH):
        try:
            with open(LOGO_PATH, 'rb') as f:
                img = MIMEImage(f.read())
                img.add_header('Content-ID', '<logo_telemedia>')
                img.add_header('Content-Disposition', 'inline', filename="logo.png")
                msg_root.attach(img)
        except Exception as e:
            print(f"[LOGO ATTACH WARN] {e}")

    try:
        context = ssl.create_default_context()
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT, timeout=20) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(SMTP_USERNAME, SMTP_PASSWORD)

            recipients = [email_to]
            if email_cc:
                recipients.extend([x.strip() for x in str(email_cc).split(',') if x.strip()])

            server.sendmail(SMTP_USERNAME, recipients, msg_root.as_string())

        return True, "Sent"
    except Exception as e:
        return False, str(e)