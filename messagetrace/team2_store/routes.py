"""HTTP interface for event history, message listing, and manual retry."""

from fastapi import FastAPI, HTTPException, Query


def register_event_route(app: FastAPI, get_store):
    @app.get("/api/events")
    def list_events(message_id: str | None = None, limit: int = Query(100, ge=1, le=500)):
        if message_id is None:
            return get_store().event_list(limit)
        result = get_store().query(message_id)
        return result["events"][-limit:] if result else []


def register_delivery_routes(app: FastAPI, get_store, dispatch, get_max_attempts):
    @app.get("/api/messages")
    def list_messages(status: str | None = None, limit: int = Query(100, ge=1, le=500)):
        return get_store().message_list(status, limit)

    @app.post("/api/messages/{message_id}/retry")
    async def retry_message(message_id: str):
        message = get_store().get(message_id)
        if not message:
            raise HTTPException(404, "message not found")
        if message["status"] == "ACKED":
            raise HTTPException(409, "message already acknowledged")
        if message["attempts"] >= get_max_attempts():
            raise HTTPException(409, "maximum delivery attempts reached")
        return {"message_id": message_id, "status": await dispatch(message)}
