# investBot-Py
An algorithmic paper trading bot built with Python, running on a headless Ubuntu server.

## Overview
Uses EMA5/EMA10 crossover signals on 1-minute bars to generate buy and sell signals
across the top 100 most active US equities each day. Trades are executed via the Alpaca 
paper trading API and logged to a local SQLite database.

## Trading Universe
Dynamically built each morning at market open via Yahoo Finance's most-active screener.
- Top 100 stocks by volume, refreshed daily
- Penny stocks (under $5) excluded
- Falls back to a hardcoded watchlist if the screener is unavailable

## Strategy
- **Entry:** EMA5 crosses above EMA10 with volume > 100,000
- **Exit:** Take profit at +1.5%, stop loss at -1%, or momentum reversal (EMA5 < EMA10)
- **EOD:** All positions flattened at 15:55 ET
- **Position sizing:** 2% of available cash per trade

## Tech Stack
- Python
- Alpaca Trade API (paper mode, IEX data feed)
- SQLite
- pandas, yfinance
- pytz, psutil, python-dotenv

## Setup
1. Clone the repo
2. Create a `.env` file with your Alpaca credentials:
```
ALPACA_KEY=your_key_here
ALPACA_SECRET=your_secret_here
```
3. Install dependencies: `pip install -r requirements.txt`
4. Run on a headless server: `nohup python3 bot.py > bot.log 2>&1 &`

## Notes
This is a paper trading bot. No real money is involved.
