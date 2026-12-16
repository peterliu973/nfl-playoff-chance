from nfl_odds.espn import _spread_from_details, parse_team_meta


def _competitor(abbr, **team):
    return {"homeAway": "home", "team": {"abbreviation": abbr, **team}}


def test_parse_team_meta():
    raw = {"weeks": [{"events": [{"competitions": [{"competitors": [
        _competitor("SEA", shortDisplayName="Seahawks", color="002a5c", alternateColor="69be28",
                    logo="https://x/sea.png", logoDark="https://x/dark/sea.png"),
        _competitor("XXX", shortDisplayName="Not a team"),
        _competitor("NE"),                                   # missing fields fall back
    ]}]}]}]}
    meta = parse_team_meta(raw)
    assert set(meta) == {"SEA", "NE"}
    assert meta["SEA"] == {"short": "Seahawks", "color": "#002a5c", "alt_color": "#69be28",
                           "logo": "https://x/sea.png", "logo_dark": "https://x/dark/sea.png"}
    assert meta["NE"]["short"] == "NE" and meta["NE"]["color"] == "#666666"


def test_spread_from_details():
    assert _spread_from_details("KC -3.5", "KC") == -3.5     # home favored
    assert _spread_from_details("KC -3.5", "BUF") == 3.5
    assert _spread_from_details("EVEN", "KC") == 0.0
