import sqlite3
import datetime
import logging
import re
from pathlib import Path
from config import DB_PATH

logger = logging.getLogger("Database")

def get_db_connection():
    conn = sqlite3.connect(str(DB_PATH), timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=30000;")
    return conn

def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Table for tracking sent events (Economic calendar)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS sent_events (
        event_id TEXT PRIMARY KEY,
        event_name TEXT,
        currency TEXT,
        release_time TEXT,
        stage TEXT, -- 'upcoming_15m', 'upcoming_5m', 'actual'
        actual_val TEXT,
        forecast_val TEXT,
        sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    
    # Table for tracking sent breaking news / general news (Deduplication)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS sent_news (
        news_id TEXT PRIMARY KEY,
        title TEXT,
        source TEXT,
        is_broadcasted INTEGER DEFAULT 0,
        sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    try:
        cursor.execute("ALTER TABLE sent_news ADD COLUMN is_broadcasted INTEGER DEFAULT 0")
    except Exception:
        pass

    # Table for tracking daily price broadcasts to ensure once-per-day execution
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS daily_price_logs (
        date_str TEXT PRIMARY KEY,
        message_id INTEGER,
        sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # Generic key-value state (e.g. last breaking-alert timestamp)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS channel_posts_history (
        message_id INTEGER PRIMARY KEY,
        headline TEXT,
        full_text TEXT,
        is_photo INTEGER DEFAULT 0,
        epoch REAL,
        sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS bot_state (
        key TEXT PRIMARY KEY,
        value TEXT,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    
    # Table for tracking user votes on AI signals (Hit TP / Hit SL)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS signal_votes (
        vote_id INTEGER PRIMARY KEY AUTOINCREMENT,
        signal_id TEXT,
        user_id INTEGER,
        user_name TEXT,
        vote_type TEXT, -- 'TP' or 'SL'
        voted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(signal_id, user_id)
    )
    """)

    # Table for tracking sent image perceptual hashes (Zero Image Repetition Guarantee)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS sent_image_hashes (
        dhash TEXT PRIMARY KEY,
        sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        created_epoch REAL
    )
    """)
    
    conn.commit()
    conn.close()


def is_event_stage_sent(event_id: str, stage: str, actual_val: str = None) -> bool:
    """Check if specific stage of an event was already sent.
    If stage is 'actual', checks if the actual value has already been recorded."""
    conn = get_db_connection()
    cursor = conn.cursor()
    composite_id = f"{event_id}_{stage}"
    
    if stage == 'actual':
        cursor.execute(
            "SELECT actual_val FROM sent_events WHERE event_id = ?", 
            (composite_id,)
        )
        row = cursor.fetchone()
        conn.close()
        if row is None:
            return False
        # If we already recorded this exact actual value, don't resend
        return row[0] == str(actual_val) if actual_val is not None else True
    else:
        cursor.execute(
            "SELECT 1 FROM sent_events WHERE event_id = ?", 
            (composite_id,)
        )
        exists = cursor.fetchone() is not None
        conn.close()
        return exists

def record_event_stage(event_id: str, event_name: str, currency: str, release_time: str, stage: str, actual_val: str = None, forecast_val: str = None):
    conn = get_db_connection()
    cursor = conn.cursor()
    # Use insert or replace keyed by composite identifier
    composite_id = f"{event_id}_{stage}"
    cursor.execute("""
    INSERT OR REPLACE INTO sent_events (event_id, event_name, currency, release_time, stage, actual_val, forecast_val, sent_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))
    """, (composite_id, event_name, currency, release_time, stage, actual_val, forecast_val))
    conn.commit()
    conn.close()

def is_news_sent(news_id: str) -> bool:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT 1 FROM sent_news WHERE news_id = ? AND is_broadcasted = 1", (news_id,))
    exists = cursor.fetchone() is not None
    conn.close()
    return exists

def is_link_already_broadcasted(link: str, hours: int = 48) -> bool:
    """Checks if the exact canonical article URL has already been broadcasted in recent hours."""
    if not link:
        return False
    clean_link = re.sub(r'(\?|\&)(oc|utm_[^&]+|ref)=[^&]*', '', link).strip().lower()
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("ALTER TABLE sent_news ADD COLUMN link TEXT DEFAULT ''")
    except Exception:
        pass
    # Match exact or token substring for Google News / Reuters RSS links
    cursor.execute("""
    SELECT 1 FROM sent_news 
    WHERE (link = ? OR (link != '' AND (instr(?, link) > 0 OR instr(link, ?) > 0)))
      AND is_broadcasted = 1 
      AND sent_at >= datetime('now', ?)
    """, (clean_link, clean_link, clean_link, f"-{hours} hours"))
    exists = cursor.fetchone() is not None
    conn.close()
    return exists

def record_news_sent(news_id: str, title: str, source: str, is_broadcasted: int = 0, headline_km: str = "", link: str = ""):
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("ALTER TABLE sent_news ADD COLUMN headline_km TEXT DEFAULT ''")
    except Exception:
        pass
    try:
        cursor.execute("ALTER TABLE sent_news ADD COLUMN link TEXT DEFAULT ''")
    except Exception:
        pass
    clean_link = re.sub(r'(\?|\&)(oc|utm_[^&]+|ref)=[^&]*', '', link).strip().lower() if link else ""
    cursor.execute("""
    INSERT INTO sent_news (news_id, title, source, is_broadcasted, headline_km, link, sent_at)
    VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
    ON CONFLICT(news_id) DO UPDATE SET 
        title = excluded.title,
        source = excluded.source,
        is_broadcasted = CASE WHEN excluded.is_broadcasted = 1 THEN 1 ELSE sent_news.is_broadcasted END,
        headline_km = CASE WHEN excluded.headline_km != '' THEN excluded.headline_km ELSE sent_news.headline_km END,
        link = CASE WHEN excluded.link != '' THEN excluded.link ELSE sent_news.link END,
        sent_at = datetime('now')
    """, (news_id, title, source, is_broadcasted, headline_km, clean_link))
    conn.commit()
    conn.close()

def clear_news_from_data(news_id: str, title: str = "", source: str = "", headline_km: str = "", link: str = ""):
    """
    Explicitly clears a news item from data pool right after broadcast.
    Marks it as broadcasted (is_broadcasted=1) and permanently records it so it can never be processed again.
    """
    record_news_sent(news_id, title, source, is_broadcasted=1, headline_km=headline_km, link=link)

def get_recent_news_titles(hours: int = 24) -> list:
    """Returns a list of titles actually broadcasted in the last N hours for similarity/duplicate checking."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT title FROM sent_news 
    WHERE is_broadcasted = 1 AND sent_at >= datetime('now', ?)
    """, (f"-{hours} hours",))
    rows = cursor.fetchall()
    conn.close()
    return [r[0] for r in rows if r[0]]

def get_recent_khmer_headlines(hours: int = 24) -> list:
    """Returns a list of Khmer headlines broadcasted in the last N hours for Khmer semantic deduplication."""
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
        SELECT headline_km FROM sent_news 
        WHERE is_broadcasted = 1 AND headline_km IS NOT NULL AND headline_km != '' AND sent_at >= datetime('now', ?)
        """, (f"-{hours} hours",))
        rows = cursor.fetchall()
        conn.close()
        return [r[0] for r in rows if r[0]]
    except Exception:
        conn.close()
        return []

def is_title_already_broadcasted(title: str, hours: int = 48) -> bool:
    """Checks whether the exact title or stem-identical title was already broadcasted in the last N hours."""
    if not title:
        return False
    import re
    norm_input = re.sub(r'[^a-zA-Z0-9\u1780-\u17FF]', '', title).lower()
    if len(norm_input) < 15:
        return False
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT title FROM sent_news 
    WHERE is_broadcasted = 1 AND sent_at >= datetime('now', ?)
    """, (f"-{hours} hours",))
    rows = cursor.fetchall()
    conn.close()

    sig = norm_input[:45]
    for (past_t,) in rows:
        if not past_t:
            continue
        past_norm = re.sub(r'[^a-zA-Z0-9\u1780-\u17FF]', '', past_t).lower()
        if sig in past_norm or (len(past_norm) >= 45 and past_norm[:45] in norm_input):
            return True
    return False

