import argparse
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate
import html
import os
from pathlib import Path
import re
import smtplib
import socket
import ssl
import sys
import time

from dotenv import load_dotenv
import requests

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(dotenv_path=BASE_DIR / ".env")

# API configuration
WEATHER_API_KEY = os.getenv("OPENWEATHER_API_KEY")
GNEWS_API_KEY = os.getenv("GNEWS_API_KEY")

CITY = "Tiruppur"
BASE_URL = "https://api.openweathermap.org/data/2.5/weather"
NEWS_URL = "https://gnews.io/api/v4/top-headlines"

DEFAULT_SMTP_SERVER = "smtp.gmail.com"
DEFAULT_SMTP_PORT = 587
SMTP_TIMEOUT_SECONDS = 30
MAX_EMAIL_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB Gmail SMTP limit
BLOCKED_ATTACHMENT_EXTENSIONS = {
    ".exe", ".bat", ".cmd", ".com", ".js", ".jse",
    ".vbs", ".vbe", ".scr", ".ps1", ".msi", ".dll",
}
TRANSIENT_NETWORK_EXCEPTIONS = (
    smtplib.SMTPConnectError,
    smtplib.SMTPServerDisconnected,
    TimeoutError,
    socket.timeout,
    socket.gaierror,
    ConnectionError,
    OSError,
)
DEFAULT_SCHEDULE_TIME = "07:00"
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _get_weather_api_key():
    return (WEATHER_API_KEY or os.getenv("OPENWEATHER_API_KEY") or "").strip()


def _get_gnews_api_key():
    return (GNEWS_API_KEY or os.getenv("GNEWS_API_KEY") or "").strip()


def _sanitize_error(error, secret):
    """Ensure API keys or passwords are never exposed in printed error messages."""
    message = str(error)
    if secret:
        message = message.replace(secret, "***")
    return message


def get_weather():
    print("\n========== WEATHER INFORMATION ==========")

    api_key = _get_weather_api_key()
    if not api_key:
        print("Weather API key is missing.")
        return None

    params = {
        "q": CITY,
        "appid": api_key,
        "units": "metric",
    }

    try:
        response = requests.get(BASE_URL, params=params, timeout=20)
        response.raise_for_status()
        data = response.json()

        weather_info = {
            "city": data["name"],
            "temperature": data["main"]["temp"],
            "condition": data["weather"][0]["description"].title(),
            "humidity": data["main"]["humidity"],
            "wind_speed": data["wind"]["speed"],
        }

        print(f"City: {weather_info['city']}")
        print(f"Temperature: {weather_info['temperature']} °C")
        print(f"Condition: {weather_info['condition']}")
        print(f"Humidity: {weather_info['humidity']}%")
        print(f"Wind Speed: {weather_info['wind_speed']} m/s")
        return weather_info

    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as error:
        print(f"Weather API error: {_sanitize_error(error, api_key)}")
        return None


def get_news(category, country=None, gnews_category=None):
    print(f"\n========== {category.upper()} ==========")

    api_key = _get_gnews_api_key()
    if not api_key:
        if os.getenv("NEWS_API_KEY"):
            print(
                "GNews API key is missing. Found NEWS_API_KEY in environment; "
                "rename it to GNEWS_API_KEY in .env."
            )
        else:
            print("GNews API key is missing.")
        return []

    params = {
        "apikey": api_key,
        "lang": "en",
        "max": 2,
    }

    if country:
        params["country"] = country
        params["category"] = gnews_category or "nation"
    else:
        params["category"] = gnews_category or "world"

    for attempt in range(1, 3):
        try:
            response = requests.get(NEWS_URL, params=params, timeout=20)
            response.raise_for_status()
            payload = response.json()
            articles = payload.get("articles", []) if isinstance(payload, dict) else []

            if not articles:
                print("No news articles available.")
                return []

            parsed_articles = []
            for index, article in enumerate(articles[:2], start=1):
                if not isinstance(article, dict):
                    continue
                source_obj = article.get("source")
                source_name = (
                    source_obj.get("name")
                    if isinstance(source_obj, dict)
                    else None
                )
                item = {
                    "title": article.get("title") or "No title",
                    "description": article.get("description") or "Not available",
                    "source": source_name or "Unknown",
                    "url": article.get("url") or "Not available",
                }
                parsed_articles.append(item)

                print(f"\n{index}. {item['title']}")
                print(f"Description: {item['description']}")
                print(f"Source: {item['source']}")
                print(f"URL: {item['url']}")

            return parsed_articles

        except requests.HTTPError as error:
            status = getattr(error.response, "status_code", None)
            if status in (401, 403):
                print(
                    f"GNews API error: Invalid or unauthorized GNEWS_API_KEY (HTTP {status})."
                )
                return []
            if status == 429:
                if attempt == 1:
                    print("GNews API rate limit reached (HTTP 429). Retrying in 1.5s...")
                    time.sleep(1.5)
                    continue
                print(
                    "GNews API error: Rate limit exceeded (HTTP 429). "
                    "Please wait before making additional requests."
                )
                return []
            print(
                f"GNews API error (HTTP {status}): {_sanitize_error(error, api_key)}"
            )
            return []
        except (requests.RequestException, ValueError, TypeError) as error:
            print(f"News API error: {_sanitize_error(error, api_key)}")
            return []

    return []


