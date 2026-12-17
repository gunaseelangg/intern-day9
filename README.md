# Weather and News Agent

A small Python app that fetches the weather and the latest news, prints a report, and can email it to you. It runs automatically every day using GitHub Actions.

## Features

- Current weather: city, temperature, condition, humidity, wind speed, cloud cover, pressure
- Air quality (US AQI, PM2.5, PM10)
- Hourly forecast for the next 12 hours and a 3-day forecast
- 2 international and 2 Indian news headlines with description, source and URL
- Optional email delivery through Gmail
- Daily scheduled runs plus a manual "Run workflow" button

## Tech stack

- Python 3.9+ (standard library only; Windows also needs `tzdata`)
- [Open-Meteo](https://open-meteo.com) for weather and air quality (no API key)
- [GNews](https://gnews.io) for news (free API key)
- GitHub Actions for scheduling

## Project structure

```text
.
├── main.py                       # The application
├── requirements.txt              # Dependencies
├── README.md                     # This file
└── .github/
    └── workflows/
        └── weather-news.yml      # GitHub Actions workflow
```

## Environment variables

| Name | Required? | Description |
|---|---|---|
| `GNEWS_API_KEY` | Yes, for news | API key from gnews.io |
| `SENDER_EMAIL` | Only for email | Gmail address that sends the report |
| `GMAIL_APP_PASSWORD` | Only for email | 16-character Google App Password |
| `RECEIVER_EMAILS` | Only for email | One or more addresses, separated by commas |

Email is skipped unless all three email variables are set. Never write these values into the code or commit them to Git.

## Run locally

1. Clone the repository:

   ```bash
   git clone https://github.com/YOUR_USERNAME/YOUR_REPO.git
   cd YOUR_REPO
   ```

2. Install the dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Set your API key and run the app.

   **Windows (PowerShell)**

   ```powershell
   $env:GNEWS_API_KEY="your_gnews_key"
   python main.py
   ```

   **Mac / Linux**

   ```bash
   export GNEWS_API_KEY="your_gnews_key"
   python3 main.py
   ```

To test email locally, set `SENDER_EMAIL`, `GMAIL_APP_PASSWORD` and `RECEIVER_EMAILS` the same way before running.

## Run on GitHub Actions

1. Push the project to GitHub.
2. Open **Settings → Secrets and variables → Actions → New repository secret**.
3. Add `GNEWS_API_KEY`, and the three email secrets if you want email.
4. Open **Actions → Weather and News → Run workflow**.
5. Open the run, click the **weather-news** job, and expand **Run the weather and news app** to see the report.

## Gmail App Password

1. Turn on 2-Step Verification in your Google Account.
2. Create an App Password at <https://myaccount.google.com/apppasswords>.
3. Use the 16-character password as `GMAIL_APP_PASSWORD`. Your normal Gmail password will not work.

## Schedule

The workflow runs every day at **7:00 AM IST**. GitHub Actions cron uses **UTC**, and IST is UTC + 5:30.

To change the time, edit the `cron` line in `.github/workflows/weather-news.yml`:

| Time (IST) | Cron (UTC) |
|---|---|
| 7:00 AM | `30 1 * * *` |
| 9:00 AM | `30 3 * * *` |
| 6:00 PM | `30 12 * * *` |

## Customisation

Edit the configuration section near the top of `main.py`:

| Setting | Default | Meaning |
|---|---|---|
| `CITY_NAME` | `Tirupur, Tamil Nadu` | Name shown in the report |
| `LATITUDE`, `LONGITUDE` | `11.1`, `77.35` | Location used for the weather |
| `TIMEZONE` | `Asia/Kolkata` | Timezone for dates and times |
| `HOURS_AHEAD` | `12` | Hours covered by the hourly forecast |
| `FORECAST_DAYS` | `3` | Days in the daily forecast |
| `NEWS_PER_SECTION` | `2` | Articles per news section |

Changing `CITY_NAME` only changes the label. To get weather for another city, change `LATITUDE` and `LONGITUDE` too.

## Troubleshooting

| Problem | Solution |
|---|---|
| `GNEWS_API_KEY is not set` | Set the environment variable locally, or add the repository secret on GitHub |
| `HTTP 401 from gnews.io` | The API key is wrong. Copy it again from gnews.io |
| `HTTP 403` or `429 from gnews.io` | You may have hit a plan or rate limit. Check your GNews dashboard |
| `Gmail rejected the login` | Use an App Password and check that `SENDER_EMAIL` is the same account |
| Timezone not found on Windows | Run `pip install -r requirements.txt` |
| Scheduled run is late | GitHub can delay scheduled runs when it is busy |
| Scheduled runs stopped | GitHub disables them in public repos after 60 days without activity. Re-enable the workflow in the Actions tab |

## Notes

- The GNews free plan delays articles by about 12 hours and is for non-commercial use.
- A news failure shows as a warning and the run continues. A weather failure or a configured email that fails to send marks the run as failed.