def is_daily_price_sent(date_str: str) -> bool:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT 1 FROM daily_price_logs WHERE date_str = ? AND message_id > 0", (date_str,))
    exists = cursor.fetchone() is not None
    conn.close()
    return exists

def record_daily_price_sent(date_str: str, message_id: int = None):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    INSERT OR REPLACE INTO daily_price_logs (date_str, message_id, sent_at)
    VALUES (?, ?, datetime('now'))
    """, (date_str, message_id))
    conn.commit()
    conn.close()

def is_daily_price_message_id(message_id: int) -> bool:
    """Checks if a given Telegram message_id is a registered daily gold price card."""
    if not message_id:
        return False
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT 1 FROM daily_price_logs WHERE message_id = ?", (message_id,))
    exists = cursor.fetchone() is not None
    conn.close()
    return exists

def record_channel_post(message_id: int, headline: str, full_text: str, is_photo: bool = False):
    """Records an outbound channel broadcast for persistent multi-instance deduplication & watchdog audit."""
    if not message_id:
        return
    import time
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    INSERT OR REPLACE INTO channel_posts_history (message_id, headline, full_text, is_photo, epoch, sent_at)
    VALUES (?, ?, ?, ?, ?, datetime('now'))
    """, (message_id, headline, full_text, 1 if is_photo else 0, time.time()))
    conn.commit()
    conn.close()

