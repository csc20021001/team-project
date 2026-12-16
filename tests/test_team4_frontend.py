"""Member 4: the two-client chat, receive ACK flow, ID de-duplication, and trace UI."""

def test_two_role_chat_and_event_tracking_screen_is_served(client):
    page = client.get("/")
    assert page.status_code == 200
    html = page.text
    assert 'data-role="A"' in html and 'data-role="B"' in html
    assert "送出至 B" in html and "送出至 A" in html
    assert 'id="trace"' in html and "queryMessage" in html
    assert 'id="refreshEvents"' in html and "renderStoredEvents" in html
    assert 'id="diagnose"' in html and 'id="inject"' in html


def test_receiver_ack_is_visible_to_sender_and_replay_is_still_acknowledged(client):
    with client.websocket_connect("/ws/B") as receiver, client.websocket_connect("/ws/A") as sender:
        receiver.receive_json()
        sender.receive_json()
        sender.send_json({"type": "send", "recipient": "B", "body": "real A to B"})
        status = sender.receive_json()
        message = receiver.receive_json()
        assert status["status"] == "FORWARDED"
        assert message["type"] == "message" and message["sender"] == "A"
        receiver.send_json({"type": "ack", "message_id": message["message_id"]})
        assert receiver.receive_json()["status"] == "ACKED"
        sender_notice = sender.receive_json()
        assert sender_notice == {"type": "delivery_status", "message_id": message["message_id"], "status": "ACKED"}
        receiver.send_json({"type": "ack", "message_id": message["message_id"]})
        assert receiver.receive_json()["reason"] == "duplicate"


def test_browser_has_one_global_seen_set_and_reacks_duplicate_delivery(client):
    html = client.get("/").text
    assert "const seen = new Set()" in html
    assert "if(!seen.has(messageId))" in html
    assert "Always ACK a replay" in html
    assert "重送不重複顯示" in html
    assert "ws.send(JSON.stringify({type:'ack',message_id:messageId}))" in html


def test_message_id_click_queries_complete_history(client):
    page = client.get("/").text
    assert "link.onclick=()=>queryMessage(messageId)" in page
    assert "fetch(`/api/messages/${encodeURIComponent(messageId)}`)" in page
    assert 'aria-label="A 聊天內容"' in page and 'aria-label="B 聊天內容"' in page


def test_trace_panel_restores_persisted_events_after_page_reload(client):
    sent = client.post("/api/messages", json={"sender": "A", "recipient": "B", "body": "reload trace"}).json()
    event_rows = client.get("/api/events", params={"limit": 50}).json()
    assert any(row["message_id"] == sent["message_id"] and row["type"] == "OFFLINE" for row in event_rows)
    page = client.get("/").text
    assert "refreshEvents().catch" in page
    assert "trace.replaceChildren()" in page
    assert "traceEventIds.has(event.id)" in page


def test_sender_chat_row_tracks_ack_status_by_original_message_id(client):
    page = client.get("/").text
    assert "const deliveryRows = new Map()" in page
    assert "deliveryRows.set(message.message_id,status)" in page
    assert "const status=document.createElement('small')" in page
    assert "狀態：${msg.status}" in page


def test_chat_inputs_support_enter_and_enforce_message_length_limit(client):
    page = client.get("/").text
    assert page.count('maxlength="10000"') == 2
    assert "event.key==='Enter'" in page
    assert "recipient:role==='A'?'B':'A'" in page
