from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class HetznerAPIError(Exception):
    """Raised when the Hetzner Cloud API returns an error or cannot be reached."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class LocationInfo:
    name: str
    description: str
    country: str
    city: str
    network_zone: str


@dataclass(frozen=True)
class LocationAvailability:
    location: str
    available: bool
    deprecated: bool = False
    recommended: bool = False
    price_monthly_gross: str | None = None


@dataclass(frozen=True)
class ServerTypeInfo:
    id: int
    name: str
    description: str
    cores: int
    memory_gb: float
    disk_gb: int
    cpu_type: str
    architecture: str
    locations: dict[str, LocationAvailability] = field(default_factory=dict)

    @property
    def available_locations(self) -> list[str]:
        return sorted(
            loc_name
            for loc_name, info in self.locations.items()
            if info.available
        )

    def is_available_in(self, location: str | None = None) -> bool:
        if not location or location == "any":
            return len(self.available_locations) > 0
        loc = self.locations.get(location.lower())
        return bool(loc and loc.available)

    def format_specs(self) -> str:
        ram = f"{self.memory_gb:g} GB RAM"
        return f"{self.cores} vCPU · {ram} · {self.disk_gb} GB · {self.architecture}"


class HetznerClient:
    """Async client for the official Hetzner Cloud API v1."""

    def __init__(
        self,
        api_token: str,
        base_url: str = "https://api.hetzner.cloud/v1",
        timeout_seconds: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {api_token}",
                "Accept": "application/json",
            },
            timeout=timeout_seconds,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> HetznerClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def _get_paginated(self, path: str, resource_key: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page = 1

        while True:
            try:
                response = await self._client.get(
                    path,
                    params={"page": page, "per_page": 50},
                )
            except httpx.HTTPError as exc:
                raise HetznerAPIError(f"Erro de conexão com a API da Hetzner: {exc}") from exc

            if response.status_code == 401:
                raise HetznerAPIError(
                    "Token da API Hetzner inválido ou sem permissão (401).",
                    status_code=401,
                )
            if response.status_code == 429:
                raise HetznerAPIError(
                    "Limite de requisições da API Hetzner atingido (429).",
                    status_code=429,
                )
            if response.status_code >= 400:
                detail = response.text[:300]
                raise HetznerAPIError(
                    f"Erro na API Hetzner ({response.status_code}): {detail}",
                    status_code=response.status_code,
                )

            payload = response.json()
            batch = payload.get(resource_key, [])
            if isinstance(batch, list):
                items.extend(batch)

            pagination = (payload.get("meta") or {}).get("pagination") or {}
            next_page = pagination.get("next_page")
            if not next_page or next_page <= page:
                break
            page = next_page

        return items

    async def list_locations(self) -> dict[str, LocationInfo]:
        raw_locations = await self._get_paginated("/locations", "locations")
        result: dict[str, LocationInfo] = {}
        for item in raw_locations:
            name = str(item.get("name", "")).lower()
            if not name:
                continue
            result[name] = LocationInfo(
                name=name,
                description=str(item.get("description", "")),
                country=str(item.get("country", "")),
                city=str(item.get("city", "")),
                network_zone=str(item.get("network_zone", "")),
            )
        return result

    async def list_server_types(self) -> dict[str, ServerTypeInfo]:
        raw_types = await self._get_paginated("/server_types", "server_types")
        result: dict[str, ServerTypeInfo] = {}

        for item in raw_types:
            name = str(item.get("name", "")).lower()
            if not name:
                continue

            prices_by_location: dict[str, str] = {}
            for price_entry in item.get("prices") or []:
                loc_name = str(price_entry.get("location", "")).lower()
                monthly = (price_entry.get("price_monthly") or {}).get("gross")
                if loc_name and monthly is not None:
                    prices_by_location[loc_name] = str(monthly)

            locations_map: dict[str, LocationAvailability] = {}
            raw_locs = item.get("locations") or []

            for loc_entry in raw_locs:
                raw_loc = loc_entry.get("location")
                if isinstance(raw_loc, dict):
                    loc_name = str(raw_loc.get("name", "")).lower()
                else:
                    loc_name = str(raw_loc or "").lower()

                if not loc_name:
                    continue

                deprecation = loc_entry.get("deprecation")
                is_deprecated = bool(
                    deprecation is not None or loc_entry.get("is_deprecated", False)
                )

                # Hetzner Cloud API reports real-time capacity via locations[].available
                if "available" in loc_entry and loc_entry["available"] is not None:
                    is_available = bool(loc_entry["available"])
                else:
                    # Fallback if an older/custom response omits the explicit boolean
                    is_available = not is_deprecated

                locations_map[loc_name] = LocationAvailability(
                    location=loc_name,
                    available=is_available,
                    deprecated=is_deprecated,
                    recommended=bool(loc_entry.get("recommended", False)),
                    price_monthly_gross=prices_by_location.get(loc_name),
                )

            result[name] = ServerTypeInfo(
                id=int(item.get("id", 0)),
                name=name,
                description=str(item.get("description", name.upper())),
                cores=int(item.get("cores", 0)),
                memory_gb=float(item.get("memory", 0.0)),
                disk_gb=int(item.get("disk", 0)),
                cpu_type=str(item.get("cpu_type", "shared")),
                architecture=str(item.get("architecture", "x86")),
                locations=locations_map,
            )

        return result