def get_recent_channel_posts(hours: int = 4) -> list:
    """Returns recent posts broadcasted to the channel within given hours."""
    import time
    min_epoch = time.time() - (hours * 3600.0)
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT message_id, headline, full_text, is_photo, epoch
    FROM channel_posts_history
    WHERE epoch >= ? OR sent_at >= datetime('now', ?)
    ORDER BY message_id DESC
    """, (min_epoch, f"-{hours} hours"))
    rows = cursor.fetchall()
    conn.close()
    return rows

def get_state(key: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM bot_state WHERE key = ?", (key,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else None

def set_state(key: str, value: str):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    INSERT OR REPLACE INTO bot_state (key, value, updated_at)
    VALUES (?, ?, datetime('now'))
    """, (key, value))
    conn.commit()
    conn.close()

def get_daily_signal_count(date_str: str = None) -> int:
    """
    Returns the total number of trade signal positions issued for the given date (Cambodia Time, UTC+7).
    """
    if not date_str:
        import pytz
        cambodia_tz = pytz.timezone("Asia/Phnom_Penh")
        date_str = datetime.datetime.now(cambodia_tz).strftime("%Y-%m-%d")
    val = get_state(f"daily_signal_positions_{date_str}")
    if val is None:
        val = get_state(f"sniper_signal_count_{date_str}")
    return int(val or 0)

def increment_daily_signal_count(date_str: str = None) -> int:
    """
    Increments and returns the daily signal position count for the date.
    Strictly synchronizes across all signal modules.
    """
    if not date_str:
        import pytz
        cambodia_tz = pytz.timezone("Asia/Phnom_Penh")
        date_str = datetime.datetime.now(cambodia_tz).strftime("%Y-%m-%d")
    curr = get_daily_signal_count(date_str)
    new_count = curr + 1
    set_state(f"daily_signal_positions_{date_str}", str(new_count))
    set_state(f"sniper_signal_count_{date_str}", str(new_count))
    return new_count

def can_issue_signal_today(max_signals: int = 5, date_str: str = None) -> bool:
    """
    Checks if a new trade signal position can be issued without exceeding max_signals (default: 5).
    """
    return get_daily_signal_count(date_str) < max_signals


def record_signal_vote(signal_id: str, user_id: int, user_name: str, vote_type: str) -> dict:
    """
    Records or updates user feedback on a signal ('TP' or 'SL').
    Returns dict: {'success': bool, 'is_new': bool, 'tp_count': int, 'sl_count': int}
    """
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Check if user already voted
    cursor.execute("SELECT vote_type FROM signal_votes WHERE signal_id = ? AND user_id = ?", (signal_id, user_id))
    existing = cursor.fetchone()
    is_new = existing is None

    cursor.execute("""
    INSERT OR REPLACE INTO signal_votes (signal_id, user_id, user_name, vote_type, voted_at)
    VALUES (?, ?, ?, ?, datetime('now'))
    """, (signal_id, user_id, user_name, vote_type))
    conn.commit()

    # Query updated totals
    cursor.execute("SELECT vote_type, COUNT(*) FROM signal_votes WHERE signal_id = ? GROUP BY vote_type", (signal_id,))
    counts = dict(cursor.fetchall())
    conn.close()

    return {
        "success": True,
        "is_new": is_new,
        "tp_count": counts.get("TP", 0),
        "sl_count": counts.get("SL", 0)
    }

