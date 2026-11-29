"""Opt-in TaskFlow signed ping and replay through a disposable receiver."""

import asyncio
import os
import secrets
import socket
import subprocess
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from motor.motor_asyncio import AsyncIOMotorClient

from api.routes import webhooks
from core import database
from core.config import settings
from domain.services.webhook_event_processor import WebhookEventProcessor

pytestmark = [pytest.mark.anyio, pytest.mark.skipif(
    os.getenv("SAMANVAYA_TASKFLOW_WEBHOOK_PROBE") != "1", reason="Opt-in temporary GitHub hook and local tunnel",
)]
REPO = "Mounesh05/taskflow-samanvaya-lab"
GITHUB = f"https://api.github.com/repos/{REPO}"


async def eventually(check, description, timeout=45):
    try:
        async with asyncio.timeout(timeout):
            while not (value := await check()):
                await asyncio.sleep(1)
            return value
    except TimeoutError:
        pytest.fail(description)


async def test_signed_github_ping_and_redelivery(monkeypatch):
    token = os.environ.get("SAMANVAYA_TASKFLOW_READ_TOKEN")
    assert bool(token), "Existing authorized GitHub integration required"
    probe = uuid4().hex
    temporary_secret = secrets.token_urlsafe(48)
    db_name = "samanvaya_taskflow_hook_" + probe
    motor = AsyncIOMotorClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=5000)
    db = motor[db_name]
    proc = server = server_task = temporary_hook = None
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    path = f"/closure-webhook-probe-{probe}/github"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    async with httpx.AsyncClient(base_url=GITHUB, headers=headers, timeout=15) as github, httpx.AsyncClient(
        timeout=8, follow_redirects=False
    ) as edge:
        try:
            hook = await github.get("hooks/716197520")
            assert hook.status_code == 200
            old = urlsplit(hook.json()["config"]["url"])
            assert old.scheme == "https" and old.hostname and old.hostname.endswith(
                (".ngrok-free.app", ".ngrok-free.dev", ".ngrok.app", ".ngrok.io")
            )
            origin = f"https://{old.hostname}"
            await motor.admin.command("ping")
            await db.projects.insert_one({"id": "TASKFLOW-PROBE", "org_id": "CLOSURE-PROBE"})
            await db.github_project_configs.insert_one({
                "project_id": "TASKFLOW-PROBE", "org_id": "CLOSURE-PROBE",
                "repository_owner": "Mounesh05", "repository_name": "taskflow-samanvaya-lab",
            })
            monkeypatch.setattr(database, "get_db", lambda: db)
            monkeypatch.setattr(settings, "GITHUB_WEBHOOK_SECRET", temporary_secret)
            processor = WebhookEventProcessor()
            monkeypatch.setattr(webhooks, "event_processor", processor)
            app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
            app.add_api_route(path, webhooks.github_webhook, methods=["POST"])

            @app.get(path)
            async def readiness():
                return {"probe": probe}

            server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False,
                                                    log_level="error", lifespan="off"))
            server_task = asyncio.create_task(server.serve(sockets=[listener]))
            proc = subprocess.Popen(
                ["ngrok", "http", f"127.0.0.1:{port}", "--inspect=false", "--url", origin],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )

            async def reachable():
                if proc.poll() is not None:
                    pytest.fail("The authorized local agent could not bind the registered ngrok hostname")
                try:
                    response = await edge.get(origin + path, headers={"ngrok-skip-browser-warning": "1"})
                    return response.status_code == 200 and response.json().get("probe") == probe
                except (httpx.HTTPError, ValueError):
                    return False

            await eventually(reachable, "The registered ngrok hostname did not reach the isolated receiver")
            created = await github.post("hooks", json={"name": "web", "active": True, "events": ["pull_request"],
                "config": {"url": origin + path, "content_type": "json", "secret": temporary_secret,
                           "insecure_ssl": "0"}})
            assert created.status_code == 201, f"Temporary hook creation returned HTTP {created.status_code}"
            temporary_hook = created.json()["id"]

            async def delivery(redelivery):
                response = await github.get(f"hooks/{temporary_hook}/deliveries")
                if response.status_code != 200:
                    return None
                return next((row for row in response.json() if row.get("event") == "ping"
                             and row.get("redelivery") is redelivery and row.get("status_code") == 200), None)

            first = await eventually(lambda: delivery(False), "GitHub did not report a successful signed ping")
            accepted = await db.webhook_events.find_one({"event_type": "ping"})
            assert accepted and accepted["repository"] == REPO and accepted["project_id"] == "TASKFLOW-PROBE"
            replay = await github.post(f"hooks/{temporary_hook}/deliveries/{first['id']}/attempts")
            assert replay.status_code == 202
            second = await eventually(lambda: delivery(True), "GitHub did not report a successful ping redelivery")
            assert await db.webhook_events.count_documents({"event_type": "ping"}) == 1
            print(f"Signed TaskFlow ping and redelivery accepted. GitHub delivery IDs {first['id']} and {second['id']}.")
        finally:
            try:
                if temporary_hook is not None:
                    disabled = await github.patch(f"hooks/{temporary_hook}", json={"active": False})
                    assert disabled.status_code == 200 and disabled.json().get("active") is False, (
                        f"Temporary hook {temporary_hook} requires deactivation"
                    )
            finally:
                if server is not None:
                    server.should_exit = True
                if server_task is not None:
                    await server_task
                if proc is not None and proc.poll() is None:
                    proc.terminate()
                    await asyncio.to_thread(proc.wait, 10)
                listener.close()
                await motor.drop_database(db_name)
                motor.close()
