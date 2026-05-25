import os
import time
import requests
import resend
from datetime import datetime, timedelta
from dotenv import load_dotenv

load_dotenv()

STOCKS = ["AAPL", "NVDA", "MSFT", "GOOGL", "META", "CMG", "BKNG"]
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
FINNHUB_API_KEY   = os.getenv("FINNHUB_API_KEY")
RESEND_API_KEY    = os.getenv("RESEND_API_KEY")
EMAIL_FROM        = os.getenv("EMAIL_FROM")
EMAIL_TO          = ["haulobag@gmail.com"]


def get_price(ticker):
    try:
        import yfinance as yf
        stock = yf.Ticker(ticker)
        hist  = stock.history(period="5d", auto_adjust=True)
        if hist.empty:
            print(f"  No price data for {ticker}")
            return None
        latest = hist.iloc[-1]
        prev   = hist.iloc[-2] if len(hist) >= 2 else hist.iloc[-1]
        current_price = round(float(latest["Close"]), 2)
        prev_price    = round(float(prev["Close"]), 2)
        change_pct    = round(((current_price - prev_price) / prev_price) * 100, 2)
        volume        = int(latest["Volume"])
        avg_volume    = int(hist["Volume"].mean())
        hist_1y  = stock.history(period="1y", auto_adjust=True)
        high_52w = round(float(hist_1y["High"].max()), 2) if not hist_1y.empty else "N/A"
        low_52w  = round(float(hist_1y["Low"].min()),  2) if not hist_1y.empty else "N/A"
        date_str = hist.index[-1].strftime("%Y-%m-%d")
        print(f"  {ticker}: ${current_price} ({change_pct:+.2f}%) on {date_str}")
        return {
            "ticker": ticker, "price": current_price, "prev_price": prev_price,
            "change_pct": change_pct, "direction": "up" if change_pct >= 0 else "down",
            "volume": volume, "avg_volume": avg_volume,
            "unusual_vol": volume > avg_volume * 1.8,
            "high_52w": high_52w, "low_52w": low_52w, "date": date_str,
        }
    except Exception as e:
        print(f"  Price failed for {ticker}: {e}")
        return None


def get_news(ticker):
    if not FINNHUB_API_KEY:
        return []
    end   = datetime.now().strftime("%Y-%m-%d")
    start = (datetime.now() - timedelta(days=4)).strftime("%Y-%m-%d")
    try:
        r = requests.get("https://finnhub.io/api/v1/company-news", params={
            "symbol": ticker, "from": start, "to": end, "token": FINNHUB_API_KEY,
        }, timeout=10)
        r.raise_for_status()
        articles = r.json()
        cleaned = []
        for a in articles[:6]:
            headline = a.get("headline", "").strip()
            source   = a.get("source", "").strip()
            if headline:
                cleaned.append(f"[{source}] {headline}")
        print(f"  {ticker}: {len(cleaned)} news articles")
        return cleaned
    except Exception as e:
        print(f"  News failed for {ticker}: {e}")
        return []


def get_earnings(ticker):
    if not FINNHUB_API_KEY:
        return {}
    result = {}
    try:
        today  = datetime.now().strftime("%Y-%m-%d")
        future = (datetime.now() + timedelta(days=90)).strftime("%Y-%m-%d")
        r = requests.get("https://finnhub.io/api/v1/calendar/earnings", params={
            "from": today, "to": future, "symbol": ticker, "token": FINNHUB_API_KEY,
        }, timeout=10)
        r.raise_for_status()
        data = r.json().get("earningsCalendar", [])
        if data:
            next_e = data[0]
            result["next_date"]    = next_e.get("date", "Unknown")
            result["eps_estimate"] = next_e.get("epsEstimate", "N/A")
    except Exception as e:
        print(f"  Earnings calendar failed for {ticker}: {e}")
    try:
        r = requests.get("https://finnhub.io/api/v1/stock/earnings", params={
            "symbol": ticker, "token": FINNHUB_API_KEY,
        }, timeout=10)
        r.raise_for_status()
        surprises = r.json()
        if surprises:
            last = surprises[0]
            actual   = last.get("actual",   None)
            estimate = last.get("estimate", None)
            period   = last.get("period",   "")
            if actual is not None and estimate is not None and estimate != 0:
                surprise_pct = round(((actual - estimate) / abs(estimate)) * 100, 1)
                result["last_quarter"]  = period
                result["last_actual"]   = actual
                result["last_estimate"] = estimate
                result["surprise_pct"]  = surprise_pct
                result["beat_miss"]     = "BEAT" if surprise_pct > 0 else "MISSED"
    except Exception as e:
        print(f"  Earnings surprise failed for {ticker}: {e}")
    if result:
        print(f"  {ticker}: earnings data fetched")
    return result


