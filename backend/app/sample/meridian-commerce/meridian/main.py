from fastapi import FastAPI

from meridian.api.routes.auth import router as auth_router
from meridian.api.routes.orders import router as orders_router
from meridian.core.config import settings

app = FastAPI(title="Meridian Commerce", version=settings.release)
app.include_router(auth_router, prefix="/v1")
app.include_router(orders_router, prefix="/v1")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "release": settings.release}