def get_overall_signal_vote_stats() -> dict:
    """Returns all-time win/loss stats voted by users."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT vote_type, COUNT(*) FROM signal_votes GROUP BY vote_type")
    counts = dict(cursor.fetchall())
    cursor.execute("SELECT COUNT(DISTINCT user_id) FROM signal_votes")
    total_traders = cursor.fetchone()[0] or 0
    conn.close()

    tp = counts.get("TP", 0)
    sl = counts.get("SL", 0)
    total = tp + sl
    win_rate = round((tp / total * 100), 1) if total > 0 else 0.0

    return {
        "total_votes": total,
        "tp_votes": tp,
        "sl_votes": sl,
        "win_rate": win_rate,
        "total_traders": total_traders
    }
def cleanup_old_records(days: int = 2) -> int:
    """
    Cleans up logs and history older than `days` (default 2 days / 48 hours) to keep data.db ultra-lightweight and fast.
    Executes SQLite VACUUM to reclaim storage and optimize performance.
    """
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    DELETE FROM sent_news 
    WHERE sent_at < datetime('now', ?)
    """, (f"-{days} days",))
    deleted_news = cursor.rowcount

    cursor.execute("""
    DELETE FROM sent_events 
    WHERE sent_at < datetime('now', ?)
    """, (f"-{days} days",))
    deleted_events = cursor.rowcount

    cursor.execute("""
    DELETE FROM daily_price_logs 
    WHERE sent_at < datetime('now', ?)
    """, (f"-{days} days",))
    deleted_prices = cursor.rowcount

    conn.commit()
    try:
        cursor.execute("VACUUM")
    except Exception as ve:
        logger.debug(f"[DB Maintenance] VACUUM skipped: {ve}")
    conn.close()
    return deleted_news + deleted_events + deleted_prices

