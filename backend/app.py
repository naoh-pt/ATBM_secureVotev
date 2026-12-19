import asyncio
import threading
import time
from collections import OrderedDict, deque
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from . import admin, auth, elections, operator
from .common import ApiError, iso, now
from .storage import Storage


MAX_BODY = 32 * 1024
MAX_PROFILE_BODY = 170 * 1024
MAX_REGISTRATION_BODY = 330 * 1024
MAX_ELECTION_BODY = 5_000_000
PASSWORD_PATHS = {"/api/auth/register", "/api/auth/challenge", "/api/auth/returning-device", "/api/auth/password",
                  "/api/support", "/api/support/status", "/operator/api/login"}


class RequestLimits:
    def __init__(self):
        self.hits = OrderedDict()
        self.lock = threading.Lock()

    def allowed(self, origin: str, group: str, limit: int) -> bool:
        key = origin, group
        moment = time.monotonic()
        with self.lock:
            hits = self.hits.setdefault(key, deque())
            self.hits.move_to_end(key)
            while len(self.hits) > 4096:
                self.hits.popitem(last=False)
            while hits and hits[0] <= moment - 60:
                hits.popleft()
            if len(hits) >= limit:
                return False
            hits.append(moment)
            return True


def error_response(status: int, code: str, message: str):
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def create_app(storage: Storage | None = None, *, demo_console: bool = False):
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.storage.initialize()
        yield

    app = FastAPI(title="Hòm phiếu V2", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.storage = storage or Storage.from_env()
    limits = RequestLimits()
    password_slots = asyncio.Semaphore(4)
    media_slots = asyncio.Semaphore(2)

    @app.middleware("http")
    async def protect_requests(request: Request, call_next):
        path = request.url.path.rstrip("/")
        method = request.method
        guarded = method == "POST" and path in PASSWORD_PATHS
        registration = method == "POST" and path == "/api/auth/register"
        profile_editor = method in {"PUT", "PATCH"} and path == "/api/auth/profile"
        election_editor = ((method == "POST" and path == "/api/admin/elections")
                           or (method == "PUT" and path.rpartition("/")[0] == "/api/admin/elections"))
        web_editor = demo_console and ((method == "POST" and path == "/operator/api/elections")
                                       or (method == "PUT" and path.rpartition("/")[0] == "/operator/api/elections"))
        if method in {"POST", "PUT", "PATCH"}:
            length = request.headers.get("content-length")
            if length is None or not length.isascii() or not length.isdecimal() or len(length) > 8:
                return security_headers(error_response(411, "length_required", "Yêu cầu cần khai báo độ dài dữ liệu."))
            limit = MAX_BODY
            if election_editor or web_editor:
                limit = MAX_ELECTION_BODY
            elif registration:
                limit = MAX_REGISTRATION_BODY
            elif profile_editor:
                limit = MAX_PROFILE_BODY
            if int(length) > limit:
                return security_headers(error_response(413, "request_too_large", "Dữ liệu gửi lên vượt giới hạn."))
            content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
            if int(length) and content_type != "application/json":
                return security_headers(error_response(415, "unsupported_content_type", "Yêu cầu cần sử dụng JSON."))
        address = request.client.host if request.client else "unknown"
        receipt_lookup = method == "GET" and path.startswith("/api/elections/") and "/ballots/" in path
        group = "receipt-verification" if receipt_lookup else path if guarded else "api"
        limit = 60 if group != "api" else 1200
        if not limits.allowed(address, group, limit):
            response = error_response(429, "rate_limited", "Có quá nhiều yêu cầu. Vui lòng thử lại sau ít phút.")
            response.headers["Retry-After"] = "60"
            return security_headers(response)
        if profile_editor or election_editor or web_editor:
            try:
                if web_editor:
                    await run_in_threadpool(operator.operator_admin, request)
                else:
                    await run_in_threadpool(auth.authenticated, request, admin=election_editor)
            except ApiError as error:
                return security_headers(error_response(error.status, error.code, error.message))
        slots = password_slots if guarded else media_slots if (profile_editor or election_editor or web_editor) else None
        if slots is not None:
            try:
                await asyncio.wait_for(slots.acquire(), timeout=2)
            except asyncio.TimeoutError:
                response = error_response(429, "rate_limited", "Hệ thống đang bận. Vui lòng thử lại sau giây lát.")
                response.headers["Retry-After"] = "2"
                return security_headers(response)
            try:
                response = await call_next(request)
            finally:
                slots.release()
        else:
            response = await call_next(request)
        return security_headers(response)

    @app.exception_handler(ApiError)
    async def handled_api_error(request: Request, error: ApiError):
        return error_response(error.status, error.code, error.message)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, error: RequestValidationError):
        return error_response(422, "invalid_input", "Dữ liệu gửi lên chưa đúng định dạng.")

    @app.exception_handler(HTTPException)
    async def handled_http_error(request: Request, error: HTTPException):
        return error_response(error.status_code, "http_error", "Không thể xử lý yêu cầu này.")

    @app.get("/api/health")
    def health():
        return {"status": "ok", "protocol": 2, "server_time": iso(now())}

    app.include_router(auth.router)
    app.include_router(elections.router)
    app.include_router(admin.router)
    app.include_router(admin.support)
    if demo_console:
        app.include_router(operator.router)
    return app


def security_headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


app = create_app()
