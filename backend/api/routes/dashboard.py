from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.api.deps import get_current_user, get_db
from backend.schemas.api import DashboardStats
from backend.schemas.common import ApiResponse, ok
from backend.services.incident_service import IncidentService
from database.models import User

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/stats", response_model=ApiResponse[DashboardStats])
def stats(
    days: int = Query(default=30, ge=1, le=365),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApiResponse[DashboardStats]:
    return ok(IncidentService(db).dashboard(user.tenant_id, days=days))