def parse_recipients(raw_recipients):
    """Split and validate comma/semicolon-separated recipient email addresses."""
    if not raw_recipients:
        return []
    candidates = [
        entry.strip()
        for entry in re.split(r"[,;]+", raw_recipients)
        if entry.strip()
    ]
    invalid = [addr for addr in candidates if not EMAIL_PATTERN.match(addr)]
    if invalid:
        raise ValueError(
            f"Invalid recipient email address(es): {', '.join(invalid)}"
        )
    return candidates


def get_email_config(recipient_override=None):
    """Read and validate Gmail SMTP and recipient configuration from .env."""
    sender_email = (
        os.getenv("SENDER_EMAIL") or os.getenv("GMAIL_USER") or ""
    ).strip()
    app_password = (
        (os.getenv("GMAIL_APP_PASSWORD") or os.getenv("GMAIL_PASSWORD") or "")
        .replace(" ", "")
        .strip()
    )
    raw_recipients = (
        recipient_override
        if recipient_override is not None
        else (
            os.getenv("RECEIVER_EMAILS")
            or os.getenv("RECIPIENT_EMAIL")
            or os.getenv("RECEIVER_EMAIL")
            or ""
        )
    )
    smtp_server = (os.getenv("SMTP_SERVER") or DEFAULT_SMTP_SERVER).strip()
    smtp_port_raw = (os.getenv("SMTP_PORT") or str(DEFAULT_SMTP_PORT)).strip()

    missing = []
    if not sender_email:
        missing.append("SENDER_EMAIL")
    if not app_password:
        missing.append("GMAIL_APP_PASSWORD")
    if not raw_recipients.strip():
        missing.append("RECEIVER_EMAILS")

    if missing:
        raise ValueError(
            "Missing required email configuration in .env: "
            + ", ".join(missing)
        )

    if not EMAIL_PATTERN.match(sender_email):
        raise ValueError("SENDER_EMAIL is not a valid email address.")

    recipients = parse_recipients(raw_recipients)
    if not recipients:
        raise ValueError("At least one valid recipient email must be configured.")

    try:
        smtp_port = int(smtp_port_raw)
        if not 1 <= smtp_port <= 65535:
            raise ValueError
    except ValueError as error:
        raise ValueError(
            f"SMTP_PORT must be a valid port number (1-65535), got '{smtp_port_raw}'."
        ) from error

    return {
        "sender_email": sender_email,
        "app_password": app_password,
        "recipients": recipients,
        "smtp_server": smtp_server,
        "smtp_port": smtp_port,
    }


def has_email_config():
    """Return True when all required SMTP credentials and recipients are configured."""
    try:
        get_email_config()
        return True
    except ValueError:
        return False


def _safe_http_url(url):
    if isinstance(url, str) and url.strip().startswith(("http://", "https://")):
        return url.strip()
    return None


def _render_news_cards_html(articles, empty_message):
    if not articles:
        return (
            '<p style="margin:0;padding:14px 16px;background:#f8fafc;'
            'border:1px solid #e2e8f0;border-radius:8px;color:#64748b;font-size:14px;">'
            f"{html.escape(empty_message)}</p>"
        )

    cards = []
    for article in articles:
        title = html.escape(str(article.get("title") or "No title"))
        description = html.escape(
            str(article.get("description") or "No description available.")
        )
        source = html.escape(str(article.get("source") or "Unknown"))
        safe_url = _safe_http_url(article.get("url"))

        if safe_url:
            escaped_url = html.escape(safe_url, quote=True)
            title_html = (
                f'<a href="{escaped_url}" target="_blank" rel="noopener noreferrer" '
                'style="color:#0f172a;text-decoration:none;font-weight:700;">'
                f"{title}</a>"
            )
            link_html = (
                f'<p style="margin:10px 0 0 0;font-size:13px;">'
                f'<a href="{escaped_url}" target="_blank" rel="noopener noreferrer" '
                'style="color:#2563eb;font-weight:600;text-decoration:underline;">'
                "Read full article &rarr;</a></p>"
            )
        else:
            title_html = f'<span style="color:#0f172a;font-weight:700;">{title}</span>'
            link_html = ""

        cards.append(
            '<div style="margin:0 0 12px 0;padding:14px 16px;background:#f8fafc;'
            'border:1px solid #e2e8f0;border-left:4px solid #2563eb;border-radius:8px;">'
            f'<div style="font-size:15px;line-height:1.4;margin-bottom:6px;">{title_html}</div>'
            f'<div style="font-size:12px;color:#475569;margin-bottom:8px;">Source: <strong>{source}</strong></div>'
            f'<p style="margin:0;font-size:14px;line-height:1.55;color:#334155;">{description}</p>'
            f"{link_html}"
            "</div>"
        )

    return "".join(cards)


