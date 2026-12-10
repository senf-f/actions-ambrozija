"""Scrape daily maximum air temperature and morning sea temperature (06 UTC) from DHMZ XML feeds."""
import datetime
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from src import db_handler
from src.dhmz import fetch_xml
from src.config import (
    AIR_STATIONS,
    SEA_HOUR_UTC,
    SEA_STATIONS,
    SEA_URL,
    TMAX_URL,
)

ZAGREB = ZoneInfo("Europe/Zagreb")


def _iso(datum):
    return datetime.datetime.strptime(datum.strip().rstrip("."), "%d.%m.%Y").date().isoformat()


def _float(text):
    """DHMZ uses padded numbers and '-' / empty for missing readings."""
    try:
        return float((text or "").strip())
    except ValueError:
        return None


def _sea_hour(iso_date):
    """Local column label of the SEA_HOUR_UTC reading on that day."""
    instant = datetime.datetime.fromisoformat(iso_date).replace(
        hour=SEA_HOUR_UTC, tzinfo=datetime.timezone.utc)
    return f"{instant.astimezone(ZAGREB).hour:02d}"


def parse_tmax(xml_text):
    """Parse tx.xml. Returns (iso_date, termin, [(station, city, temp_max_c), ...]).

    `datum` is the day the maxima belong to, which is normally yesterday — the
    file is published after its cut-off and then served all of the next day.
    Callers must store against it rather than against today's date.
    """
    root = ET.fromstring(xml_text)
    iso_date = _iso(root.findtext("datumtermin/datum", ""))
    termin = root.findtext("datumtermin/termin", "").strip().zfill(2)

    rows = []
    for grad in root.findall("grad"):
        station = (grad.findtext("ime") or "").strip()
        if station not in AIR_STATIONS:
            continue
        temp = _float(grad.findtext("tempmax"))
        if temp is not None:
            rows.append((station, AIR_STATIONS[station], temp))
    return iso_date, termin, rows



def missing_stations(rows):
    """Configured air stations with no reading in the parsed feed.

    The evening publish of tx.xml lists only part of the stations (Pula among the
    missing ones); the rest are added by the next morning.
    """
    found = {station for station, _, _ in rows}
    return [station for station in AIR_STATIONS if station not in found]

def parse_sea(xml_text):
    """Parse more_n.xml, which holds every measurement hour of the day at once.

    Returns (iso_date, hour, [(station, temp_c), ...]) for the morning reading,
    where hour is the local label it carries that day.
    """
    root = ET.fromstring(xml_text)
    iso_date = _iso(root.findtext("Datum", ""))
    hour = _sea_hour(iso_date)

    blocks = root.findall("Podatci")
    header = [t.text.strip().zfill(2) for t in blocks[0].findall("Termin") if t.text]
    col = header.index(hour)

    rows = []
    for block in blocks[1:]:
        station = (block.findtext("Postaja") or "").strip()
        if station not in SEA_STATIONS:
            continue
        temp = _float(block.findall("Termin")[col].text)
        if temp is not None:
            rows.append((station, temp))
    return iso_date, hour, rows


def main():
    conn = db_handler.setup_db()
    try:
        # Rows are filed under the feed's own date and replace earlier ones, so a
        # later run of the same feed only fills in stations that were missing.
        date, termin, rows = parse_tmax(fetch_xml(TMAX_URL))
        for station, city, temp in rows:
            db_handler.insert(conn, "air_temp_data", station=station, city=city,
                              temp_c=temp, hour=termin, date=date)
        print(f"[air max] {date} (termin {termin}h): stored {len(rows)} station(s)")
        missing = missing_stations(rows)
        if missing:
            print(f"[air max] {date}: not in the feed yet: {', '.join(missing)}")

        date, hour, rows = parse_sea(fetch_xml(SEA_URL))
        for station, temp in rows:
            db_handler.insert(conn, "sea_temp_data", station=station, temp_c=temp,
                              hour=hour, date=date)
        print(f"[sea] {date} {hour}h: stored {len(rows)} station(s)")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
