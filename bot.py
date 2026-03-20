import os
import time
import logging
import sqlite3
import psutil
from datetime import datetime, timedelta
import pytz
import pandas as pd
import yfinance as yf
from dotenv import load_dotenv
from alpaca.trading.client import TradingClient
from alpaca.trading.requests import MarketOrderRequest
from alpaca.trading.enums import OrderSide, TimeInForce
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from alpaca.data.enums import DataFeed

# -------------------------------
# Load environment variables
# -------------------------------
load_dotenv()
API_KEY    = os.getenv("ALPACA_KEY")
API_SECRET = os.getenv("ALPACA_SECRET")

# -------------------------------
# Logging
# -------------------------------
for handler in logging.root.handlers[:]:
    logging.root.removeHandler(handler)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler("bot.log"),
        logging.StreamHandler()
    ],
    force=True
)
logging.info("Day-trading bot started")

# -------------------------------
# Alpaca Clients
# -------------------------------
trading_client = TradingClient(API_KEY, API_SECRET, paper=True)
data_client    = StockHistoricalDataClient(API_KEY, API_SECRET)

# -------------------------------
# SQLite database
# -------------------------------
conn   = sqlite3.connect("trades.db")
cursor = conn.cursor()
cursor.execute("""
CREATE TABLE IF NOT EXISTS trades
(timestamp TEXT, ticker TEXT, action TEXT, price REAL, qty REAL, pnl REAL)
""")
conn.commit()

# -------------------------------
# State
# -------------------------------
last_bar_time  = {}   # dedup processed bars per ticker
tickers        = []   # populated fresh each trading day
watchlist_date = None # tracks which date the watchlist was built for

# -------------------------------
# Market hours helpers
# -------------------------------
def get_ny_time():
    return datetime.now(pytz.timezone("America/New_York"))

def is_market_open():
    ny = get_ny_time()
    open_time  = ny.replace(hour=9,  minute=30, second=0, microsecond=0)
    close_time = ny.replace(hour=16, minute=0,  second=0, microsecond=0)
    return ny.weekday() < 5 and open_time <= ny <= close_time

def is_near_close():
    """True when within 5 minutes of market close."""
    ny    = get_ny_time()
    eod   = ny.replace(hour=15, minute=55, second=0, microsecond=0)
    close = ny.replace(hour=16, minute=0,  second=0, microsecond=0)
    return ny.weekday() < 5 and eod <= ny <= close

# -------------------------------
# Dynamic watchlist builder
# -------------------------------
def build_watchlist():
    """
    Pull the top 100 most active US stocks from Yahoo Finance.
    Exclude anything priced under $5 (penny stocks).
    Returns a list of ticker strings.
    """
    logging.info("Building watchlist from Yahoo Finance most active...")
    try:
        url    = "https://finance.yahoo.com/most-active/?count=100&offset=0"
        tables = pd.read_html(url)
        df     = tables[0]

        symbol_col = [c for c in df.columns if "symbol" in c.lower() or "ticker" in c.lower()]
        price_col  = [c for c in df.columns if "price" in c.lower()]

        if not symbol_col or not price_col:
            logging.error(f"Unexpected Yahoo Finance columns: {df.columns.tolist()}")
            return []

        df = df[[symbol_col[0], price_col[0]]].copy()
        df.columns = ["symbol", "price"]

        df["price"] = pd.to_numeric(
            df["price"].astype(str).str.replace(",", "").str.replace("$", ""),
            errors="coerce"
        )

        df = df.dropna(subset=["symbol", "price"])
        df = df[df["price"] >= 5.0]
        df = df[df["symbol"].str.match(r"^[A-Z]{1,5}$")]

        watchlist = df["symbol"].tolist()[:100]
        logging.info(f"Watchlist built: {len(watchlist)} tickers")
        logging.info(f"Sample: {watchlist[:10]}")
        return watchlist

    except Exception as e:
        logging.error(f"Watchlist build failed: {e}")
        fallback = ["TSLA", "NVDA", "AMD", "AAPL", "GOOGL", "AMZN", "META", "MSFT"]
        logging.warning(f"Using fallback watchlist: {fallback}")
        return fallback

# -------------------------------
# Market data retrieval
# -------------------------------
def get_intraday_data(ticker):
    try:
        end   = get_ny_time()
        start = end - timedelta(minutes=30)
        request = StockBarsRequest(
            symbol_or_symbols=ticker,
            timeframe=TimeFrame.Minute,
            start=start,
            end=end,
            feed=DataFeed.IEX
        )
        bars = data_client.get_stock_bars(request).df
        if bars.empty:
            logging.warning(f"{ticker} | No bar data returned")
            return None, None, None, None, None

        df = bars[bars["symbol"] == ticker].tail(15).copy()
        if len(df) < 6:
            logging.warning(f"{ticker} | Not enough bars ({len(df)})")
            return None, None, None, None, None

        latest_time = df.index[-1]
        price  = float(df["close"].iloc[-1])
        ema_5  = float(df["close"].ewm(span=5,  adjust=False).mean().iloc[-1])
        ema_10 = float(df["close"].ewm(span=10, adjust=False).mean().iloc[-1])
        volume = int(df["volume"].iloc[-1])

        logging.info(
            f"{ticker} | price={price:.2f} | EMA5={ema_5:.2f} | "
            f"EMA10={ema_10:.2f} | vol={volume:,}"
        )
        return price, ema_5, ema_10, volume, latest_time

    except Exception as e:
        logging.error(f"Data error {ticker}: {e}")
        return None, None, None, None, None

