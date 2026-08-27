import time
import httpx
from tenacity import retry, stop_after_attempt, wait_fixed
from typing import Dict, Any, Optional

from mlb_stats_lab.config import ESPN_REQUEST_DELAY_SEC, SPORT, LEAGUE

class ESPNAPIError(Exception):
    """Custom exception for ESPN API failures."""
    pass

class ESPNClient:
    def __init__(self):
        self.site_v2_url = f"https://site.api.espn.com/apis/site/v2/sports/{SPORT}/{LEAGUE}"
        self.web_v3_url = f"https://site.web.api.espn.com/apis/common/v3/sports/{SPORT}/{LEAGUE}"
        # Use a persistent client for connection pooling
        self.http_client = httpx.Client(timeout=10.0)

    @retry(stop=stop_after_attempt(3), wait=wait_fixed(2))
    def _get(self, url: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Base GET method with retries and rate-limiting."""
        time.sleep(ESPN_REQUEST_DELAY_SEC)  # Throttle requests
        
        response = self.http_client.get(url, params=params)
        
        if response.status_code != 200:
            raise ESPNAPIError(f"API Error {response.status_code} for {url}: {response.text}")
            
        return response.json()

    def get_teams(self) -> Dict[str, Any]:
        """Fetch all MLB teams."""
        url = f"{self.site_v2_url}/teams"
        return self._get(url)

    def get_team_roster(self, team_id: int) -> Dict[str, Any]:
        """Fetch the current roster for a specific team."""
        url = f"{self.site_v2_url}/teams/{team_id}/roster"
        return self._get(url)

    def get_scoreboard(self, date_str: str) -> Dict[str, Any]:
        """Fetch scoreboard for a specific date in YYYYMMDD format."""
        url = f"{self.site_v2_url}/scoreboard"
        params = {"dates": date_str}
        return self._get(url, params=params)

    def get_game_summary(self, game_id: int) -> Dict[str, Any]:
        """Fetch play-by-play and boxscore summary for a specific game."""
        url = f"{self.site_v2_url}/summary"
        params = {"event": game_id}
        return self._get(url, params=params)

    def get_statistics_by_athlete(self, season: int, category: str, limit: int = 50, page: int = 1) -> Dict[str, Any]:
        """
        Fetch bulk paginated season stats for batting or pitching.
        category must be 'batting' or 'pitching'.
        """
        url = f"{self.web_v3_url}/statistics/byathlete"
        params = {
            "season": season,
            "seasontype": 2,  # 2 = Regular Season
            "category": category,
            "limit": limit,
            "page": page
        }
        return self._get(url, params=params)

    def get_athlete_gamelog(self, player_id: int, season: int) -> Dict[str, Any]:
        """Fetch per-game stat logs for a specific player and season."""
        url = f"{self.web_v3_url}/athletes/{player_id}/gamelog"
        params = {"season": season}
        return self._get(url, params=params)

    def close(self):
        self.http_client.close()