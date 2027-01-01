# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sunrise and sunset computation using the NOAA/Wikipedia solar equation.

Accuracy is ±2 minutes for latitudes between 20° N and 60° N, which is
sufficient for computing a paragliding flight window (±30 min margins dwarf
the error).  No external dependencies are required.

Reference: Sunrise equation — https://en.wikipedia.org/wiki/Sunrise_equation
(based on Jean Meeus, *Astronomical Algorithms*, 2nd ed.)
"""

from __future__ import annotations

import datetime
import math

__all__ = ["solar_window", "sunrise_sunset"]

# J2000.0 epoch: 2000-01-01 12:00 UTC
_J2000_DATE = datetime.date(2000, 1, 1)

# Solar elevation at sunrise/sunset: −0.8333° accounts for atmospheric
# refraction (≈0.5667°) plus the solar disc semi-diameter (≈0.2666°).
_SUNRISE_ELEVATION_DEG = -0.8333

# Obliquity of the ecliptic (approximate constant, degrees).
_EPSILON_DEG = 23.4397


def _days_since_j2000(date: datetime.date) -> int:
    """Return the integer number of days from J2000.0 (2000-01-01) to *date*."""
    return (date - _J2000_DATE).days


def _solar_transit_jd(n: int, lon_deg: float) -> tuple[float, float, float]:
    """Compute the Julian Day of solar transit and intermediate orbital elements.

    Returns (j_transit_jd, m_deg, lam_deg) where:
    - j_transit_jd  Julian Day of solar noon
    - m_deg         mean anomaly (degrees)
    - lam_deg       ecliptic longitude (degrees)
    """
    # Approximate solar noon (fractional days from J2000.0 noon)
    j_star = n - lon_deg / 360.0

    # Mean anomaly
    m_deg = (357.5291 + 0.98560028 * j_star) % 360.0
    m_rad = math.radians(m_deg)

    # Equation of centre
    c = 1.9148 * math.sin(m_rad) + 0.0200 * math.sin(2.0 * m_rad) + 0.0003 * math.sin(3.0 * m_rad)

    # Ecliptic longitude
    lam_deg = (m_deg + c + 180.0 + 102.9372) % 360.0
    lam_rad = math.radians(lam_deg)

    # Solar transit (Julian Day)
    j_transit = 2451545.0 + j_star + 0.0053 * math.sin(m_rad) - 0.0069 * math.sin(2.0 * lam_rad)
    return j_transit, m_deg, lam_deg


def _declination(lam_deg: float) -> float:
    """Return solar declination (degrees) from ecliptic longitude."""
    lam_rad = math.radians(lam_deg)
    epsilon_rad = math.radians(_EPSILON_DEG)
    return math.degrees(math.asin(math.sin(lam_rad) * math.sin(epsilon_rad)))


def _hour_angle(lat_deg: float, dec_deg: float) -> float | None:
    """Return the sunrise/sunset hour angle (degrees), or None for polar phenomena."""
    lat_rad = math.radians(lat_deg)
    dec_rad = math.radians(dec_deg)
    elev_rad = math.radians(_SUNRISE_ELEVATION_DEG)
    cos_w = (math.sin(elev_rad) - math.sin(lat_rad) * math.sin(dec_rad)) / (
        math.cos(lat_rad) * math.cos(dec_rad)
    )
    if cos_w < -1.0:
        return None  # midnight sun
    if cos_w > 1.0:
        return None  # polar night
    return math.degrees(math.acos(cos_w))


def _jd_to_utc_time(jd: float, date: datetime.date) -> datetime.time:
    """Convert a Julian Day number to a UTC wall-clock time on *date*.

    The result is clamped to 00:00–23:59 and rounded to the nearest minute.
    """
    # JD of midnight UTC on *date* = J2000 noon + days_since_j2000 - 0.5
    n = _days_since_j2000(date)
    jd_midnight = 2451545.0 + n - 0.5
    frac_day = jd - jd_midnight  # fraction of day elapsed since midnight UTC
    total_minutes = round(frac_day * 1440.0)
    total_minutes = max(0, min(1439, total_minutes))
    return datetime.time(total_minutes // 60, total_minutes % 60)


def sunrise_sunset(
    date: datetime.date, lat_deg: float, lon_deg: float
) -> tuple[datetime.time, datetime.time]:
    """Return (sunrise_utc, sunset_utc) for *date* at the given WGS-84 coordinates.

    Both times are rounded to the nearest minute.  Raises ``ValueError`` if the
    sun does not rise or set on that day at that latitude (polar phenomena).
    """
    n = _days_since_j2000(date)
    j_transit, _m_deg, lam_deg = _solar_transit_jd(n, lon_deg)
    dec_deg = _declination(lam_deg)

    w0 = _hour_angle(lat_deg, dec_deg)
    if w0 is None:
        raise ValueError(
            f"Sun does not rise or set on {date} at lat={lat_deg:.3f} (polar phenomenon)"
        )

    w0_days = w0 / 360.0
    j_rise = j_transit - w0_days
    j_set = j_transit + w0_days

    return _jd_to_utc_time(j_rise, date), _jd_to_utc_time(j_set, date)


def solar_window(
    date: datetime.date,
    lat_deg: float,
    lon_deg: float,
    margin_before_sunrise_min: int = 30,
    margin_after_sunset_min: int = 30,
) -> tuple[int, int]:
    """Return (start_hour, end_hour_exclusive) for the aeronautical day.

    The window opens ``margin_before_sunrise_min`` minutes before sunrise and
    closes ``margin_after_sunset_min`` minutes after sunset, then rounded to
    whole hours:
    - start: floor to the hour (most permissive — includes the partial first hour)
    - end_exclusive: ceil to the next hour (includes the partial last hour)

    Both values are clamped to [0, 23].  Raises ``ValueError`` if the sun does
    not rise or set on that day (polar phenomena).
    """
    rise, sset = sunrise_sunset(date, lat_deg, lon_deg)

    rise_total_min = rise.hour * 60 + rise.minute - margin_before_sunrise_min
    set_total_min = sset.hour * 60 + sset.minute + margin_after_sunset_min

    start_hour = rise_total_min // 60  # floor
    end_min_remainder = set_total_min % 60
    end_hour = set_total_min // 60 + (1 if end_min_remainder > 0 else 0)  # ceil

    return max(0, start_hour), min(23, end_hour)
