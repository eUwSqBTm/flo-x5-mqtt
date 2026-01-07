"""Client for the flo X5 API."""

import requests
from datetime import datetime, timedelta
from enum import Enum
from typing import Any

from flo_client.auth import Auth
from flo_client.consts import (
    REFRESH_DELAY_SECS,
    SESSIONS_URL,
    HOMESTATION_URL_V31,
    SESSIONS_URL_V31,
    STATUS_KEY,
    STATE_KEY,
    STATE_AVAILABLE,
    STATE_INUSE,
    PILOT_STATE_KEY,
    PILOT_STATE_CONNECTED,
    PILOT_STATE_CHARGING,
    SESSION_CHARGING,
    SESSION_NOT_CHARGING,
)


class StationType(Enum):
    LEGACY = "legacy"
    OCPI = "ocpi"


class FloX5Client:
    def __init__(self, username: str, password: str) -> None:
        self.next_refresh = datetime.now()
        self._auth = Auth(username, password)

        self._station_type: StationType | None = None
        self._selected_station: dict | None = None
        self._cached_sessions: list[dict] | None = None

        self._refresh()

    def _refresh(self) -> None:
        # Refresh every minute at most
        if datetime.now() < self.next_refresh:
            return

        self._selected_station = None
        self._cached_sessions = None

        self.next_refresh = datetime.now() + timedelta(seconds=REFRESH_DELAY_SECS)

    def _get_json(self, url: str) -> Any:
        resp = requests.get(url, headers=self._get_headers())
        if resp.status_code != 200:
            raise Exception(f"GET {url} failed", resp.status_code, resp.text)
        return resp.json()

    def _get_headers(self) -> dict:
        return {
            "Accept": "*/*",
            "Authorization": "Bearer " + self._auth.get_access_token(),
        }

    def _get_sessions(self) -> list[dict]:
        if self._cached_sessions is not None:
            return self._cached_sessions

        # Use appropriate endpoint based on station type
        if self._station_type == StationType.OCPI:
            self._cached_sessions = self._get_json(SESSIONS_URL_V31)
        else:
            self._cached_sessions = self._get_json(SESSIONS_URL)

        return self._cached_sessions

    def get_station_by_name(self, name: str) -> dict | None:
        self._refresh()

        if self._selected_station is not None:
            return self._selected_station

        # v3.1 endpoint returns both OCPI and legacy stations
        hs = self._get_json(HOMESTATION_URL_V31)
        ocpi_list = hs.get("ocpiHomeStations", []) or []
        legacy_list = hs.get("legacyHomeStations", []) or []

        # Check if it's a OCPI station
        for s in ocpi_list:
            if s.get("physicalReference") == name:
                self._station_type = StationType.OCPI
                self._selected_station = s
                return s

        # Otherwise check legacy stations
        for s in legacy_list:
            if s.get("information", {}).get("name") == name:
                self._station_type = StationType.LEGACY
                self._selected_station = s
                return s

        return None

    def get_session_by_id(self, id: str) -> dict | None:
        for session in self._get_sessions():
            st = session.get("station", {})
            if st.get("id") == id:
                return session
        return None

    def station_id(self, station: dict) -> str:
        if self._station_type == StationType.OCPI:
            return station.get("chargingStationUid") or ""
        return station["information"]["id"]

    def get_device_meta(self, station: dict) -> dict:
        if self._station_type == StationType.OCPI:
            model = station.get("modelType") or "X5"
            return {
                "name": f"Flo {model}: {station.get('physicalReference') or 'Unknown'}",
                "model": model,
                "manufacturer": "AddEnergie",
                "identifiers": station.get("chargingStationUid") or "",
            }
        # Legacy model is "AddEnergie_SmartHOME_v1" - use "X5" in name for consistency
        return {
            "name": f"Flo X5: {station['information']['name']}",
            "model": station["information"]["model"],
            "manufacturer": "AddEnergie",
            "identifiers": station["information"]["id"],
        }

    def is_station_online(self, station: dict | None) -> bool:
        if station is None:
            return False
        if self._station_type == StationType.OCPI:
            return station.get("connectionStatus") == "Online"
        return station[STATUS_KEY][STATE_KEY] in (STATE_AVAILABLE, STATE_INUSE)

    def is_vehicle_connected(self, station: dict | None) -> bool:
        if station is None:
            return False
        if self._station_type == StationType.OCPI:
            # Check session presence with charging/not-charging states
            station_id = self.station_id(station)
            for s in self._get_sessions():
                st = s.get("station", {})
                if st.get("id") == station_id and s.get("sessionState") in (
                    SESSION_CHARGING,
                    SESSION_NOT_CHARGING,
                ):
                    return True
            # Fallback: treat Charging EVSE status as connected
            return station.get("evse", {}).get("status") == "Charging"
        return station[STATUS_KEY][PILOT_STATE_KEY] in (
            PILOT_STATE_CONNECTED,
            PILOT_STATE_CHARGING,
        )

    def is_vehicle_charging(self, station: dict | None) -> bool:
        if station is None:
            return False
        if self._station_type == StationType.OCPI:
            return station.get("evse", {}).get("status") == "Charging"
        return station[STATUS_KEY][PILOT_STATE_KEY] == PILOT_STATE_CHARGING
