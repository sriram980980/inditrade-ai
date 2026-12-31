"""IST (Asia/Kolkata) market session clock and phase classifier."""

from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from inditrade.models import MarketPhase

IST = ZoneInfo("Asia/Kolkata")

# Configurable baseline NSE weekday holiday list (update yearly via config/SOP)
DEFAULT_NSE_HOLIDAYS_2026_2027 = {
    "2026-01-26",  # Republic Day
    "2026-03-03",  # Holi
    "2026-03-26",  # Ram Navami
    "2026-03-31",  # Mahavir Jayanti
    "2026-04-03",  # Good Friday
    "2026-04-14",  # Ambedkar Jayanti
    "2026-05-01",  # Maharashtra Day
    "2026-08-15",  # Independence Day
    "2026-10-02",  # Gandhi Jayanti
    "2026-11-08",  # Diwali Laxmi Pujan (check Muhurat)
    "2026-12-25",  # Christmas
    "2027-01-26",  # Republic Day
}


def now_ist() -> datetime:
    return datetime.now(IST)


def _parse_hhmm(hhmm: str) -> time:
    h, m = hhmm.split(":")
    return time(int(h), int(m))


class MarketClock:
    def __init__(self, schedule: dict[str, str] | None = None, holidays: set[str] | None = None):
        s = schedule or {}
        self.pre_market_scan = _parse_hhmm(s.get("pre_market_scan", "08:55"))
        self.market_open = _parse_hhmm(s.get("market_open", "09:15"))
        self.opening_range_end = _parse_hhmm(s.get("opening_range_end", "09:30"))
        self.entry_start = _parse_hhmm(s.get("entry_start", "09:30"))
        self.no_new_entries_after = _parse_hhmm(s.get("no_new_entries_after", "14:45"))
        self.force_square_off = _parse_hhmm(s.get("force_square_off", "15:15"))
        self.market_close = _parse_hhmm(s.get("market_close", "15:30"))
        self.eod_review = _parse_hhmm(s.get("eod_review", "15:40"))
        self.holidays = holidays if holidays is not None else DEFAULT_NSE_HOLIDAYS_2026_2027

    def is_trading_day(self, d: date) -> bool:
        if d.weekday() >= 5:
            return False
        return d.isoformat() not in self.holidays

    def phase(self, dt: datetime | None = None) -> MarketPhase:
        cur = dt.astimezone(IST) if dt else now_ist()
        if not self.is_trading_day(cur.date()):
            return MarketPhase.CLOSED
        t = cur.time()
        if t < self.pre_market_scan:
            return MarketPhase.CLOSED
        if t < self.market_open:
            return MarketPhase.PRE_MARKET
        if t < self.opening_range_end:
            return MarketPhase.OPENING_RANGE
        if t < self.no_new_entries_after:
            return MarketPhase.ACTIVE_TRADING
        if t < self.force_square_off:
            return MarketPhase.NO_NEW_ENTRIES
        if t < self.market_close:
            return MarketPhase.SQUARE_OFF
        if t < time(23, 59):
            return MarketPhase.POST_MARKET
        return MarketPhase.CLOSED

    def minutes_to_square_off(self, dt: datetime | None = None) -> int:
        cur = dt.astimezone(IST) if dt else now_ist()
        sq = datetime.combine(cur.date(), self.force_square_off, tzinfo=IST)
        diff = int((sq - cur).total_seconds() // 60)
        return max(0, diff)