def summarize(ticker, price, news, earnings):
    if not ANTHROPIC_API_KEY:
        return "No ANTHROPIC_API_KEY found in .env"
    if not price:
        return "Price data unavailable."

    news_block = "\n".join(f"  - {n}" for n in news) if news else "  No recent news found."

    earnings_block = ""
    if earnings.get("next_date"):
        earnings_block += f"  Next earnings: {earnings['next_date']}, EPS estimate: {earnings.get('eps_estimate', 'N/A')}\n"
    if earnings.get("beat_miss"):
        earnings_block += f"  Last quarter ({earnings.get('last_quarter','')}): EPS ${earnings.get('last_actual')} vs estimate ${earnings.get('last_estimate')} — {earnings['beat_miss']} by {earnings.get('surprise_pct')}%\n"
    if not earnings_block:
        earnings_block = "  No earnings data available.\n"

    prompt = f"""You are writing a daily stock digest. Use ONLY the data below.
Do NOT invent any facts, prices, or news not listed here.

STOCK: {ticker}
DATE: {price['date']}
PRICE: ${price['price']} (previous: ${price['prev_price']})
CHANGE: {price['change_pct']:+.2f}% ({price['direction']})
VOLUME: {price['volume']:,} (avg: {price['avg_volume']:,}{"  UNUSUAL" if price['unusual_vol'] else ""})
52-WEEK RANGE: ${price['low_52w']} — ${price['high_52w']}

NEWS:
{news_block}

EARNINGS:
{earnings_block}

Write EXACTLY in this format, no paragraphs, no markdown symbols like # or **:

PRICE ACTION: one sentence on the move and whether it is significant or routine.
NEWS CATALYST: one sentence on the most likely cause from news, or say no clear catalyst found.
EARNINGS: one sentence on next earnings date, EPS estimate, and last quarter beat or miss.
52-WEEK: one sentence on where price sits in the 52-week range.
SENTIMENT: Bullish / Bearish / Neutral / Mixed — one sentence reason.

Keep each line short and clear. No asterisks, no hashtags, no bold markers."""

    try:
        import anthropic
        client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        message = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=350,
            messages=[{"role": "user", "content": prompt}]
        )
        return message.content[0].text.strip()
    except Exception as e:
        return f"Claude error: {e}"


def format_summary_to_html(summary_text):
    """Converts the labeled lines from Claude into clean HTML bullet rows."""
    lines = summary_text.strip().split("\n")
    icons = {
        "PRICE ACTION":  "📈",
        "NEWS CATALYST": "📰",
        "EARNINGS":      "📅",
        "52-WEEK":       "📊",
        "SENTIMENT":     "💬",
    }
    html = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        matched = False
        for label, icon in icons.items():
            if line.upper().startswith(label):
                # Split on first colon
                parts = line.split(":", 1)
                content = parts[1].strip() if len(parts) > 1 else line
                html += f"""
                <div style="display:flex;gap:10px;margin-bottom:8px;align-items:flex-start;">
                    <span style="font-size:15px;min-width:22px;">{icon}</span>
                    <div>
                        <span style="font-weight:600;font-size:13px;color:#555;text-transform:uppercase;letter-spacing:0.04em;">{label}: </span>
                        <span style="font-size:14px;color:#222;line-height:1.6;">{content}</span>
                    </div>
                </div>"""
                matched = True
                break
        if not matched and line:
            html += f'<div style="font-size:14px;color:#444;margin-bottom:6px;">{line}</div>'
    return html


