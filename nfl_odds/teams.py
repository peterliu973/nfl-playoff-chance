"""Static team data: conference, division, home stadium and roof type.

Abbreviations match ESPN's API. Roof types:
  dome        fixed roof (or SoFi's covered canopy): no weather effect
  retractable treated as closed in December/January: no weather effect
  open        weather applies
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Team:
    abbr: str
    name: str
    conf: str        # "AFC" | "NFC"
    division: str    # e.g. "AFC East"
    lat: float
    lon: float
    roof: str        # "dome" | "retractable" | "open"
    warm: bool       # plays home games indoors or in a warm climate


_RAW = [
    # abbr, name, conf, div, lat, lon, roof, warm
    ("BUF", "Buffalo Bills", "AFC", "East", 42.774, -78.787, "open", False),
    ("MIA", "Miami Dolphins", "AFC", "East", 25.958, -80.239, "open", True),
    ("NE", "New England Patriots", "AFC", "East", 42.091, -71.264, "open", False),
    ("NYJ", "New York Jets", "AFC", "East", 40.814, -74.074, "open", False),
    ("BAL", "Baltimore Ravens", "AFC", "North", 39.278, -76.623, "open", False),
    ("CIN", "Cincinnati Bengals", "AFC", "North", 39.095, -84.516, "open", False),
    ("CLE", "Cleveland Browns", "AFC", "North", 41.506, -81.700, "open", False),
    ("PIT", "Pittsburgh Steelers", "AFC", "North", 40.447, -80.016, "open", False),
    ("HOU", "Houston Texans", "AFC", "South", 29.685, -95.411, "retractable", True),
    ("IND", "Indianapolis Colts", "AFC", "South", 39.760, -86.164, "retractable", True),
    ("JAX", "Jacksonville Jaguars", "AFC", "South", 30.324, -81.637, "open", True),
    ("TEN", "Tennessee Titans", "AFC", "South", 36.166, -86.771, "open", False),
    ("DEN", "Denver Broncos", "AFC", "West", 39.744, -105.020, "open", False),
    ("KC", "Kansas City Chiefs", "AFC", "West", 39.049, -94.484, "open", False),
    ("LV", "Las Vegas Raiders", "AFC", "West", 36.091, -115.184, "dome", True),
    ("LAC", "Los Angeles Chargers", "AFC", "West", 33.953, -118.339, "dome", True),
    ("DAL", "Dallas Cowboys", "NFC", "East", 32.748, -97.093, "retractable", True),
    ("NYG", "New York Giants", "NFC", "East", 40.814, -74.074, "open", False),
    ("PHI", "Philadelphia Eagles", "NFC", "East", 39.901, -75.168, "open", False),
    ("WSH", "Washington Commanders", "NFC", "East", 38.908, -76.864, "open", False),
    ("CHI", "Chicago Bears", "NFC", "North", 41.862, -87.617, "open", False),
    ("DET", "Detroit Lions", "NFC", "North", 42.340, -83.046, "dome", True),
    ("GB", "Green Bay Packers", "NFC", "North", 44.501, -88.062, "open", False),
    ("MIN", "Minnesota Vikings", "NFC", "North", 44.974, -93.258, "dome", True),
    ("ATL", "Atlanta Falcons", "NFC", "South", 33.755, -84.401, "retractable", True),
    ("CAR", "Carolina Panthers", "NFC", "South", 35.226, -80.853, "open", False),
    ("NO", "New Orleans Saints", "NFC", "South", 29.951, -90.081, "dome", True),
    ("TB", "Tampa Bay Buccaneers", "NFC", "South", 27.976, -82.503, "open", True),
    ("ARI", "Arizona Cardinals", "NFC", "West", 33.528, -112.263, "retractable", True),
    ("LAR", "Los Angeles Rams", "NFC", "West", 33.953, -118.339, "dome", True),
    ("SF", "San Francisco 49ers", "NFC", "West", 37.403, -121.970, "open", False),
    ("SEA", "Seattle Seahawks", "NFC", "West", 47.595, -122.332, "open", False),
]

TEAMS: dict[str, Team] = {
    r[0]: Team(r[0], r[1], r[2], f"{r[2]} {r[3]}", r[4], r[5], r[6], r[7]) for r in _RAW
}
ABBRS: list[str] = [r[0] for r in _RAW]
INDEX: dict[str, int] = {a: i for i, a in enumerate(ABBRS)}
CONFERENCES = ("AFC", "NFC")
DIVISIONS: dict[str, list[str]] = {}
for _t in TEAMS.values():
    DIVISIONS.setdefault(_t.division, []).append(_t.abbr)
