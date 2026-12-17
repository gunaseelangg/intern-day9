from datetime import datetime
from email import message_from_string
import io
import os
import smtplib
import socket
import ssl
import unittest
from unittest.mock import MagicMock, patch

import main as app


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class TestWeatherAndNewsAgent(unittest.TestCase):
    def setUp(self):
        self.env_patcher = patch.dict(
            os.environ,
            {
                "OPENWEATHER_API_KEY": "test_weather_key_secret",
                "GNEWS_API_KEY": "test_gnews_key_secret",
                "SENDER_EMAIL": "sender@gmail.com",
                "GMAIL_APP_PASSWORD": "abcd efgh ijkl mnop",
                "RECEIVER_EMAILS": "alice@example.com, bob@example.com",
                "SMTP_SERVER": "smtp.gmail.com",
                "SMTP_PORT": "587",
            },
            clear=True,
        )
        self.env_patcher.start()
        app.WEATHER_API_KEY = os.environ["OPENWEATHER_API_KEY"]
        app.GNEWS_API_KEY = os.environ["GNEWS_API_KEY"]

    def tearDown(self):
        self.env_patcher.stop()

    def test_get_weather_and_news_preserve_output_and_return_data(self):
        weather_payload = {
            "name": "Tiruppur",
            "main": {"temp": 31.5, "humidity": 58},
            "weather": [{"description": "clear sky"}],
            "wind": {"speed": 4.2},
        }
        intl_payload = {
            "articles": [
                {
                    "title": "Global Summit Opens",
                    "description": "Leaders discuss climate goals.",
                    "source": {"name": "World News"},
                    "url": "https://example.com/intl-1",
                }
            ]
        }
        india_payload = {
            "articles": [
                {
                    "title": "India Tech Growth",
                    "description": "New milestones in digital infrastructure.",
                    "source": {"name": "India Daily"},
                    "url": "https://example.com/india-1",
                }
            ]
        }

        with patch(
            "main.requests.get",
            side_effect=[
                FakeResponse(weather_payload),
                FakeResponse(intl_payload),
                FakeResponse(india_payload),
            ],
        ):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                weather = app.get_weather()
                intl = app.get_news("International News")
                india = app.get_news("Indian News", country="in")

        output = buf.getvalue()
        self.assertIn("========== WEATHER INFORMATION ==========", output)
        self.assertIn("City: Tiruppur", output)
        self.assertIn("Temperature: 31.5 °C", output)
        self.assertIn("========== INTERNATIONAL NEWS ==========", output)
        self.assertIn("Global Summit Opens", output)
        self.assertIn("========== INDIAN NEWS ==========", output)
        self.assertIn("India Tech Growth", output)

        self.assertEqual(weather["city"], "Tiruppur")
        self.assertEqual(len(intl), 1)
        self.assertEqual(len(india), 1)

    def test_html_template_contains_weather_news_descriptions_and_clickable_urls(self):
        weather = {
            "city": "Tiruppur",
            "temperature": 29.4,
            "condition": "Partly Cloudy",
            "humidity": 65,
            "wind_speed": 3.8,
        }
        intl_news = [
            {
                "title": "Global Economy Update & Outlook <2026>",
                "description": "Markets respond to steady growth.",
                "source": "Global Wire",
                "url": "https://news.example.com/global",
            }
        ]
        india_news = [
            {
                "title": "Chennai Metro Expansion",
                "description": "New phase approved for rapid transit.",
                "source": "National Herald",
                "url": "https://news.example.com/india",
            },
            {
                "title": "Unsafe Link Test",
                "description": "Should not render javascript href.",
                "source": "Test Source",
                "url": "javascript:alert(1)",
            },
        ]

        html_body = app.build_report_html(
            weather=weather,
            international_news=intl_news,
            indian_news=india_news,
            report_time=datetime(2026, 12, 17, 7, 0),
        )

        self.assertIn("Tiruppur", html_body)
        self.assertIn("29.4 &deg;C", html_body)
        self.assertIn("Partly Cloudy", html_body)
        self.assertIn("65%", html_body)
        self.assertIn("3.8 m/s", html_body)
        self.assertIn("International News Headlines", html_body)
        self.assertIn("Indian News Headlines", html_body)
        self.assertIn("Global Economy Update &amp; Outlook &lt;2026&gt;", html_body)
        self.assertIn("Markets respond to steady growth.", html_body)
        self.assertIn('href="https://news.example.com/global"', html_body)
        self.assertIn("New phase approved for rapid transit.", html_body)
        self.assertIn('href="https://news.example.com/india"', html_body)
        self.assertNotIn("javascript:alert(1)", html_body)

    def test_recipient_and_email_config_validation(self):
        cfg = app.get_email_config()
        self.assertEqual(cfg["sender_email"], "sender@gmail.com")
        self.assertEqual(cfg["recipients"], ["alice@example.com", "bob@example.com"])
        self.assertEqual(cfg["smtp_port"], 587)

        with self.assertRaises(ValueError):
            app.get_email_config(recipient_override="not-an-email")

        with patch.dict(os.environ, {"GMAIL_APP_PASSWORD": ""}, clear=False):
            with self.assertRaises(ValueError) as ctx:
                app.get_email_config()
            self.assertIn("GMAIL_APP_PASSWORD", str(ctx.exception))

    def test_full_email_workflow_starttls_mime_payload(self):
        weather_payload = {
            "name": "Tiruppur",
            "main": {"temp": 30.0, "humidity": 60},
            "weather": [{"description": "sunny"}],
            "wind": {"speed": 2.5},
        }
        news_payload = {
            "articles": [
                {
                    "title": "Headline One",
                    "description": "Summary one.",
                    "source": {"name": "Source A"},
                    "url": "https://example.com/1",
                }
            ]
        }

        smtp_instance = MagicMock()
        smtp_instance.ehlo.return_value = (250, b"OK")
        smtp_instance.starttls.return_value = (220, b"Ready")
        smtp_instance.esmtp_features = {"auth": "LOGIN PLAIN XOAUTH2"}

        with (
            patch(
                "main.requests.get",
                side_effect=[
                    FakeResponse(weather_payload),
                    FakeResponse(news_payload),
                    FakeResponse(news_payload),
                ],
            ),
            patch("main.smtplib.SMTP", return_value=smtp_instance) as smtp_cls,
        ):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                ok = app.run_report(send_email_flag=True)

        self.assertTrue(ok)
        smtp_cls.assert_called_once_with("smtp.gmail.com", 587, timeout=30)
        self.assertEqual(smtp_instance.ehlo.call_count, 2)
        smtp_instance.starttls.assert_called_once()
        self.assertEqual(smtp_instance.esmtp_features["auth"], "PLAIN")
        smtp_instance.login.assert_called_once_with(
            "sender@gmail.com", "abcdefghijklmnop"
        )
        smtp_instance.sendmail.assert_called_once()

        sender_arg, recipients_arg, raw_mime = smtp_instance.sendmail.call_args[0]
        self.assertEqual(sender_arg, "sender@gmail.com")
        self.assertEqual(recipients_arg, ["alice@example.com", "bob@example.com"])

        parsed_msg = message_from_string(raw_mime)
        self.assertIn("Daily Weather & News Briefing (Tiruppur)", parsed_msg["Subject"])
        self.assertTrue(parsed_msg.is_multipart())
        parts = parsed_msg.get_payload()
        self.assertEqual(len(parts), 2)
        self.assertEqual(parts[0].get_content_type(), "text/plain")
        self.assertEqual(parts[1].get_content_type(), "text/html")

        html_decoded = parts[1].get_payload(decode=True).decode("utf-8")
        self.assertIn("Headline One", html_decoded)
        self.assertIn("https://example.com/1", html_decoded)

        # Ensure secrets are never exposed in console output
        out = buf.getvalue()
        self.assertNotIn("abcd efgh ijkl mnop", out)
        self.assertNotIn("abcdefghijklmnop", out)
        self.assertNotIn("test_weather_key_secret", out)
        self.assertNotIn("test_gnews_key_secret", out)

    def test_send_test_email_and_ssl_port_465(self):
        smtp_ssl_instance = MagicMock()
        smtp_ssl_instance.ehlo.return_value = (250, b"OK")

        with (
            patch.dict(os.environ, {"SMTP_PORT": "465"}, clear=False),
            patch("main.smtplib.SMTP_SSL", return_value=smtp_ssl_instance) as ssl_cls,
        ):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                ok = app.send_test_email(recipient_override="qa@example.com")

        self.assertTrue(ok)
        ssl_cls.assert_called_once()
        smtp_ssl_instance.login.assert_called_once_with(
            "sender@gmail.com", "abcdefghijklmnop"
        )
        sender_arg, recipients_arg, raw_mime = smtp_ssl_instance.sendmail.call_args[0]
        self.assertEqual(sender_arg, "sender@gmail.com")
        self.assertEqual(recipients_arg, ["qa@example.com"])
        self.assertIn("[Test] Weather & News Agent", raw_mime)

    def test_smtp_auth_and_network_error_handling_no_secret_leak(self):
        smtp_instance = MagicMock()
        smtp_instance.ehlo.return_value = (250, b"OK")
        smtp_instance.starttls.return_value = (220, b"Ready")
        smtp_instance.login.side_effect = smtplib.SMTPAuthenticationError(
            535, b"5.7.8 Username and Password not accepted abcdefghijklmnop"
        )

        with patch("main.smtplib.SMTP", return_value=smtp_instance) as smtp_cls:
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                ok_auth = app.send_test_email()

        self.assertFalse(ok_auth)
        smtp_cls.assert_called_once()
        auth_out = buf.getvalue()
        self.assertIn("Gmail authentication", auth_out)
        self.assertIn("SMTPAuthenticationError", auth_out)
        self.assertNotIn("abcd efgh ijkl mnop", auth_out)
        self.assertNotIn("abcdefghijklmnop", auth_out)

        with (
            patch(
                "main.smtplib.SMTP",
                side_effect=socket.gaierror(-2, "Name or service not known"),
            ) as net_cls,
            patch("main.time.sleep") as mock_sleep,
        ):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                ok_net = app.send_test_email()

        self.assertFalse(ok_net)
        self.assertEqual(net_cls.call_count, 3)
        self.assertEqual(mock_sleep.call_count, 2)
        net_out = buf.getvalue()
        self.assertIn("Connecting to Gmail", net_out)
        self.assertIn("gaierror", net_out)

        smtp_instance.login.side_effect = None
        smtp_instance.starttls.side_effect = ssl.SSLError("TLSV1_ALERT")
        with patch("main.smtplib.SMTP", return_value=smtp_instance) as ssl_err_cls:
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                ok_ssl = app.send_test_email()

        self.assertFalse(ok_ssl)
        ssl_err_cls.assert_called_once()
        ssl_out = buf.getvalue()
        self.assertIn("STARTTLS handshake", ssl_out)
        self.assertIn("SSLError", ssl_out)

    def test_scheduler_7am_next_run_and_execution(self):
        before_7am = datetime(2026, 12, 17, 6, 30, 0)
        after_7am = datetime(2026, 12, 17, 7, 0, 1)

        self.assertEqual(
            app._next_scheduled_run(before_7am, 7, 0),
            datetime(2026, 12, 17, 7, 0, 0),
        )
        self.assertEqual(
            app._next_scheduled_run(after_7am, 7, 0),
            datetime(2026, 12, 18, 7, 0, 0),
        )

        # Simulate waiting once and then reaching 07:00
        times = [
            datetime(2026, 12, 17, 6, 59, 50),  # initial _next_scheduled_run
            datetime(2026, 12, 17, 6, 59, 50),  # first loop check -> sleeps 10s
            datetime(2026, 12, 17, 7, 0, 0),    # second loop check -> triggers run
        ]
        with (
            patch("main.datetime") as mock_dt,
            patch("main.time.sleep") as mock_sleep,
            patch("main.run_report", return_value=True) as mock_run_report,
        ):
            mock_dt.now.side_effect = times
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                app.run_scheduler(schedule_time="07:00", max_runs=1)

        mock_sleep.assert_called_once_with(10.0)
        mock_run_report.assert_called_once_with(
            send_email_flag=True, recipient_override=None
        )

    def test_cli_flags_and_interactive_menu(self):
        parsed_send = app.parse_args(["--send-email", "--to", "one@example.com"])
        self.assertTrue(parsed_send.send_email)
        self.assertEqual(parsed_send.recipient, "one@example.com")

        parsed_test = app.parse_args(["--test-email"])
        self.assertTrue(parsed_test.test_email)

        parsed_sched = app.parse_args(["--schedule", "--time", "07:00"])
        self.assertTrue(parsed_sched.schedule)
        self.assertEqual(parsed_sched.schedule_time, "07:00")

        with (
            patch("builtins.input", side_effect=["2", "6"]),
            patch("main.send_test_email", return_value=True) as mock_test_email,
        ):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                app.run_interactive_menu(recipient_override="menu@example.com")

        mock_test_email.assert_called_once_with(recipient_override="menu@example.com")

    def test_api_request_errors_do_not_expose_keys(self):
        import requests

        with patch(
            "main.requests.get",
            side_effect=[
                requests.RequestException(
                    "401 Client Error for url: https://api.openweathermap.org/data/2.5/weather?appid=test_weather_key_secret"
                ),
                requests.RequestException(
                    "403 Client Error for url: https://gnews.io/api/v4/top-headlines?token=test_gnews_key_secret"
                ),
            ],
        ):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                weather = app.get_weather()
                news = app.get_news("International News")

        self.assertIsNone(weather)
        self.assertEqual(news, [])
        out = buf.getvalue()
        self.assertNotIn("test_weather_key_secret", out)
        self.assertNotIn("test_gnews_key_secret", out)
        self.assertIn("***", out)

    def test_separate_connection_auth_retry_and_payload_checks(self):
        smtp_instance = MagicMock()
        smtp_instance.ehlo.return_value = (250, b"OK")
        smtp_instance.starttls.return_value = (220, b"Ready")

        # Temporary network failure on attempt 1, succeeds on attempt 2
        with (
            patch(
                "main.smtplib.SMTP",
                side_effect=[TimeoutError("timed out"), smtp_instance, smtp_instance],
            ),
            patch("main.time.sleep") as mock_sleep,
        ):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                conn_ok = app.test_smtp_connection()
                auth_ok = app.test_smtp_authentication()

        self.assertTrue(conn_ok)
        self.assertTrue(auth_ok)
        mock_sleep.assert_called_once_with(2)
        conn_out = buf.getvalue()
        self.assertIn("Connecting to Gmail", conn_out)
        self.assertIn("Sending EHLO", conn_out)
        self.assertIn("Starting STARTTLS handshake", conn_out)
        self.assertIn("Sending EHLO after STARTTLS", conn_out)
        self.assertIn("Authenticating with Gmail", conn_out)

        from email.mime.application import MIMEApplication
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText

        oversized_msg = MIMEMultipart()
        oversized_msg.attach(MIMEText("x" * 200, "plain", "utf-8"))
        with self.assertRaises(ValueError):
            app.inspect_email_payload(oversized_msg, max_bytes=100)

        bad_attach_msg = MIMEMultipart()
        att = MIMEApplication(b"binary", Name="payload.exe")
        att["Content-Disposition"] = 'attachment; filename="payload.exe"'
        bad_attach_msg.attach(att)
        with self.assertRaises(ValueError):
            app.inspect_email_payload(bad_attach_msg)

    def test_gnews_filtering_invalid_key_and_rate_limit(self):
        import requests

        resp_401 = MagicMock()
        resp_401.status_code = 401
        err_401 = requests.HTTPError(
            "401 Unauthorized for url: https://gnews.io/api/v4/top-headlines?apikey=test_gnews_key_secret",
            response=resp_401,
        )
        resp_401.raise_for_status.side_effect = err_401

        with patch("main.requests.get", return_value=resp_401):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                articles = app.get_news("International News")

        self.assertEqual(articles, [])
        out_401 = buf.getvalue()
        self.assertIn("Invalid or unauthorized GNEWS_API_KEY (HTTP 401)", out_401)
        self.assertNotIn("test_gnews_key_secret", out_401)

        resp_429 = MagicMock()
        resp_429.status_code = 429
        err_429 = requests.HTTPError("429 Too Many Requests", response=resp_429)
        resp_429.raise_for_status.side_effect = err_429

        ok_payload = FakeResponse(
            {
                "articles": [
                    {
                        "title": "India Economy Update",
                        "description": "Growth remains steady.",
                        "source": {"name": "Economic Times"},
                        "url": "https://example.com/in-1",
                    }
                ]
            }
        )

        with (
            patch("main.requests.get", side_effect=[resp_429, ok_payload]) as mock_get,
            patch("main.time.sleep") as mock_sleep,
        ):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                indian = app.get_news("Indian News", country="in")

        self.assertEqual(len(indian), 1)
        self.assertEqual(indian[0]["title"], "India Economy Update")
        mock_sleep.assert_called_once_with(1.5)
        called_params = mock_get.call_args[1]["params"]
        self.assertEqual(called_params["country"], "in")
        self.assertEqual(called_params["category"], "nation")
        self.assertEqual(called_params["apikey"], "test_gnews_key_secret")

        # Verify hint when NEWS_API_KEY is used instead of GNEWS_API_KEY
        app.GNEWS_API_KEY = ""
        with patch.dict(
            os.environ, {"GNEWS_API_KEY": "", "NEWS_API_KEY": "wrong_var"}, clear=False
        ):
            buf = io.StringIO()
            with patch("sys.stdout", buf):
                missing_res = app.get_news("International News")

        self.assertEqual(missing_res, [])
        self.assertIn("rename it to GNEWS_API_KEY", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