def build_email(results, date_str):
    rows = ""
    for ticker, price, earnings, summary in results:
        if price:
            arrow     = "▲" if price["change_pct"] >= 0 else "▼"
            color     = "#2e7d32" if price["change_pct"] >= 0 else "#c62828"
            change    = f"{price['change_pct']:+.2f}%"
            price_str = f"${price['price']}"
        else:
            arrow = ""; color = "#888"; change = "N/A"; price_str = "N/A"

        # Badges
        badges = ""
        if earnings.get("next_date"):
            badges += f"<span style='background:#fff8e1;color:#f57f17;padding:2px 10px;border-radius:4px;font-size:11px;margin-right:6px;'>📅 Earnings: {earnings['next_date']}</span>"
        if earnings.get("beat_miss"):
            bg   = "#e8f5e9" if earnings["beat_miss"] == "BEAT" else "#ffebee"
            tc   = "#2e7d32" if earnings["beat_miss"] == "BEAT" else "#c62828"
            badges += f"<span style='background:{bg};color:{tc};padding:2px 10px;border-radius:4px;font-size:11px;'>Last Q: {earnings['beat_miss']} {earnings.get('surprise_pct','')}%</span>"

        summary_html = format_summary_to_html(summary)

        rows += f"""
        <div style="margin-bottom:36px;padding-bottom:32px;border-bottom:1px solid #eee;">
            <div style="display:flex;align-items:baseline;gap:12px;margin-bottom:8px;flex-wrap:wrap;">
                <span style="font-size:22px;font-weight:700;">{ticker}</span>
                <span style="font-size:18px;color:{color};font-weight:600;">{arrow} {change}</span>
                <span style="font-size:16px;color:#444;">{price_str}</span>
            </div>
            <div style="margin-bottom:14px;">{badges}</div>
            <div style="background:#fafafa;border-radius:8px;padding:14px 16px;">
                {summary_html}
            </div>
        </div>
        """

    return f"""
    <html>
    <body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;max-width:640px;margin:0 auto;padding:36px 24px;background:#ffffff;color:#222;">
        <div style="margin-bottom:32px;padding-bottom:20px;border-bottom:2px solid #111;">
            <h1 style="font-size:24px;font-weight:700;margin:0 0 4px;">📊 Stock Intelligence Digest</h1>
            <p style="color:#888;font-size:14px;margin:0;">{date_str}</p>
        </div>
        {rows}
        <div style="margin-top:32px;padding-top:20px;border-top:1px solid #eee;">
            <p style="font-size:11px;color:#bbb;line-height:1.7;margin:0;">
                This digest is for informational and educational purposes only. It does not constitute
                financial, investment, or trading advice. Past performance is not indicative of future results.
                Always consult a qualified financial advisor before making investment decisions.
            </p>
        </div>
    </body>
    </html>
    """


def send_email(subject, html):
    if not RESEND_API_KEY:
        print("  No RESEND_API_KEY — skipping email")
        return False
    try:
        resend.api_key = RESEND_API_KEY
        for recipient in EMAIL_TO:
            resend.Emails.send({
                "from": EMAIL_FROM, "to": recipient,
                "subject": subject, "html": html,
            })
            print(f"  Email sent to {recipient}")
        return True
    except Exception as e:
        print(f"  Email failed: {e}")
        return False


def main():
    print("\n" + "="*55)
    print("  STOCK INTELLIGENCE AGENT")
    print(f"  {datetime.now().strftime('%A, %B %d, %Y  %H:%M')}")
    print("="*55)

    if not ANTHROPIC_API_KEY:
        print("ANTHROPIC_API_KEY missing from .env — stopping.")
        return

    results = []
    for ticker in STOCKS:
        print(f"\n[{ticker}]")
        price    = get_price(ticker)
        news     = get_news(ticker)
        earnings = get_earnings(ticker)
        time.sleep(0.8)
        summary  = summarize(ticker, price, news, earnings)
        results.append((ticker, price, earnings, summary))

    print("\n" + "="*55)
    print("  SENDING EMAIL")
    print("="*55)

    date_str = datetime.now().strftime("%A, %B %d, %Y")
    html     = build_email(results, date_str)
    send_email(f"📊 Stock Digest — {date_str}", html)
    print(f"\nDone! Check your inbox.\n")


if __name__ == "__main__":
    main()