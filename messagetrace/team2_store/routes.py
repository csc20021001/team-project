"""Read-only HTTP access to the durable delivery event journal."""

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict


class AckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipient: str


def register_event_route(app: FastAPI, get_store):
    @app.get("/api/events")
    def events(limit: int = 100, message_id: str | None = None):
        if limit < 1 or limit > 500:
            raise HTTPException(422, "limit must be between 1 and 500")
        return get_store().event_list(limit, message_id)


def register_delivery_routes(app: FastAPI, get_store, dispatch, get_max_attempts):
    """Expose the store owner's ACK and retry workflows over HTTP."""
    @app.post("/api/messages/{message_id}/ack")
    def ack_message(message_id: str, req: AckIn):
        ok, reason = get_store().ack(message_id, req.recipient)
        if reason == "unknown_message":
            raise HTTPException(404, reason)
        if not ok:
            raise HTTPException(403, reason)
        return {"message_id": message_id, "status": "ACKED", "result": reason}

    @app.post("/api/messages/{message_id}/retry")
    async def retry_message(message_id: str):
        store = get_store()
        msg = store.get(message_id)
        if not msg:
            raise HTTPException(404, "message not found")
        if msg["status"] == "ACKED":
            return {"message_id": message_id, "status": "ACKED"}
        if msg["attempts"] >= get_max_attempts():
            return {"message_id": message_id, "status": msg["status"], "error": "max_attempts_reached"}
        status = await dispatch(msg)
        store.event("RETRY", message_id, msg["sender"], msg["recipient"], details={"status": status})
        return {"message_id": message_id, "status": status}