# -------------------------------
# End-of-day flatten
# -------------------------------
def flatten_all_positions():
    """Close every open position before market close."""
    try:
        positions = trading_client.get_all_positions()
        if not positions:
            logging.info("EOD flatten: no open positions")
            return
        for pos in positions:
            ticker  = pos.symbol
            pos_qty = float(pos.qty)
            price   = float(pos.current_price)
            avg     = float(pos.avg_entry_price)
            pnl_pct = (price - avg) / avg

            order = MarketOrderRequest(
                symbol=ticker,
                qty=pos_qty,
                side=OrderSide.SELL,
                time_in_force=TimeInForce.DAY
            )
            trading_client.submit_order(order)
            logging.info(
                f"EOD SELL {pos_qty} {ticker} @ {price:.2f} | "
                f"PnL={pnl_pct*100:.2f}%"
            )
            cursor.execute(
                "INSERT INTO trades VALUES (datetime('now'),?,?,?,?,?)",
                (ticker, "eod_sell", price, pos_qty, pnl_pct)
            )
        conn.commit()
    except Exception as e:
        logging.error(f"EOD flatten error: {e}")

# -------------------------------
# Trading logic (per ticker)
# -------------------------------
def trading_logic(ticker):
    price, ema_5, ema_10, volume, bar_time = get_intraday_data(ticker)
    if price is None:
        return

    if last_bar_time.get(ticker) == bar_time:
        return
    last_bar_time[ticker] = bar_time

    try:
        account      = trading_client.get_account()
        cash         = float(account.cash)
        positions    = trading_client.get_all_positions()
        pos_qty      = next((float(p.qty) for p in positions if p.symbol == ticker), 0)
        has_position = pos_qty > 0

        ema_crossover = ema_5 > ema_10
        buy_signal    = ema_crossover and (volume > 100_000)

        logging.info(
            f"{ticker} | buy_signal={buy_signal} "
            f"(ema_cross={ema_crossover}, vol_ok={volume > 100_000}) | "
            f"holding={has_position}"
        )

        # -----------------
        # BUY
        # -----------------
        if buy_signal and not has_position:
            risk_per_trade = cash * 0.02
            qty = int(risk_per_trade / price)
            if qty <= 0:
                logging.warning(f"{ticker} | Qty=0, skipping buy (cash={cash:.2f})")
                return

            order = MarketOrderRequest(
                symbol=ticker,
                qty=qty,
                side=OrderSide.BUY,
                time_in_force=TimeInForce.DAY
            )
            trading_client.submit_order(order)
            logging.info(f"BUY {qty} {ticker} @ {price:.2f}")
            cursor.execute(
                "INSERT INTO trades VALUES (datetime('now'),?,?,?,?,?)",
                (ticker, "buy", price, qty, 0)
            )
            conn.commit()

        # -----------------
        # SELL / EXIT
        # -----------------
        if has_position:
            avg_entry = float(
                next(p.avg_entry_price for p in positions if p.symbol == ticker)
            )
            pnl_pct = (price - avg_entry) / avg_entry

            take_profit   = pnl_pct >  0.015
            stop_loss     = pnl_pct < -0.010
            momentum_exit = ema_5 < ema_10

            if take_profit or stop_loss or momentum_exit:
                reason = (
                    "take_profit"   if take_profit   else
                    "stop_loss"     if stop_loss     else
                    "momentum_exit"
                )
                order = MarketOrderRequest(
                    symbol=ticker,
                    qty=pos_qty,
                    side=OrderSide.SELL,
                    time_in_force=TimeInForce.DAY
                )
                trading_client.submit_order(order)
                logging.info(
                    f"SELL {ticker} @ {price:.2f} | "
                    f"PnL={pnl_pct*100:.2f}% | reason={reason}"
                )
                cursor.execute(
                    "INSERT INTO trades VALUES (datetime('now'),?,?,?,?,?)",
                    (ticker, "sell", price, pos_qty, pnl_pct)
                )
                conn.commit()

    except Exception as e:
        logging.error(f"Trading error {ticker}: {e}")

# -------------------------------
# Main loop
# -------------------------------
if __name__ == "__main__":
    logging.info("Trading loop active")
    eod_done = False

    while True:
        try:
            ny    = get_ny_time()
            today = ny.date()

            # Reset EOD flag at the start of each new day
            if eod_done and ny.hour < 9:
                eod_done = False

            # Build/refresh watchlist once per trading day at market open
            if is_market_open() and watchlist_date != today:
                tickers        = build_watchlist()
                watchlist_date = today
                last_bar_time.clear()

            if is_near_close() and not eod_done:
                logging.info("Approaching market close — flattening all positions")
                flatten_all_positions()
                eod_done = True

            elif is_market_open() and not eod_done:
                if not tickers:
                    logging.warning("Watchlist empty — skipping cycle")
                else:
                    for ticker in tickers:
                        trading_logic(ticker)
            else:
                logging.info("Market closed — sleeping")

            if psutil.virtual_memory().percent > 85:
                logging.warning("High RAM usage, pausing 5 min")
                time.sleep(300)
                continue

        except Exception as e:
            logging.critical(f"Loop error: {e}")
            time.sleep(60)

        time.sleep(60)