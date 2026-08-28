import urllib.parse

player_name = "Pedro Martinez"
season = "2004"

# 1. Get the MLB personId
safe_name = urllib.parse.quote(player_name)
search_url = f"https://statsapi.mlb.com/api/v1/people/search?names={safe_name}"
search_data = requests.get(search_url).json()

person_id = search_data['people'][0]['id']

# 2. Fetch their Game Log for the missing season
log_url = f"https://statsapi.mlb.com/api/v1/people/{person_id}/stats?stats=gameLog&group=hitting,pitching&season={season}"
log_data = requests.get(log_url).json()

splits = log_data.get("stats", [])[0].get("splits", [])
print(f"Recovered {len(splits)} game logs for {player_name} in {season}.")

# Example: Print their stats from a specific game
for game in splits:
    print(f"Date: {game['date']}, Opponent: {game['opponent']['name']}, Stats: {game['stat']}")