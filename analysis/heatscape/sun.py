"""Sun position, written to match the SunCalc library the website uses (dist/vendor/suncalc.js).

SunCalc implements the low-precision formulas from https://aa.quae.nl/en/reken/zonpositie.html
(mean anomaly, equation of centre, ecliptic longitude, then right ascension, declination and
local hour angle). Notebook 01 checks it against NREL's Solar Position Algorithm (pvlib).

Conventions, as in SunCalc:
- altitude: radians above the horizon;
- azimuth: radians from SOUTH, positive toward WEST (so -pi/2 is east, +pi/2 is west).
A shadow therefore points along (+sin(azimuth), +cos(azimuth)) in an east/north frame.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import asin, atan2, cos, pi, radians, sin, tan

RAD = pi / 180
DAY_S = 86400.0
J1970, J2000 = 2440588, 2451545
OBLIQUITY = RAD * 23.4397


def _days_since_j2000(when: datetime) -> float:
    if when.tzinfo is None:
        raise ValueError("use a timezone-aware datetime")
    return when.timestamp() / DAY_S - 0.5 + J1970 - J2000


def sun_position(when: datetime, lat: float, lon: float) -> tuple[float, float]:
    """(azimuth, altitude) in radians, SunCalc conventions."""
    d = _days_since_j2000(when)
    m = RAD * (357.5291 + 0.98560028 * d)                                    # mean anomaly
    c = RAD * (1.9148 * sin(m) + 0.02 * sin(2 * m) + 0.0003 * sin(3 * m))    # equation of centre
    lam = m + c + RAD * 102.9372 + pi                                        # ecliptic longitude
    dec = asin(sin(OBLIQUITY) * sin(lam))                                    # declination (ecliptic latitude 0)
    ra = atan2(sin(lam) * cos(OBLIQUITY), cos(lam))                          # right ascension
    lw, phi = RAD * -lon, RAD * lat
    h = RAD * (280.16 + 360.9856235 * d) - lw - ra                           # local hour angle
    azimuth = atan2(sin(h), cos(h) * sin(phi) - tan(dec) * cos(phi))
    altitude = asin(sin(phi) * sin(dec) + cos(phi) * cos(dec) * cos(h))
    return azimuth, altitude


def local_time(date: str, hour: float, utc_offset: str) -> datetime:
    """A clock time in a city: local_time('2026-07-15', 15, '-04:00') is 3 PM EDT."""
    sign = -1 if utc_offset.startswith("-") else 1
    hh, mm = utc_offset.lstrip("+-").split(":")
    tz = timezone(sign * timedelta(hours=int(hh), minutes=int(mm)))
    base = datetime.fromisoformat(date).replace(tzinfo=tz)
    return base + timedelta(hours=hour)


def compass_bearing(azimuth: float) -> float:
    """SunCalc azimuth (from south, toward west) as a compass bearing in degrees (0 = north)."""
    return (azimuth / RAD + 180.0) % 360.0
