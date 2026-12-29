"""Whether this copy can serve: Docker and the smoke test ask. Public, so it gives no detail."""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .http import GuardedRoute, access

router = APIRouter(route_class=GuardedRoute)


@router.get("/api/health")
@access("public")
def health(request: Request) -> JSONResponse:
    ready = request.app.state.database_ready()
    return JSONResponse(
        {"status": "ok" if ready else "unavailable"},
        status_code=200 if ready else 503,
        headers={"Cache-Control": "no-store"},
    )
