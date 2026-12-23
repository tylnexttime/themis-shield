"""Contract-v1 loopback app with separate detection admission and deadlines."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hmac
import json
import os
from pathlib import Path
from themis_shield.paths import app_data_dir
import re
import secrets
from threading import Lock, Thread
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from themis_shield import app_services as services
from themis_shield import review as reviews
from themis_shield.cloud.openai_compat import canonical, strict_json
from themis_shield.register.models import PackageNotShown
from themis_shield.register.models import ApprovalUsed
from themis_shield.router import GateFailure
from themis_shield.runtime.calibration import CalibrationStore, calibrate
from themis_shield.runtime.resources import read_identity

from . import status as status_sources
from .detection import DetectionControl
from .reasons import catalogue


def default_token_path():
    return app_data_dir() / "gate-token"


def default_operator_token_path():
    # The Operator's own credential (SEC-04): same format and checks as gate-token, never given to API clients.
    return app_data_dir() / "operator-token"


def read_gate_token(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
        raise ValueError("LOCAL_TOKEN_UNAVAILABLE")
    token = path.read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", token):
        raise ValueError("LOCAL_TOKEN_INVALID")
    return token


def calibration_run(router, model_id, mode):
    settings = router.runtime_settings
    return calibrate(
        router.runtime, model_id, CalibrationStore(settings.storage_dir / "calibration.json"),
        read_identity(settings.gpu_index), mode=mode,
    )


def create_app(
    router, *, token, operator_token=None, port=8742, launcher_code=None, clock=time.monotonic,
    detection_timeout_seconds=None, detection_lock_timeout_seconds=120, config_facts=None, ocr_source=None,
):
    # Client and Operator credentials are separate (SEC-04): the client token, or a session opened with the client
    # launcher code, never acts as the Operator; without an operator_token nobody can act as the Operator.
    if operator_token is not None and hmac.compare_digest(operator_token, token):
        raise ValueError("OPERATOR_TOKEN_MUST_DIFFER")
    timeout = (
        float(os.environ.get("THEMIS_DETECTION_TIMEOUT_SECONDS", "600"))
        if detection_timeout_seconds is None else detection_timeout_seconds
    )
    session_lock, maintenance = Lock(), Lock()
    control = DetectionControl(
        maintenance, lock_timeout=detection_lock_timeout_seconds, detection_timeout=timeout, clock=clock,
    )
    # GET /api/status: the configuration record kept at start (status.capture_config, then confirm_config, around
    # build_router; None when the launcher gave none) and the OCR source (formats/ocr.py, no engine is made).
    ocr_source = status_sources.OcrProbe() if ocr_source is None else ocr_source
    # The two catalogue counts are kept for 10 s, so polling pages never queue on the catalogues' write lock (L7).
    count_cache = status_sources.CountCache(10.0)
    raw_detector, raw_batch = router.detector, router.batch_detector
    router.detector, router.batch_detector = control.wrap(raw_detector), control.wrap(raw_batch)
    previews, handovers = services.PreviewStore(clock), services.HandoverStore()
    sessions, calibration_jobs = {}, {}
    operator_sessions, operator_codes = {}, {}
    code_digest = __import__("hashlib").sha256(launcher_code.encode()).digest() if launcher_code else None
    code_expiry = clock() + 120
    settings = {
        "local_target": "laptop", "default_local_model": "gemma4-e4b",
        "default_cloud_model": router.cloud_model_id,
    }

    async def cleanup_once():
        # Failure is not silently accepted as successful maintenance.
        try:
            await run_in_threadpool(router.cleanup_abandoned)
            app.state.cleanup_status = "ok"
        except Exception:
            app.state.cleanup_status = "unavailable"

    @asynccontextmanager
    async def lifespan(app):
        await cleanup_once()

        async def hourly():
            while True:
                await asyncio.sleep(3600)
                await cleanup_once()

        task = asyncio.create_task(hourly())
        try:
            yield
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            # Restore injected detector callables after this app's lifetime.
            router.detector, router.batch_detector = raw_detector, raw_batch

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.detection_control = control
    app.state.cleanup_status = "not-yet-run"

    def error(code, status=503):
        return JSONResponse(
            {"error": {"message": code, "type": "themis_error", "code": code}},
            status_code=status, headers={"Cache-Control": "no-store"},
        )

    @app.middleware("http")
    async def boundary(request, call_next):
        if request.client is None or request.client.host != "127.0.0.1":
            return error("LOOPBACK_REQUIRED", 403)
        if request.headers.get("host") != f"127.0.0.1:{port}":
            return error("LOOPBACK_HOST_REQUIRED", 403)
        if request.headers.get("origin") not in {None, f"http://127.0.0.1:{port}"}:
            return error("ORIGIN_DENIED", 403)
        path = request.url.path
        # "/api/..." is the API; the page's own script "/api.js" is a static file like the others (an Operator-only
        # browser session, which has no client cookie, could not load it, so the whole UI failed to start).
        api = path == "/api" or path.startswith("/api/")
        public = request.method == "GET" and not (api or path.startswith(("/v1", "/health")))
        if not public:
            supplied = request.headers.get("authorization", "")
            bearer = hmac.compare_digest(supplied, "Bearer " + token)
            operator_bearer = operator_token is not None and hmac.compare_digest(supplied, "Bearer " + operator_token)
            with session_lock:
                for table in (sessions, operator_sessions):
                    for key, expiry in tuple(table.items()):
                        if clock() >= expiry:
                            del table[key]
                authenticated = bearer or request.cookies.get("themis_session", "") in sessions
                operator = operator_bearer or request.cookies.get("themis_operator", "") in operator_sessions
            if path == "/api/operator" or path.startswith("/api/operator/"):
                # Every Operator endpoint needs the Operator credential; the client's is refused, nothing changes.
                if not operator:
                    return error("OPERATOR_CREDENTIAL_REQUIRED", 403 if authenticated else 401)
            elif not authenticated and not (operator and request.method == "GET" and path.startswith("/api/")):
                # The Operator credential only reads the app's views; it is never a client credential (/v1, hooks).
                return error("LOCAL_BEARER_REQUIRED", 401)
        if request.headers.get("content-encoding"):
            return error("CONTENT_ENCODING_UNSUPPORTED", 400)
        try:
            response = await call_next(request)
        except Exception:
            response = error("FRONT_DOOR_FAILED")
        response.headers.update({
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        })
        return response

    async def body(request, fields, optional=frozenset()):
        raw = bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw) > 2 * 1024 * 1024:
                raise ValueError("body bound")
        value = strict_json(bytes(raw))
        if type(value) is not dict or not fields <= set(value) <= fields | optional:
            raise ValueError("unsupported body")
        return value

    async def operation(function, *args, **kwargs):
        # No maintenance lock is held through detection or service work.
        if maintenance.locked():
            return error("CALIBRATION_MAINTENANCE")
        try:
            return await run_in_threadpool(function, *args, **kwargs)
        except GateFailure as failure:
            return error(failure.code, failure.status)
        except KeyError:
            return error("NOT_FOUND_OR_EXPIRED", 404)
        except PackageNotShown:
            return error("PACKAGE_NOT_SHOWN", 409)
        except ApprovalUsed:
            return error("APPROVAL_USED", 409)
        except PermissionError:
            return error("OPERATION_REFUSED", 403)
        except ValueError:
            return error("INVALID_OR_UNSAFE_REQUEST", 400)
        except Exception:
            return error("REQUIRED_SERVICE_UNAVAILABLE")

    def settings_view():
        return {
            **settings, "local_target_status": (
                "not configured" if settings["local_target"] == "dgx-spark" else "configured"
            ),
            "pilot_fixture_enabled": bool(router.pilot_fixture_enabled),
            "operator_console_enabled": bool(getattr(router, "operator_console_enabled", False)),
        }

    @app.get("/")
    async def root(request: Request):
        nonlocal code_digest
        supplied = request.query_params.get("t")
        if supplied is not None:
            digest = __import__("hashlib").sha256(supplied.encode()).digest()
            with session_lock:
                for key, expiry in tuple(operator_codes.items()):
                    if clock() >= expiry:
                        del operator_codes[key]
                operator_code = next((key for key in operator_codes if hmac.compare_digest(key, digest)), None)
                if operator_code is not None:
                    # A one-use Operator launcher code opens an Operator session (its own cookie).
                    del operator_codes[operator_code]
                    name, table = "themis_operator", operator_sessions
                elif code_digest is None or clock() >= code_expiry or not hmac.compare_digest(code_digest, digest):
                    return error("LAUNCHER_CODE_INVALID", 401)
                else:
                    code_digest = None
                    name, table = "themis_session", sessions
                cookie = secrets.token_urlsafe(32)
                table[cookie] = clock() + 8 * 3600
            response = RedirectResponse("/", status_code=303)
            response.set_cookie(
                name, cookie, httponly=True, samesite="strict",
                secure=False, max_age=8 * 3600, path="/",
            )
            return response
        index = Path(__file__).parent / "static" / "index.html"
        if not index.is_file():
            return Response("App static files not installed.", media_type="text/plain", status_code=503)
        from fastapi.responses import FileResponse
        return FileResponse(index)

    @app.get("/api/reasons")
    async def reasons():
        # 0.6.1: "next_steps" (what the person can do, per code) is additive; "reasons" is unchanged. Imported here so
        # that this handler is the only part of app.py package B changes.
        from .reasons import next_steps
        return {"reasons": catalogue(), "next_steps": next_steps()}

    @app.get("/api/models")
    async def models():
        return await operation(services.models, router)

    @app.get("/api/runtime")
    async def runtime():
        try:
            value = await run_in_threadpool(router.runtime.status)
            return {key: value.get(key) for key in (
                "loaded_models", "loaded_modes", "resources", "queue",
                "loading", "inference_active", "status", "resource_error",
            )}
        except Exception:
            return error("RUNTIME_UNAVAILABLE")

    def credential_of(request):
        # Which credential this request carried (the boundary has already admitted it), and when a browser session
        # ends. The client credential is named first, as the boundary treats it: a request carrying both is a client.
        supplied = request.headers.get("authorization", "")
        client_bearer = hmac.compare_digest(supplied.encode(), ("Bearer " + token).encode())
        operator_bearer = operator_token is not None and hmac.compare_digest(
            supplied.encode(), ("Bearer " + operator_token).encode())
        with session_lock:
            now = clock()
            client_cookie = sessions.get(request.cookies.get("themis_session", ""))
            operator_cookie = operator_sessions.get(request.cookies.get("themis_operator", ""))
        held = []
        if client_bearer or (client_cookie is not None and now < client_cookie):
            held.append(("client", None if client_bearer else client_cookie))
        if operator_bearer or (operator_cookie is not None and now < operator_cookie):
            held.append(("operator", None if operator_bearer else operator_cookie))
        if not held:
            raise PermissionError("no credential")
        role, expiry = held[0]
        return {
            "role": role, "roles": [name for name, _ in held],
            "session_expires_at": None if expiry is None else (
                datetime.now(timezone.utc) + timedelta(seconds=expiry - now)
            ).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    @app.get("/api/status")
    async def api_status(request: Request):
        # Read only and value-free (0.6.1 contract); client or Operator (GET), as /api/runtime. Not refused during a
        # calibration: it reports it.
        try:
            credential = credential_of(request)
        except Exception:
            return error("LOCAL_BEARER_REQUIRED", 401)
        try:
            return await run_in_threadpool(
                status_sources.view, router, control,
                credential=credential, config_facts=config_facts, ocr=ocr_source, counts=count_cache,
            )
        except Exception:
            return error("STATUS_UNAVAILABLE")

    @app.get("/api/capacity")
    async def capacity():
        return await operation(services.capacity, router)

    @app.get("/api/canary")
    async def canary_status():
        # v0.3 detector canary: value-free state (healthy, degraded, pending), per detector and the latest runs.
        monitor = getattr(router, "canary", None)
        if monitor is None:
            return {"enabled": False, "cloud_blocked": False}
        try:
            value = await run_in_threadpool(monitor.status)
            value["recent"] = list(monitor.history)[-10:]
            return value
        except Exception:
            return error("REQUIRED_SERVICE_UNAVAILABLE")

    @app.post("/api/canary/run")
    async def canary_run():
        # Run every detector's canary now (also the way to clear a degraded state once the cause is fixed). It takes
        # the detection lock, so it never interleaves with a document's detection.
        monitor = getattr(router, "canary", None)
        if monitor is None:
            return error("OPERATION_REFUSED", 403)
        run = control.wrap(lambda: monitor.run("manual"), stage="self-test")
        result = await operation(run)
        if isinstance(result, Response):
            return result
        return {**monitor.status(), "result": result.record()}

    @app.post("/api/preview")
    async def preview(request: Request):
        try:
            value = await body(request, {"text", "attachments", "intent"})
        except Exception:
            return error("INVALID_PREVIEW", 400)
        return await operation(previews.create, router, value)

    async def stream_response(response, *, app_metadata):
        iterator, sentinel = response.sse(), object()

        def step():
            return next(iterator, sentinel)

        async def events():
            latest = {}
            try:
                while True:
                    item = await run_in_threadpool(step)
                    if item is sentinel:
                        break
                    if app_metadata and item == "data: [DONE]\n\n":
                        yield "data: " + canonical({
                            "id": "chatcmpl-" + response.job_id, "object": "chat.completion.chunk",
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                            "themis": {
                                "route": response.route, "job_id": response.job_id, "reason": response.reason or "",
                                "tiers_ms": {str(key): value for key, value in response.timings_ms.items()},
                                "restored": latest.get("restored_tokens", 0),
                                "unknown_tokens": latest.get("unknown_tokens", 0),
                                "dropped_tokens": latest.get("dropped_tokens", 0),
                                "withheld_in_url": latest.get("withheld_in_url", 0),
                                "answer_source": "cloud" if response.route == "cloud-tokenised" else "local",
                            },
                        }).decode() + "\n\n"
                    elif item.startswith("data: {"):
                        value = strict_json(item[6:].strip())
                        latest = value.get("themis", latest)
                    yield item
            finally:
                try:
                    await run_in_threadpool(iterator.close)
                finally:
                    await run_in_threadpool(response.close)
        return StreamingResponse(
            events(), media_type="text/event-stream",
            headers={**response.headers, "X-Accel-Buffering": "no"},
        )

    @app.post("/api/chat")
    async def app_chat(request: Request):
        try:
            value = await body(request, {
                "preview_id", "messages", "model", "confirm_cloud", "conversation_id",
            })
            if type(value["confirm_cloud"]) is not bool:
                raise ValueError
            preview = previews.get(value["preview_id"])
            messages = deepcopy(value["messages"])
            if (
                not isinstance(messages, list) or not messages
                or any(not isinstance(message, dict) or not isinstance(message.get("content"), str) for message in messages)
                or messages[-1].get("role") != "user"
                or "\n\n".join(f"[{message.get('role')}]\n{message['content']}" for message in messages) != preview.text
            ):
                raise ValueError("preview does not match the conversation")
            messages[-1]["content"] += "".join(
                f"\n\nSynthetic document {index + 1}:\n{text}"
                for index, text in enumerate(preview.attachments)
            )
            model = (
                "themis/local:" + settings["default_local_model"]
                if preview.intent == "local" else value["model"]
            )
            headers = {"X-Themis-Conversation": value["conversation_id"]}
            if value["confirm_cloud"]:
                headers["X-Themis-Confirm-Cloud"] = "yes"
                if preview.safe.get("_job"):
                    headers["X-Themis-Confirm"] = preview.safe["_job"]
            outgoing = {"model": model, "messages": messages, "stream": True}
        except KeyError:
            return error("PREVIEW_EXPIRED", 410)
        except Exception:
            return error("INVALID_CHAT_OR_PREVIEW_BINDING", 400)
        if maintenance.locked():
            return error("CALIBRATION_MAINTENANCE")
        try:
            response = await run_in_threadpool(
                router.handle, outgoing, headers, source_document_count=1 + len(preview.attachments),
            )
            preview.safe["_job"] = response.job_id
            if response.status != 200:
                response.close()
                return error(response.reason, response.status)
            return await stream_response(response, app_metadata=True)
        except Exception:
            return error("CHAT_FAILED")

    @app.post("/v1/chat/completions")
    async def kilo_chat(request: Request):
        try:
            raw = bytearray()
            async for part in request.stream():
                raw.extend(part)
                if len(raw) > 2 * 1024 * 1024:
                    raise ValueError
            value = strict_json(bytes(raw))
        except Exception:
            return error("INVALID_JSON", 400)
        if maintenance.locked():
            return error("CALIBRATION_MAINTENANCE")
        try:
            response = await run_in_threadpool(router.handle, value, dict(request.headers))
            if value.get("stream") is True and response.status == 200:
                return await stream_response(response, app_metadata=False)
            response.close()
            return JSONResponse(response.body, status_code=response.status, headers=response.headers)
        except Exception:
            return error("CHAT_FAILED")

    @app.get("/v1/models")
    async def kilo_models():
        value = services.models(router)
        identifiers = ["themis/auto"] + [
            "themis/local:" + item["id"] for item in value["local"]
        ] + [item["id"] for item in value["cloud"]]
        return {"object": "list", "data": [
            {"id": identifier, "object": "model", "owned_by": "themis"} for identifier in identifiers
        ]}

    @app.get("/health")
    async def health():
        result = await run_in_threadpool(router.health)
        result["abandoned_cleanup"] = app.state.cleanup_status
        return JSONResponse(result, status_code=200 if result["gate"] == "ok" else 503)

    @app.get("/api/jobs")
    async def jobs(request: Request):
        return await operation(lambda: {"jobs": [
            services.job_view(row) for row in router.register.list_jobs(request.query_params.get("status"))
        ]})

    @app.get("/api/jobs/{job_id}")
    async def job(job_id: str):
        return await operation(lambda: services.job_view(router.register.get_details(job_id)))

    @app.get("/api/jobs/{job_id}/cloud-view")
    async def job_cloud_view(job_id: str):
        return await operation(services.cloud_view, router, job_id)

    def operator_enabled():
        return bool(getattr(router, "operator_console_enabled", False))

    @app.post("/api/operator/launcher")
    async def operator_launcher():
        # Only the Operator credential reaches here (boundary check): mint a one-use, two-minute browser code.
        if not operator_enabled():
            return error("OPERATOR_CONSOLE_DISABLED", 404)
        code = secrets.token_urlsafe(32)
        with session_lock:
            for key, expiry in tuple(operator_codes.items()):
                if clock() >= expiry:
                    del operator_codes[key]
            if len(operator_codes) >= 16:
                return error("OPERATION_REFUSED", 403)
            operator_codes[__import__("hashlib").sha256(code.encode()).digest()] = clock() + 120
        return {"code": code, "path": "/?t=" + code}

    @app.get("/api/operator/queue")
    async def operator_queue():
        if not operator_enabled():
            return error("OPERATOR_CONSOLE_DISABLED", 404)
        return await operation(lambda: {
            "label": "SYNTHETIC REHEARSAL",
            "jobs": [{
                **services.job_view(row), "summary": row["problem_summary_deid"],
                "size": {"documents": row["source_document_count"], "words": row["source_word_count"]},
                "major_flags": json.loads(row["major_reason_codes_json"]),
                # Value-free: the de-identified text, each hold point with its reason and place, how it was settled.
                "review": reviews.view(router, row["job_id"]),
            } for row in router.register.list_jobs()
                if row["route"] == "CLOUD" and (
                    row["status"] in {"Logged", "Awaiting-Operator", "Escalated-Review"}
                    and (row["stage1"] == "requested" or row["stage2"] == "pending")
                    # A package the trip-wire's check after approval sent back waits for re-approve or refuse.
                    or row["status"] == "Held-Offline" and reviews.tripwire_pending(router, row["job_id"])
                )],
        })

    async def operator_action(job_id, request, action):
        if not operator_enabled():
            return error("OPERATOR_CONSOLE_DISABLED", 404)
        try:
            # An approval names the package the page showed. A page that does not say (one opened before an upgrade)
            # gets the same plain refusal as one that shows an older package, not "invalid request".
            value = (
                await body(request, {"stage", "reason"}, {"manifest_hash"}) if action == "approve"
                else await body(request, {"reason"})
            )
        except Exception:
            return error("INVALID_OPERATOR_ACTION", 400)

        def act():
            row, actor, now = router.register.get_details(job_id), router.operator_identity, router.clock()
            shown = value.get("manifest_hash")
            if action == "approve" and (not shown or shown != row["manifest_hash"]):
                raise GateFailure("PACKAGE_NOT_SHOWN", 409)
            if action == "approve" and router.register.unresolved_points(job_id):
                # Release needs every highlighted point settled; the register refuses it for every approval path too.
                raise GateFailure("REVIEW_POINTS_UNRESOLVED", 409)
            if action == "approve":
                router.register.approve_stage(
                    job_id, value["stage"], "operator", value["reason"],
                    approver_identity=actor, expected_revision=row["approval_revision"],
                    # Never the current hash read here: the register compares it in the transaction that approves.
                    manifest_hash=shown, now=now,
                )
            else:
                getattr(router.register, action)(
                    job_id, "operator", value["reason"], approver_identity=actor, now=now,
                )
            return services.job_view(router.register.get_details(job_id))
        return await operation(act)

    @app.post("/api/operator/{job_id}/approve")
    async def approve(job_id: str, request: Request):
        return await operator_action(job_id, request, "approve")

    @app.post("/api/operator/{job_id}/refuse")
    async def refuse(job_id: str, request: Request):
        return await operator_action(job_id, request, "refuse")

    @app.post("/api/operator/{job_id}/escalate")
    async def escalate(job_id: str, request: Request):
        return await operator_action(job_id, request, "escalate")

    @app.post("/api/operator/{job_id}/withdraw-approval")
    async def withdraw_approval(job_id: str, request: Request):
        # An approval that has not been used yet can be taken back; the job is then refused.
        if not operator_enabled():
            return error("OPERATOR_CONSOLE_DISABLED", 404)
        try:
            await body(request, set())
        except Exception:
            return error("INVALID_OPERATOR_ACTION", 400)

        def withdraw():
            router.register.withdraw_approval(
                job_id, approver_identity=router.operator_identity, now=router.clock(),
            )
            return services.job_view(router.register.get_details(job_id))
        return await operation(withdraw)

    # -- Operator review, point by point (review.py). Every route here is under /api/operator/, so the boundary
    # already refuses anything but the Operator credential (the client token and client session get 403).

    @app.get("/api/operator/{job_id}/review")
    async def operator_review(job_id: str):
        if not operator_enabled():
            return error("OPERATOR_CONSOLE_DISABLED", 404)
        return await operation(reviews.view, router, job_id)

    async def point_action(job_id, point_id, request, kind):
        if not operator_enabled():
            return error("OPERATOR_CONSOLE_DISABLED", 404)
        try:
            value = await body(
                request, {"start", "end", "category"} if kind == "replace" else set(),
                {"manifest_hash"} if kind in {"replace", "not_personal", "undo"} else frozenset(),
            )
        except Exception:
            return error("INVALID_REVIEW_ACTION", 400)
        actor = router.operator_identity
        if kind == "reveal":
            # The original is returned to this response only (no-store): never written to the register or a log.
            # DD-30: the fact of the reveal (who, job, point, when) is recorded first, value-free.
            return await operation(reviews.reveal, router, job_id, point_id, actor=actor)
        if kind == "replace":
            return await operation(
                reviews.replace, router, job_id, point_id, value["start"], value["end"], value["category"],
                actor=actor, manifest_hash=value.get("manifest_hash"),
            )
        if kind == "stop":  # stopping sends nothing, whatever text is on screen
            return await operation(reviews.stop, router, job_id, point_id, actor=actor)
        return await operation(
            getattr(reviews, kind), router, job_id, point_id, actor=actor, manifest_hash=value.get("manifest_hash"),
        )

    @app.post("/api/operator/{job_id}/points/{point_id}/reveal")
    async def point_reveal(job_id: str, point_id: str, request: Request):
        return await point_action(job_id, point_id, request, "reveal")

    @app.post("/api/operator/{job_id}/points/{point_id}/not-personal")
    async def point_not_personal(job_id: str, point_id: str, request: Request):
        return await point_action(job_id, point_id, request, "not_personal")

    @app.post("/api/operator/{job_id}/points/{point_id}/replace")
    async def point_replace(job_id: str, point_id: str, request: Request):
        return await point_action(job_id, point_id, request, "replace")

    @app.post("/api/operator/{job_id}/points/{point_id}/stop")
    async def point_stop(job_id: str, point_id: str, request: Request):
        return await point_action(job_id, point_id, request, "stop")

    @app.post("/api/operator/{job_id}/points/{point_id}/undo")
    async def point_undo(job_id: str, point_id: str, request: Request):
        # Undo a mis-clicked "Not personal" or "Replace it" until stage two is approved (recorded: who, when).
        return await point_action(job_id, point_id, request, "undo")

    async def tripwire_action(job_id, request, verdict):
        if not operator_enabled():
            return error("OPERATOR_CONSOLE_DISABLED", 404)
        try:
            await body(request, set())
        except Exception:
            return error("INVALID_REVIEW_ACTION", 400)
        return await operation(reviews.tripwire_verdict, router, job_id, verdict, actor=router.operator_identity)

    @app.post("/api/operator/{job_id}/tripwire/reapprove")
    async def tripwire_reapprove(job_id: str, request: Request):
        # The check after approval flagged this package: send exactly it, unchanged and without another check.
        return await tripwire_action(job_id, request, "reapprove")

    @app.post("/api/operator/{job_id}/tripwire/refuse")
    async def tripwire_refuse(job_id: str, request: Request):
        return await tripwire_action(job_id, request, "refuse")

    @app.post("/api/handover")
    async def handover(request: Request):
        try:
            value = await body(request, {"job_id"})
        except Exception:
            return error("INVALID_HANDOVER", 400)
        return await operation(handovers.build, router, value["job_id"])

    @app.get("/api/handover/{job_id}/peer-view")
    async def peer_view(job_id: str):
        return await operation(handovers.peer_view, job_id)

    @app.post("/api/handover/{job_id}/peer-check")
    async def peer_check(job_id: str, request: Request):
        try:
            value = await body(request, {"checked", "note"})
        except Exception:
            return error("INVALID_PEER_CHECK", 400)
        return await operation(handovers.peer_check, job_id, value["checked"], value["note"])

    @app.get("/api/handover/{job_id}/download")
    async def download(job_id: str):
        value = await operation(handovers.download, job_id)
        if isinstance(value, Response):
            return value
        return Response(
            value, media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="clean-package.zip"'},
        )

    @app.get("/api/settings")
    async def get_settings():
        return settings_view()

    @app.post("/api/settings")
    async def post_settings(request: Request):
        try:
            value = await body(request, set(settings))
        except Exception:
            return error("INVALID_SETTINGS", 400)

        def change():
            if (
                value["local_target"] not in {"laptop", "dgx-spark"}
                or not router.runtime.catalogue.contains(value["default_local_model"])
                or value["default_cloud_model"] != router.cloud_model_id
            ):
                raise ValueError
            if "answer" not in router.runtime.catalogue.get(value["default_local_model"]).roles:
                raise ValueError("default local model must have answer role")
            if not isinstance(router.runtime.role_models, dict):
                raise ValueError("invalid runtime role mapping")
            router.runtime.role_models["answer"] = value["default_local_model"]
            router.local_target = value["local_target"]
            settings.update(value)
            return settings_view()
        return await operation(change)

    @app.post("/api/calibrate")
    async def start_calibration(request: Request):
        try:
            value = await body(request, {"model_id", "mode"})
            if value["mode"] not in {"full", "mmap"}:
                raise ValueError
            router.runtime.catalogue.get(value["model_id"])
        except Exception:
            return error("INVALID_CALIBRATION", 400)
        if not control.begin_maintenance():
            return error("CALIBRATION_MAINTENANCE")
        if len(calibration_jobs) >= 256:
            control.end_maintenance()
            return error("CALIBRATION_JOB_CAPACITY")
        identifier = "cal-" + secrets.token_hex(12)
        calibration_jobs[identifier] = {"job": identifier, "status": "queued", "result": None}

        def worker():
            try:
                calibration_jobs[identifier]["status"] = "running"
                result = calibration_run(router, value["model_id"], value["mode"])
                calibration_jobs[identifier].update(status="completed", result={
                    key: result.get(key) for key in (
                        "model_id", "mode", "measured_utc", "prompt_tok_s", "gen_tok_s",
                        "prompt_tokens", "gen_tokens", "load_seconds",
                    )
                })
            except Exception:
                calibration_jobs[identifier].update(
                    status="failed", result={"reason_code": "CALIBRATION_FAILED"},
                )
            finally:
                control.end_maintenance()
        try:
            Thread(target=worker, name="themis-calibration", daemon=True).start()
        except Exception:
            calibration_jobs[identifier].update(
                status="failed", result={"reason_code": "CALIBRATION_FAILED"},
            )
            control.end_maintenance()
            return error("CALIBRATION_FAILED")
        return {"job": identifier}

    @app.get("/api/calibrate/{identifier}")
    async def calibration_status(identifier: str):
        return calibration_jobs.get(identifier) or error("CALIBRATION_NOT_FOUND", 404)

    from .hooks_api import mount_hooks
    mount_hooks(app, router, token=token, maintenance=maintenance)
    app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", check_dir=False), name="static")
    return app
