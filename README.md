# investBot-Py

An algorithmic paper trading bot built with Python, running on a headless Ubuntu server.

## Overview

Uses EMA5/EMA10 crossover signals on 1-minute bars to generate buy and sell signals
for a basket of high-volume equities. Trades are executed via the Alpaca paper trading 
API and logged to a local SQLite database.

## Trading Universe

TSLA, NVDA, AMD, AAPL, GOOGL, AMZN, META

## Strategy

- **Entry:** EMA5 crosses above EMA10 with volume > 100,000
- **Exit:** Take profit at +1.5%, stop loss at -1%, or momentum reversal
- **EOD:** All positions flattened at 15:55 ET

## Tech Stack

- Python
- Alpaca Trade API
- SQLite
- pandas
- pytz, psutil, python-dotenv

## Setup

1. Clone the repo
2. Create a `.env` file with your Alpaca credentials:
ALPACA_KEY=your_key_here
ALPACA_SECRET=your_secret_here
3. Install dependencies: `pip install -r requirements.txt`
4. Run: `python bot.py`

## Notes

This is a paper trading bot. No real money is involved.