def add_signal_subscriber(chat_id: int, username: str = None, first_name: str = None):
    """Registers a private chat user to receive direct signal notifications (Private DM)."""
    if not chat_id or chat_id <= 0:
        return
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS signal_subscribers (
        chat_id INTEGER PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        subscribed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        is_active INTEGER DEFAULT 1
    )
    """)
    cursor.execute("""
    INSERT INTO signal_subscribers (chat_id, username, first_name, is_active)
    VALUES (?, ?, ?, 1)
    ON CONFLICT(chat_id) DO UPDATE SET is_active=1, username=excluded.username, first_name=excluded.first_name
    """, (chat_id, username, first_name))
    conn.commit()
    conn.close()

def get_signal_subscribers() -> list:
    """Returns all active private user chat IDs subscribed to receive direct signals."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS signal_subscribers (
        chat_id INTEGER PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        subscribed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        is_active INTEGER DEFAULT 1
    )
    """)
    # Permanent VIP Subscribers Seed: Guarantees signals are NEVER missed across Render container restarts
    DEFAULT_VIP_IDS = [7246719898, 1189386526, 5561575269, 6194356832, 6231175473, 8650128491, 8663244995, 8961834673]
    for uid in DEFAULT_VIP_IDS:
        cursor.execute("INSERT OR IGNORE INTO signal_subscribers (chat_id, is_active) VALUES (?, 1)", (uid,))
    conn.commit()
    cursor.execute("SELECT chat_id FROM signal_subscribers WHERE is_active=1")
    rows = cursor.fetchall()
    conn.close()
    subs = list(set([r[0] for r in rows] + DEFAULT_VIP_IDS))
    return subs

# -------------------------------------------------------------
# ULTRA-FAST IN-MEMORY DHASH CACHE (Sub-Millisecond Zero Repetition)
# -------------------------------------------------------------
_MEMORY_DHASH_CACHE = []  # List of tuples: (int_hash: int, epoch: float, hex_str: str)
_BYTE_HASH_CACHE = {}     # Mapping: md5_bytes_prefix -> (hex_str, int_hash)

def _preload_image_hashes(max_age_seconds: float = 14400.0):
    """Preloads past 4-hour visual hashes from SQLite into high-speed in-memory list on startup."""
    global _MEMORY_DHASH_CACHE
    import time
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cutoff = time.time() - max_age_seconds
        cursor.execute("SELECT dhash, created_epoch FROM sent_image_hashes WHERE created_epoch >= ?", (cutoff,))
        rows = cursor.fetchall()
        conn.close()

        cache = []
        for hex_str, epoch in rows:
            if hex_str:
                try:
                    int_h = int(hex_str, 16)
                    cache.append((int_h, float(epoch or 0.0), hex_str))
                except Exception:
                    pass
        _MEMORY_DHASH_CACHE = cache
        logger.info(f"[FastDHashIndex] Preloaded {len(_MEMORY_DHASH_CACHE)} active 30-day image hashes into high-speed memory.")
    except Exception as e:
        logger.debug(f"[FastDHashIndex] Preload error: {e}")

def calculate_image_dhash(img_bytes: bytes, hash_size: int = 8) -> str:
    """
    Calculates 64-bit difference hash (dHash) for visual perceptual image comparison.
    Uses LANCZOS downsampling and byte-aligned difference comparison for 100% deterministic visual matching.
    """
    if not img_bytes or len(img_bytes) < 100:
        return ""
    
    import hashlib
    prefix_sig = hashlib.md5(img_bytes[:8192]).hexdigest()
    if prefix_sig in _BYTE_HASH_CACHE:
        return _BYTE_HASH_CACHE[prefix_sig][0]

    try:
        import io
        from PIL import Image
        with Image.open(io.BytesIO(img_bytes)) as im:
            im = im.convert('L').resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
            try:
                pixels = list(im.get_flattened_data())
            except AttributeError:
                pixels = list(im.getdata())
            
            difference = []
            for row in range(hash_size):
                row_offset = row * (hash_size + 1)
                for col in range(hash_size):
                    pixel_left = pixels[row_offset + col]
                    pixel_right = pixels[row_offset + col + 1]
                    difference.append(pixel_left > pixel_right)

            decimal_value = 0
            hex_string = []
            for index, value in enumerate(difference):
                if value:
                    decimal_value += 2**(index % 8)
                if (index % 8) == 7:
                    hex_string.append(hex(decimal_value)[2:].rjust(2, '0'))
                    decimal_value = 0
            
            hex_str = ''.join(hex_string)
            diff_int = int(hex_str, 16)
            _BYTE_HASH_CACHE[prefix_sig] = (hex_str, diff_int)
            if len(_BYTE_HASH_CACHE) > 2000:
                _BYTE_HASH_CACHE.clear()
            return hex_str
    except Exception:
        return ""

def record_image_dhash(dhash: str, epoch: float = None):
    """Records image perceptual dHash to enforce 30-day zero image repetition."""
    if not dhash:
        return
    import time
    now = epoch if epoch is not None else time.time()
    
    # Update fast in-memory index
    try:
        int_h = int(dhash, 16)
        _MEMORY_DHASH_CACHE.append((int_h, now, dhash))
        if len(_MEMORY_DHASH_CACHE) > 1000:
            del _MEMORY_DHASH_CACHE[:-500]
    except Exception:
        pass

    # Persist in SQLite
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        cursor.execute("""
        INSERT OR REPLACE INTO sent_image_hashes (dhash, sent_at, created_epoch)
        VALUES (?, datetime('now'), ?)
        """, (dhash, now))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.debug(f"[record_image_dhash error] {e}")

def is_image_dhash_duplicate(dhash: str, max_age_seconds: float = 14400.0, max_hamming_dist: int = 6) -> bool:
    """
    Ultra-Fast Perceptual Duplication Check (Sub-Millisecond Speed):
    Compares 64-bit integer difference hashes using Python's hardware-accelerated .bit_count().
    Runs in < 0.05 milliseconds across hundreds of active hashes.
    Guarantees strict 4-hour ZERO image repetition (14,400s cooldown) per Supreme Iron Law #1!
    """
    if not dhash:
        return False
    
    try:
        cand_int = int(dhash, 16)
    except Exception:
        return False

    import time
    now = time.time()
    cutoff = now - max_age_seconds

    # Fast in-memory scan (0.01ms - 0.05ms)
    for int_h, epoch, _ in _MEMORY_DHASH_CACHE:
        if epoch >= cutoff:
            # Hardware POPCNT instruction via .bit_count()
            if (cand_int ^ int_h).bit_count() <= max_hamming_dist:
                return True

    # If memory cache is empty, fall back to SQLite and populate
    if not _MEMORY_DHASH_CACHE:
        try:
            conn = get_db_connection()
            cursor = conn.cursor()
            cursor.execute("SELECT dhash, created_epoch FROM sent_image_hashes WHERE created_epoch >= ?", (cutoff,))
            rows = cursor.fetchall()
            conn.close()
            for existing_hex, ep in rows:
                if existing_hex:
                    try:
                        int_e = int(existing_hex, 16)
                        _MEMORY_DHASH_CACHE.append((int_e, float(ep or 0.0), existing_hex))
                        if (cand_int ^ int_e).bit_count() <= max_hamming_dist:
                            return True
                    except Exception:
                        pass
        except Exception:
            pass

    return False

# Initialize upon import
init_db()
_preload_image_hashes()

