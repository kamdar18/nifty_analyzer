"""
Index config: NIFTY, BANKNIFTY, SENSEX - Dhan id, lot, strike step, expiry niyam.
(2026 mujab: NIFTY weekly Tuesday, SENSEX weekly Thursday, BANKNIFTY fakt monthly - chhello Tuesday)
"""
import calendar
import datetime as dt

INDEX = {
    "NIFTY":     dict(sid=13, seg="NSE_FNO", flag="WEEK",  step=50,  lot=65, slip=0.5, dir="opt_hist"),
    "BANKNIFTY": dict(sid=25, seg="NSE_FNO", flag="MONTH", step=100, lot=30, slip=1.5, dir="opt_hist_BANKNIFTY"),
    "SENSEX":    dict(sid=51, seg="BSE_FNO", flag="WEEK",  step=100, lot=20, slip=1.5, dir="opt_hist_SENSEX"),
}
VIX_ID = 21
SEP25 = dt.date(2025, 9, 1)
JAN25 = dt.date(2025, 1, 1)


def expiry_weekday(name, d):
    """Mon=0 ... Fri=4"""
    if name == "NIFTY":
        return 1 if d >= SEP25 else 3
    if name == "BANKNIFTY":
        return 1 if d >= SEP25 else (3 if d >= JAN25 else 2)
    if name == "SENSEX":
        return 3 if d >= SEP25 else (1 if d >= JAN25 else 4)
    raise ValueError(name)


def _last_wd(y, m, name):
    last = dt.date(y, m, calendar.monthrange(y, m)[1])
    for k in range(7):
        c = last - dt.timedelta(days=k)
        if c.weekday() == expiry_weekday(name, c):
            return c


def make_finder(name, trading_days):
    """find(d, min_dte) -> e expiry jeni (expiry - d).days >= min_dte. Raja hoy to aagla trading day pachhal."""
    tdays = set(trading_days)
    last = max(trading_days)
    monthly = INDEX[name]["flag"] == "MONTH"

    def shift(e, d):
        while e <= last and e not in tdays and e > d:
            e -= dt.timedelta(days=1)
        return e

    def find(d, min_dte):
        if monthly:
            y, m = d.year, d.month
            for _ in range(3):
                e = shift(_last_wd(y, m, name), d)
                if e >= d and (e - d).days >= min_dte:
                    return e
                y, m = (y + 1, 1) if m == 12 else (y, m + 1)
            return None
        for k in range(0, 40):
            c = d + dt.timedelta(days=k)
            if c.weekday() != expiry_weekday(name, c):
                continue
            e = shift(c, d)
            if (e - d).days >= min_dte:
                return e
        return None
    return find
