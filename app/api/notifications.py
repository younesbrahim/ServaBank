"""HTTP routes for user-private notifications."""
from fastapi import APIRouter, Depends, HTTPException, Query

from app.services.errors import NotificationServiceError


def build_notifications_router(notification_service, current_user) -> APIRouter:
    router = APIRouter(tags=["Notifications"])

    @router.get("/api/notifications")
    def list_notifications(
        unread_only: bool = False,
        limit: int = Query(50, ge=1, le=100),
        user=Depends(current_user),
    ):
        try:
            return notification_service.list_for_user(user["id"], unread_only=unread_only, limit=limit)
        except NotificationServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.patch("/api/notifications/{notification_id}/read")
    def mark_notification_read(notification_id: int, user=Depends(current_user)):
        try:
            return notification_service.mark_read(user["id"], notification_id)
        except NotificationServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @router.post("/api/notifications/read-all")
    def mark_all_notifications_read(user=Depends(current_user)):
        try:
            return notification_service.mark_all_read(user["id"])
        except NotificationServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return router