def build_report_html(
    weather,
    international_news,
    indian_news,
    report_time=None,
    city=CITY,
):
    """Build a responsive HTML email template for the daily weather and news report."""
    now = report_time or datetime.now()
    formatted_date = now.strftime("%A, %d %B %Y %I:%M %p")
    safe_city = html.escape(str(weather.get("city") if weather else city))

    if weather:
        temp = html.escape(str(weather["temperature"]))
        condition = html.escape(str(weather["condition"]))
        humidity = html.escape(str(weather["humidity"]))
        wind_speed = html.escape(str(weather["wind_speed"]))
        weather_section = f"""
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0"
               style="border-collapse:separate;border-spacing:8px 0;margin:0 -8px;">
          <tr>
            <td width="25%" style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:12px;text-align:center;">
              <div style="font-size:11px;text-transform:uppercase;letter-spacing:0.5px;color:#1e40af;">Temperature</div>
              <div style="font-size:20px;font-weight:700;color:#0f172a;margin-top:4px;">{temp} &deg;C</div>
            </td>
            <td width="25%" style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:12px;text-align:center;">
              <div style="font-size:11px;text-transform:uppercase;letter-spacing:0.5px;color:#1e40af;">Condition</div>
              <div style="font-size:15px;font-weight:700;color:#0f172a;margin-top:6px;">{condition}</div>
            </td>
            <td width="25%" style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:12px;text-align:center;">
              <div style="font-size:11px;text-transform:uppercase;letter-spacing:0.5px;color:#1e40af;">Humidity</div>
              <div style="font-size:20px;font-weight:700;color:#0f172a;margin-top:4px;">{humidity}%</div>
            </td>
            <td width="25%" style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:12px;text-align:center;">
              <div style="font-size:11px;text-transform:uppercase;letter-spacing:0.5px;color:#1e40af;">Wind Speed</div>
              <div style="font-size:18px;font-weight:700;color:#0f172a;margin-top:4px;">{wind_speed} m/s</div>
            </td>
          </tr>
        </table>
        """
    else:
        weather_section = (
            '<p style="margin:0;padding:14px 16px;background:#fef2f2;'
            'border:1px solid #fecaca;border-radius:8px;color:#991b1b;font-size:14px;">'
            "Weather data is currently unavailable. Please verify OPENWEATHER_API_KEY and network connectivity."
            "</p>"
        )

    intl_cards = _render_news_cards_html(
        international_news,
        "No international news articles available at this time.",
    )
    india_cards = _render_news_cards_html(
        indian_news,
        "No Indian news articles available at this time.",
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Daily Weather &amp; News Briefing</title>
</head>
<body style="margin:0;padding:0;background-color:#f1f5f9;font-family:Arial,Helvetica,sans-serif;color:#1e293b;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f1f5f9;padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0"
               style="max-width:640px;background-color:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">
          <tr>
            <td style="background:#0f172a;padding:26px 28px;color:#ffffff;">
              <div style="font-size:12px;text-transform:uppercase;letter-spacing:1px;color:#93c5fd;font-weight:700;">
                Weather &amp; News Automation Agent
              </div>
              <h1 style="margin:6px 0 4px 0;font-size:24px;line-height:1.25;color:#ffffff;">
                Daily Weather &amp; News Briefing
              </h1>
              <div style="font-size:13px;color:#cbd5e1;">
                {html.escape(formatted_date)} &bull; {safe_city}
              </div>
            </td>
          </tr>

          <tr>
            <td style="padding:24px 28px 8px 28px;">
              <h2 style="margin:0 0 12px 0;font-size:17px;color:#0f172a;border-bottom:2px solid #e2e8f0;padding-bottom:6px;">
                Current Weather &mdash; {safe_city}
              </h2>
              {weather_section}
            </td>
          </tr>

          <tr>
            <td style="padding:20px 28px 8px 28px;">
              <h2 style="margin:0 0 12px 0;font-size:17px;color:#0f172a;border-bottom:2px solid #e2e8f0;padding-bottom:6px;">
                International News Headlines
              </h2>
              {intl_cards}
            </td>
          </tr>

          <tr>
            <td style="padding:12px 28px 20px 28px;">
              <h2 style="margin:0 0 12px 0;font-size:17px;color:#0f172a;border-bottom:2px solid #e2e8f0;padding-bottom:6px;">
                Indian News Headlines
              </h2>
              {india_cards}
            </td>
          </tr>

          <tr>
            <td style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:16px 28px;text-align:center;font-size:12px;color:#64748b;">
              Generated automatically by your Weather &amp; News Automation Agent.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>
"""


def build_report_text(
    weather,
    international_news,
    indian_news,
    report_time=None,
    city=CITY,
):
    """Build a clean plain-text fallback version of the daily report."""
    now = report_time or datetime.now()
    lines = [
        "WEATHER AND NEWS AUTOMATION AGENT",
        f"Date: {now.strftime('%d-%m-%Y %H:%M')}",
        "",
        f"=== CURRENT WEATHER ({weather['city'] if weather else city}) ===",
    ]

    if weather:
        lines.extend(
            [
                f"City: {weather['city']}",
                f"Temperature: {weather['temperature']} °C",
                f"Condition: {weather['condition']}",
                f"Humidity: {weather['humidity']}%",
                f"Wind Speed: {weather['wind_speed']} m/s",
            ]
        )
    else:
        lines.append("Weather data unavailable.")

    def _append_news_section(heading, articles):
        lines.extend(["", f"=== {heading} ==="])
        if not articles:
            lines.append("No news articles available.")
            return
        for idx, item in enumerate(articles, start=1):
            lines.extend(
                [
                    f"{idx}. {item.get('title', 'No title')}",
                    f"   Description: {item.get('description', 'Not available')}",
                    f"   Source: {item.get('source', 'Unknown')}",
                    f"   URL: {item.get('url', 'Not available')}",
                ]
            )

    _append_news_section("INTERNATIONAL NEWS", international_news)
    _append_news_section("INDIAN NEWS", indian_news)

    return "\n".join(lines)


def build_test_email_html(sender_email, recipients, smtp_server, smtp_port, test_time=None):
    """Build an HTML test email to verify Gmail SMTP connectivity and formatting."""
    now = test_time or datetime.now()
    timestamp = html.escape(now.strftime("%A, %d %B %Y %I:%M:%S %p"))
    safe_sender = html.escape(sender_email)
    safe_recipients = html.escape(", ".join(recipients))
    safe_server = html.escape(f"{smtp_server}:{smtp_port}")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>Test Email - Weather &amp; News Agent</title>
</head>
<body style="margin:0;padding:24px;background:#f1f5f9;font-family:Arial,Helvetica,sans-serif;color:#1e293b;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0"
               style="max-width:560px;background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden;">
          <tr>
            <td style="background:#0f172a;padding:20px 24px;color:#ffffff;">
              <h2 style="margin:0;font-size:20px;">Gmail SMTP Test Successful</h2>
              <div style="font-size:13px;color:#cbd5e1;margin-top:4px;">Weather &amp; News Automation Agent</div>
            </td>
          </tr>
          <tr>
            <td style="padding:22px 24px;font-size:14px;line-height:1.6;">
              <p style="margin:0 0 12px 0;">
                This is a verification email confirming that your Gmail SMTP credentials, TLS connection,
                and recipient configuration are working properly.
              </p>
              <table role="presentation" width="100%" cellspacing="0" cellpadding="6"
                     style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;font-size:13px;">
                <tr><td><strong>Timestamp:</strong></td><td>{timestamp}</td></tr>
                <tr><td><strong>Sender:</strong></td><td>{safe_sender}</td></tr>
                <tr><td><strong>Recipient(s):</strong></td><td>{safe_recipients}</td></tr>
                <tr><td><strong>SMTP Endpoint:</strong></td><td>{safe_server}</td></tr>
              </table>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>
"""


def build_test_email_text(sender_email, recipients, smtp_server, smtp_port, test_time=None):
    now = test_time or datetime.now()
    return (
        "Gmail SMTP Test Successful - Weather & News Automation Agent\n\n"
        f"Timestamp: {now.strftime('%d-%m-%Y %H:%M:%S')}\n"
        f"Sender: {sender_email}\n"
        f"Recipient(s): {', '.join(recipients)}\n"
        f"SMTP Endpoint: {smtp_server}:{smtp_port}\n"
    )


def inspect_email_payload(message, max_bytes=MAX_EMAIL_SIZE_BYTES):
    """Verify email size and attachments before opening an SMTP connection."""
    raw_bytes = message.as_string().encode("utf-8")
    total_bytes = len(raw_bytes)
    parts = list(message.walk())
    attachments = []

    for part in parts:
        if part.is_multipart():
            continue
        disposition = (part.get_content_disposition() or "").lower()
        filename = part.get_filename()
        if disposition == "attachment" or filename:
            attachments.append(filename or "unnamed_attachment")
            if filename:
                ext = Path(filename).suffix.lower()
                if ext in BLOCKED_ATTACHMENT_EXTENSIONS:
                    raise ValueError(
                        f"Blocked attachment type '{ext}' in '{filename}'."
                    )

    print(
        f"[Email Check] Payload size: {total_bytes / 1024:.2f} KB "
        f"(limit: {max_bytes / (1024 * 1024):.0f} MB), "
        f"parts: {len(parts)}, attachments: {len(attachments)}"
    )

    if total_bytes > max_bytes:
        raise ValueError(
            f"Email payload ({total_bytes / (1024 * 1024):.2f} MB) exceeds "
            f"Gmail's {max_bytes / (1024 * 1024):.0f} MB size limit."
        )

    return {
        "total_bytes": total_bytes,
        "parts": len(parts),
        "attachments": attachments,
    }


def _close_smtp_quietly(server):
    """Close an SMTP session cleanly without letting QUIT errors mask earlier results."""
    if server is None:
        return
    try:
        server.quit()
    except (smtplib.SMTPException, OSError):
        try:
            server.close()
        except OSError:
            pass


def _open_smtp_session(
    smtp_server=DEFAULT_SMTP_SERVER,
    smtp_port=DEFAULT_SMTP_PORT,
    timeout=SMTP_TIMEOUT_SECONDS,
    max_attempts=3,
):
    """Connect to Gmail SMTP, run EHLO, STARTTLS, and post-TLS EHLO with transient retries."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1.")

    context = ssl.create_default_context()

    for attempt in range(1, max_attempts + 1):
        server = None
        stage = "Connecting to Gmail"
        try:
            if smtp_port == 465:
                print(
                    f"[SMTP] Connecting to Gmail over SSL "
                    f"({smtp_server}:{smtp_port}, timeout={timeout}s)..."
                )
                server = smtplib.SMTP_SSL(
                    smtp_server, smtp_port, timeout=timeout, context=context
                )
                print("[SMTP] SSL connection established.")

                stage = "EHLO"
                print("[SMTP] Sending EHLO...")
                ehlo_code, _ = server.ehlo()
                print(f"[SMTP] EHLO succeeded (code {ehlo_code}).")
            else:
                print(
                    f"[SMTP] Connecting to Gmail "
                    f"({smtp_server}:{smtp_port}, timeout={timeout}s)..."
                )
                server = smtplib.SMTP(smtp_server, smtp_port, timeout=timeout)
                print("[SMTP] Connection established.")

                stage = "EHLO"
                print("[SMTP] Sending EHLO...")
                ehlo_code, _ = server.ehlo()
                print(f"[SMTP] EHLO succeeded (code {ehlo_code}).")

                stage = "STARTTLS handshake"
                print("[SMTP] Starting STARTTLS handshake...")
                tls_code, _ = server.starttls(context=context)
                print(f"[SMTP] STARTTLS handshake succeeded (code {tls_code}).")

                stage = "EHLO (post-STARTTLS)"
                print("[SMTP] Sending EHLO after STARTTLS...")
                ehlo2_code, _ = server.ehlo()
                print(f"[SMTP] Post-STARTTLS EHLO succeeded (code {ehlo2_code}).")

            return server

        except ssl.SSLError as error:
            _close_smtp_quietly(server)
            error.smtp_stage = stage
            raise
        except TRANSIENT_NETWORK_EXCEPTIONS as error:
            _close_smtp_quietly(server)
            error.smtp_stage = stage
            print(
                f"[SMTP - {stage}] Temporary network failure on attempt "
                f"{attempt}/{max_attempts} ({type(error).__name__}): {error}"
            )
            if attempt == max_attempts:
                raise
            delay = 2 * attempt
            print(f"[SMTP] Retrying connection in {delay}s...")
            time.sleep(delay)
        except smtplib.SMTPException as error:
            _close_smtp_quietly(server)
            error.smtp_stage = stage
            raise

    raise RuntimeError("SMTP connection failed without an exception.")


def _authenticate_smtp(server, sender_email, app_password):
    """Authenticate against Gmail SMTP without letting AUTH LOGIN fallback mask 535 errors."""
    print("[SMTP] Authenticating with Gmail...")
    if len(app_password) != 16 or not app_password.isalnum():
        print(
            f"[SMTP Warning] GMAIL_APP_PASSWORD is {len(app_password)} characters "
            "(a standard Google App Password is 16 alphanumeric characters)."
        )

    auth_features = (
        server.esmtp_features.get("auth", "")
        if isinstance(getattr(server, "esmtp_features", None), dict)
        else ""
    )
    if isinstance(auth_features, str) and "PLAIN" in auth_features.split():
        # Use AUTH PLAIN only so smtplib.login() does not send a second AUTH LOGIN
        # after a 535 rejection (which causes Gmail to drop the TCP connection).
        server.esmtp_features["auth"] = "PLAIN"

    server.login(sender_email, app_password)
    print("[SMTP] Gmail authentication succeeded.")


def _report_smtp_failure(stage, error, smtp_server, smtp_port, secret=None):
    """Report the exact SMTP stage, exception type, and safe error details."""
    exc_type = type(error).__name__
    safe_details = _sanitize_error(error, secret)

    if isinstance(error, smtplib.SMTPAuthenticationError):
        print(
            f"[SMTP - {stage}] {exc_type}: {safe_details}. "
            "Verify SENDER_EMAIL and ensure GMAIL_APP_PASSWORD is a valid 16-character "
            "Google App Password (2-Step Verification must be enabled)."
        )
    elif isinstance(error, smtplib.SMTPRecipientsRefused):
        refused = ", ".join(error.recipients.keys())
        print(
            f"[SMTP - {stage}] {exc_type}: Server refused recipient(s): {refused} "
            f"({safe_details})"
        )
    elif isinstance(error, smtplib.SMTPSenderRefused):
        print(f"[SMTP - {stage}] {exc_type}: Sender refused ({safe_details})")
    elif isinstance(error, ssl.SSLError):
        details = getattr(error, "reason", None) or safe_details
        print(
            f"[SMTP - {stage}] {exc_type} on {smtp_server}:{smtp_port}: {details}"
        )
    else:
        print(
            f"[SMTP - {stage}] {exc_type} on {smtp_server}:{smtp_port}: {safe_details}"
        )


def test_smtp_connection(smtp_server=None, smtp_port=None):
    """Test Gmail SMTP TCP connection, EHLO, STARTTLS handshake, and post-TLS EHLO."""
    print("\n========== SMTP CONNECTION TEST ==========")
    host = (smtp_server or os.getenv("SMTP_SERVER") or DEFAULT_SMTP_SERVER).strip()
    port_raw = str(smtp_port or os.getenv("SMTP_PORT") or DEFAULT_SMTP_PORT).strip()
    try:
        port = int(port_raw)
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        print(f"SMTP configuration error: invalid port '{port_raw}'.")
        return False

    server = None
    try:
        server = _open_smtp_session(
            smtp_server=host,
            smtp_port=port,
            timeout=SMTP_TIMEOUT_SECONDS,
        )
        print("[SMTP] Connection and STARTTLS handshake test passed.")
        return True
    except Exception as error:
        stage = getattr(error, "smtp_stage", "Connecting to Gmail")
        _report_smtp_failure(stage, error, host, port)
        return False
    finally:
        _close_smtp_quietly(server)


def test_smtp_authentication(recipient_override=None):
    """Test Gmail SMTP connection and App Password authentication without sending mail."""
    print("\n========== SMTP AUTHENTICATION TEST ==========")
    try:
        config = get_email_config(recipient_override=recipient_override)
    except ValueError as error:
        print(f"Email configuration error: {error}")
        return False

    server = None
    stage = "Connecting to Gmail"
    try:
        server = _open_smtp_session(
            smtp_server=config["smtp_server"],
            smtp_port=config["smtp_port"],
            timeout=SMTP_TIMEOUT_SECONDS,
        )
        stage = "Gmail authentication"
        _authenticate_smtp(server, config["sender_email"], config["app_password"])
        print("[SMTP] Authentication test passed.")
        return True
    except Exception as error:
        failed_stage = getattr(error, "smtp_stage", stage)
        _report_smtp_failure(
            failed_stage,
            error,
            config["smtp_server"],
            config["smtp_port"],
            secret=config["app_password"],
        )
        return False
    finally:
        _close_smtp_quietly(server)


def send_email(subject, html_body, plain_body=None, recipient_override=None):
    """Send a MIME email via Gmail SMTP with stage diagnostics and safe retry handling."""
    try:
        config = get_email_config(recipient_override=recipient_override)
    except ValueError as error:
        print(f"Email configuration error: {error}")
        return False

    message = MIMEMultipart("alternative")
    message["Subject"] = subject
    message["From"] = config["sender_email"]
    message["To"] = ", ".join(config["recipients"])
    message["Date"] = formatdate(localtime=True)

    if plain_body:
        message.attach(MIMEText(plain_body, "plain", "utf-8"))
    message.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        inspect_email_payload(message)
    except ValueError as error:
        print(f"[Email Check] Failed ({type(error).__name__}): {error}")
        return False

    smtp_server = config["smtp_server"]
    smtp_port = config["smtp_port"]
    server = None
    stage = "Connecting to Gmail"

    try:
        server = _open_smtp_session(
            smtp_server=smtp_server,
            smtp_port=smtp_port,
            timeout=SMTP_TIMEOUT_SECONDS,
        )
        stage = "Gmail authentication"
        _authenticate_smtp(server, config["sender_email"], config["app_password"])

        stage = "Sending email"
        print(
            f"[SMTP] Sending email to {len(config['recipients'])} recipient(s)..."
        )
        server.sendmail(
            config["sender_email"],
            config["recipients"],
            message.as_string(),
        )
        print(f"Email sent successfully to: {', '.join(config['recipients'])}")
        return True

    except Exception as error:
        failed_stage = getattr(error, "smtp_stage", stage)
        _report_smtp_failure(
            failed_stage,
            error,
            smtp_server,
            smtp_port,
            secret=config["app_password"],
        )
        return False
    finally:
        _close_smtp_quietly(server)


def send_weather_news_email(
    weather,
    international_news,
    indian_news,
    recipient_override=None,
    report_time=None,
):
    """Format and send the daily Weather & News HTML report email."""
    now = report_time or datetime.now()
    subject = f"Daily Weather & News Briefing ({CITY}) - {now.strftime('%d %b %Y')}"
    html_body = build_report_html(
        weather=weather,
        international_news=international_news,
        indian_news=indian_news,
        report_time=now,
        city=CITY,
    )
    plain_body = build_report_text(
        weather=weather,
        international_news=international_news,
        indian_news=indian_news,
        report_time=now,
        city=CITY,
    )
    return send_email(
        subject=subject,
        html_body=html_body,
        plain_body=plain_body,
        recipient_override=recipient_override,
    )


def send_test_email(recipient_override=None):
    """Send a standalone test email to verify Gmail SMTP credentials and recipients."""
    print("\n========== SENDING TEST EMAIL ==========")
    try:
        config = get_email_config(recipient_override=recipient_override)
    except ValueError as error:
        print(f"Email configuration error: {error}")
        return False

    now = datetime.now()
    subject = f"[Test] Weather & News Agent - SMTP Verification ({now.strftime('%d %b %Y %H:%M')})"
    html_body = build_test_email_html(
        sender_email=config["sender_email"],
        recipients=config["recipients"],
        smtp_server=config["smtp_server"],
        smtp_port=config["smtp_port"],
        test_time=now,
    )
    plain_body = build_test_email_text(
        sender_email=config["sender_email"],
        recipients=config["recipients"],
        smtp_server=config["smtp_server"],
        smtp_port=config["smtp_port"],
        test_time=now,
    )
    return send_email(
        subject=subject,
        html_body=html_body,
        plain_body=plain_body,
        recipient_override=recipient_override,
    )


def _parse_schedule_time(time_str=None):
    raw = (time_str or os.getenv("SCHEDULE_TIME") or DEFAULT_SCHEDULE_TIME).strip()
    parts = raw.split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid schedule time '{raw}'. Expected HH:MM (24-hour format).")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError as error:
        raise ValueError(f"Invalid schedule time '{raw}'. Expected HH:MM (24-hour format).") from error
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Schedule time out of range '{raw}'. Expected 00:00 to 23:59.")
    return hour, minute


def _next_scheduled_run(now, hour=7, minute=0):
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now >= target:
        target += timedelta(days=1)
    return target


def run_scheduler(schedule_time=None, recipient_override=None, max_runs=None):
    """Run the Weather & News email report automatically every morning at 07:00 AM."""
    hour, minute = _parse_schedule_time(schedule_time)
    next_run = _next_scheduled_run(datetime.now(), hour=hour, minute=minute)
    runs_completed = 0

    print("=" * 50)
    print(f"   DAILY EMAIL SCHEDULER ACTIVE ({hour:02d}:{minute:02d})")
    print("=" * 50)
    print(f"Next scheduled report: {next_run.strftime('%d-%m-%Y %H:%M:%S')}")
    print("Press Ctrl+C to stop the scheduler.")

    try:
        while max_runs is None or runs_completed < max_runs:
            now = datetime.now()
            remaining = (next_run - now).total_seconds()
            if remaining <= 0:
                print(f"\n[{now.strftime('%d-%m-%Y %H:%M:%S')}] Triggering scheduled morning report...")
                run_report(send_email_flag=True, recipient_override=recipient_override)
                runs_completed += 1
                next_run += timedelta(days=1)
                if max_runs is None or runs_completed < max_runs:
                    print(f"Next scheduled report: {next_run.strftime('%d-%m-%Y %H:%M:%S')}")
            else:
                time.sleep(min(30.0, remaining))
    except KeyboardInterrupt:
        print("\nScheduler stopped by user.")


def run_report(send_email_flag=None, recipient_override=None):
    """Execute weather and news retrieval and optionally send the HTML email report."""
    now = datetime.now()
    print("=" * 50)
    print("       WEATHER AND NEWS AUTOMATION AGENT")
    print("=" * 50)
    print("Date:", now.strftime("%d-%m-%Y %H:%M"))

    weather = get_weather()
    international_news = get_news("International News")
    if _get_gnews_api_key():
        # Respect GNews free-tier 1 request/second limit before fetching Indian news.
        time.sleep(1.2)
    indian_news = get_news("Indian News", country="in")

    email_ok = True
    should_send = send_email_flag is True or (
        send_email_flag is None
        and (has_email_config() or recipient_override is not None)
    )
    if should_send:
        print("\n========== EMAIL DELIVERY ==========")
        email_ok = send_weather_news_email(
            weather=weather,
            international_news=international_news,
            indian_news=indian_news,
            recipient_override=recipient_override,
            report_time=now,
        )
    elif send_email_flag is None:
        print("\n========== EMAIL DELIVERY ==========")
        print(
            "Email skipped: configure SENDER_EMAIL, GMAIL_APP_PASSWORD, "
            "and RECEIVER_EMAILS in .env to enable."
        )

    print("\n========== EXECUTION COMPLETED ==========")
    return email_ok


def main():
    """Preserve default behavior: run weather & news and send email if configured."""
    return run_report(send_email_flag=None)


def run_interactive_menu(recipient_override=None):
    """Interactive menu for manual email sending, test email, and 7:00 AM scheduling."""
    while True:
        print("\n" + "=" * 50)
        print("   WEATHER & NEWS EMAIL AUTOMATION MENU")
        print("=" * 50)
        print("1. Send Weather & News Email Now (Manual)")
        print("2. Send Test Email")
        print("3. Diagnose SMTP Connection & Authentication")
        print("4. Run Weather & News Only (Console)")
        print("5. Start Daily 7:00 AM Scheduler")
        print("6. Exit")

        choice = input("\nSelect an option (1-6): ").strip()
        if choice == "1":
            run_report(send_email_flag=True, recipient_override=recipient_override)
        elif choice == "2":
            send_test_email(recipient_override=recipient_override)
        elif choice == "3":
            if test_smtp_connection():
                test_smtp_authentication(recipient_override=recipient_override)
        elif choice == "4":
            run_report(send_email_flag=False)
        elif choice == "5":
            run_scheduler(recipient_override=recipient_override)
        elif choice == "6":
            print("Exiting.")
            break
        else:
            print("Invalid choice. Please enter a number from 1 to 6.")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Weather and News Automation Agent with Gmail SMTP delivery."
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--send-email",
        action="store_true",
        help="Manually fetch weather/news and send the HTML email report immediately.",
    )
    mode_group.add_argument(
        "--test-email",
        action="store_true",
        help="Send a test email to verify Gmail SMTP credentials and recipient setup.",
    )
    mode_group.add_argument(
        "--diagnose-smtp",
        action="store_true",
        help="Separately test Gmail SMTP connection/STARTTLS and authentication.",
    )
    mode_group.add_argument(
        "--schedule",
        action="store_true",
        help="Run the daily scheduler to send the report automatically at 07:00 AM.",
    )
    mode_group.add_argument(
        "--no-email",
        action="store_true",
        help="Run weather and news console output without sending an email.",
    )
    mode_group.add_argument(
        "--menu",
        action="store_true",
        help="Open an interactive menu for manual sending, test email, or scheduling.",
    )
    parser.add_argument(
        "--to",
        dest="recipient",
        default=None,
        help="Optional recipient email override (comma-separated for multiple).",
    )
    parser.add_argument(
        "--time",
        dest="schedule_time",
        default=None,
        help="Optional schedule time in HH:MM 24-hour format (default: 07:00).",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    if args.diagnose_smtp:
        conn_ok = test_smtp_connection()
        auth_ok = (
            test_smtp_authentication(recipient_override=args.recipient)
            if conn_ok
            else False
        )
        sys.exit(0 if (conn_ok and auth_ok) else 1)
    elif args.test_email:
        success = send_test_email(recipient_override=args.recipient)
        sys.exit(0 if success else 1)
    elif args.send_email:
        success = run_report(send_email_flag=True, recipient_override=args.recipient)
        sys.exit(0 if success else 1)
    elif args.no_email:
        run_report(send_email_flag=False)
    elif args.schedule:
        run_scheduler(
            schedule_time=args.schedule_time,
            recipient_override=args.recipient,
        )
    elif args.menu:
        run_interactive_menu(recipient_override=args.recipient)
    else:
        success = main()
        if not success:
            sys.exit(1)
