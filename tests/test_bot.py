from __future__ import annotations

import httpx
import pytest
import respx

from bot.hetzner import HetznerAPIError, HetznerClient
from bot.monitor import check_all_watches, evaluate_watch_transition
from bot.storage import WatchStorage


@pytest.mark.asyncio
async def test_hetzner_client_pagination_and_availability() -> None:
    with respx.mock(base_url="https://api.hetzner.cloud/v1") as mock:
        mock.get("/server_types", params={"page": "1", "per_page": "50"}).mock(
            return_value=httpx.Response(
                200,
                json={
                    "server_types": [
                        {
                            "id": 1,
                            "name": "cax11",
                            "description": "CAX11",
                            "cores": 2,
                            "memory": 4.0,
                            "disk": 40,
                            "cpu_type": "shared",
                            "architecture": "arm",
                            "prices": [
                                {
                                    "location": "fsn1",
                                    "price_monthly": {"gross": "4.51"},
                                },
                                {
                                    "location": "nbg1",
                                    "price_monthly": {"gross": "4.51"},
                                },
                            ],
                            "locations": [
                                {"location": "fsn1", "available": True, "deprecation": None},
                                {"location": "nbg1", "available": False, "deprecation": None},
                            ],
                        }
                    ],
                    "meta": {"pagination": {"page": 1, "next_page": 2}},
                },
            )
        )
        mock.get("/server_types", params={"page": "2", "per_page": "50"}).mock(
            return_value=httpx.Response(
                200,
                json={
                    "server_types": [
                        {
                            "id": 2,
                            "name": "cpx21",
                            "description": "CPX21",
                            "cores": 3,
                            "memory": 4.0,
                            "disk": 80,
                            "cpu_type": "shared",
                            "architecture": "x86",
                            "prices": [],
                            "locations": [
                                {"location": {"name": "hel1"}, "available": True},
                            ],
                        }
                    ],
                    "meta": {"pagination": {"page": 2, "next_page": None}},
                },
            )
        )

        async with HetznerClient(api_token="test-token") as client:
            types = await client.list_server_types()

    assert set(types.keys()) == {"cax11", "cpx21"}
    assert types["cax11"].available_locations == ["fsn1"]
    assert types["cax11"].is_available_in("fsn1") is True
    assert types["cax11"].is_available_in("nbg1") is False
    assert types["cax11"].locations["fsn1"].price_monthly_gross == "4.51"
    assert types["cpx21"].available_locations == ["hel1"]


@pytest.mark.asyncio
async def test_hetzner_client_auth_error() -> None:
    with respx.mock(base_url="https://api.hetzner.cloud/v1") as mock:
        mock.get("/server_types").mock(return_value=httpx.Response(401, json={"error": {}}))
        async with HetznerClient(api_token="bad-token") as client:
            with pytest.raises(HetznerAPIError) as exc_info:
                await client.list_server_types()
    assert exc_info.value.status_code == 401


def test_storage_crud_and_deduplication(tmp_path) -> None:
    storage = WatchStorage(tmp_path / "test.db")

    w1, created1 = storage.add_watch(100, "CAX11", "FSN1", initial_available_locations=[])
    assert created1 is True
    assert w1.server_type == "cax11"
    assert w1.location == "fsn1"
    assert w1.last_available_locations == ()

    w1_dup, created_dup = storage.add_watch(100, "cax11", "fsn1")
    assert created_dup is False
    assert w1_dup.id == w1.id

    storage.update_check_state(w1.id, ["fsn1"], notified=True)
    watches = storage.list_watches(chat_id=100)
    assert len(watches) == 1
    assert watches[0].last_available_locations == ("fsn1",)
    assert watches[0].last_notified_at is not None

    assert storage.remove_watch_by_id(100, w1.id) is True
    assert storage.list_watches(chat_id=100) == []


@pytest.mark.asyncio
async def test_monitor_notifies_only_on_new_availability(tmp_path) -> None:
    storage = WatchStorage(tmp_path / "monitor.db")
    storage.add_watch(42, "cax11", "fsn1", initial_available_locations=[])
    sent_messages: list[tuple[int, str]] = []

    async def fake_send(chat_id: int, text: str) -> None:
        sent_messages.append((chat_id, text))

    with respx.mock(base_url="https://api.hetzner.cloud/v1") as mock:
        # 1st check: still unavailable -> no notification
        mock.get("/server_types").mock(
            return_value=httpx.Response(
                200,
                json={
                    "server_types": [
                        {
                            "id": 1,
                            "name": "cax11",
                            "cores": 2,
                            "memory": 4,
                            "disk": 40,
                            "architecture": "arm",
                            "locations": [{"location": "fsn1", "available": False}],
                        }
                    ]
                },
            )
        )
        async with HetznerClient(api_token="tok") as client:
            count1 = await check_all_watches(client, storage, fake_send)
            assert count1 == 0
            assert sent_messages == []

            # 2nd check: becomes available -> 1 notification
            mock.get("/server_types").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "server_types": [
                            {
                                "id": 1,
                                "name": "cax11",
                                "cores": 2,
                                "memory": 4,
                                "disk": 40,
                                "architecture": "arm",
                                "prices": [
                                    {"location": "fsn1", "price_monthly": {"gross": "4.51"}}
                                ],
                                "locations": [{"location": "fsn1", "available": True}],
                            }
                        ]
                    },
                )
            )
            count2 = await check_all_watches(client, storage, fake_send)
            assert count2 == 1
            assert len(sent_messages) == 1
            assert sent_messages[0][0] == 42
            assert "CAX11" in sent_messages[0][1]
            assert "fsn1" in sent_messages[0][1]
            assert "4.51" in sent_messages[0][1]

            # 3rd check: still available -> no duplicate spam
            count3 = await check_all_watches(client, storage, fake_send)
            assert count3 == 0
            assert len(sent_messages) == 1


def test_evaluate_watch_transition_unavailable_alert(tmp_path) -> None:
    storage = WatchStorage(tmp_path / "t.db")
    watch, _ = storage.add_watch(1, "cpx21", "any", initial_available_locations=["fsn1"])

    assert evaluate_watch_transition(watch, [], notify_on_unavailable=False) is None
    tr = evaluate_watch_transition(watch, [], notify_on_unavailable=True)
    assert tr is not None
    assert tr.kind == "unavailable"
    assert tr.locations == ("fsn1",)
