import requests

# Example: Date of the missing game (YYYY-MM-DD)
date_str = "2017-06-08"
url = f"https://statsapi.mlb.com/api/v1/schedule?sportId=1&date={date_str}"

resp = requests.get(url).json()
for date in resp.get("dates", []):
    for game in date.get("games", []):
        print(f"Matchup: {game['teams']['away']['team']['name']} @ {game['teams']['home']['team']['name']}")
        print(f"MLB gamePk: {game['gamePk']}\n")

game_pk = 491004
pbp_url = f"https://statsapi.mlb.com/api/v1.1/game/{game_pk}/feed/live"

pbp_data = requests.get(pbp_url).json()
all_plays = pbp_data.get("liveData", {}).get("plays", {}).get("allPlays", [])

print(f"Recovered {len(all_plays)} play-by-play events from MLB Stats API.")