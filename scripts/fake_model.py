# Copyright 2026 HrmVerse LLC
# SPDX-License-Identifier: Apache-2.0
"""A stand-in model server on 127.0.0.1, so a real agent program can run a session with no login.

It records every request, so a test can see what reached the model. Speaks enough of the Anthropic
Messages and OpenAI Responses streaming formats to answer "ok", and asks once for one tool."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Model:
    def __init__(self, want_tool="mcp__yardkeeper__claims"):
        self.requests, self.want_tool = [], want_tool
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, data, status=200):
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _events(self, events):
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.send_header("connection", "close")
                self.end_headers()
                for name, data in events:
                    self.wfile.write(("event: %s\ndata: %s\n\n" % (name, json.dumps(dict(data, type=name)))).encode())
                self.wfile.flush()
                self.close_connection = True

            def do_GET(self):
                self._json({"data": [], "models": []})

            def do_HEAD(self):
                self.send_response(200)
                self.end_headers()

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("content-length") or 0))
                try:
                    body = json.loads(raw or b"{}")
                except (ValueError, UnicodeDecodeError):
                    return self._json({"error": "not JSON"}, 400)
                path = self.path.split("?")[0]
                owner.requests.append({"path": path, "body": body})
                if path.endswith("/count_tokens"):
                    return self._json({"input_tokens": 10})
                if path.endswith("/messages"):
                    return self._messages(body)
                if path.endswith("/responses"):
                    return self._responses(body)
                self._json({})

            def _messages(self, body):
                names = [t.get("name") for t in body.get("tools") or []]
                asked = '"tool_result"' in json.dumps(body.get("messages"))
                if owner.want_tool in names and not asked:
                    block, stop = {"type": "tool_use", "id": "toolu_test1", "name": owner.want_tool, "input": {}}, "tool_use"
                else:
                    block, stop = {"type": "text", "text": "ok"}, "end_turn"
                message = {"id": "msg_test", "type": "message", "role": "assistant", "model": body.get("model", "m"),
                           "content": [], "stop_reason": None, "stop_sequence": None,
                           "usage": {"input_tokens": 1, "output_tokens": 1}}
                if not body.get("stream"):
                    return self._json(dict(message, content=[block], stop_reason=stop))
                if block["type"] == "text":
                    start, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": block["text"]}
                else:
                    start, delta = dict(block, input={}), {"type": "input_json_delta", "partial_json": "{}"}
                self._events([
                    ("message_start", {"message": message}),
                    ("content_block_start", {"index": 0, "content_block": start}),
                    ("content_block_delta", {"index": 0, "delta": delta}),
                    ("content_block_stop", {"index": 0}),
                    ("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None},
                                       "usage": {"output_tokens": 1}}),
                    ("message_stop", {})])

            def _responses(self, body):
                item = {"type": "message", "role": "assistant", "id": "msg_test", "status": "completed",
                        "content": [{"type": "output_text", "text": "ok", "annotations": []}]}
                usage = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2,
                         "input_tokens_details": {"cached_tokens": 0},
                         "output_tokens_details": {"reasoning_tokens": 0}}
                response = {"id": "resp_test", "object": "response", "status": "completed",
                            "output": [item], "usage": usage}
                self._events([
                    ("response.created", {"response": dict(response, status="in_progress", output=[])}),
                    ("response.output_item.added", {"output_index": 0, "item": dict(item, content=[])}),
                    ("response.output_item.done", {"output_index": 0, "item": item}),
                    ("response.completed", {"response": response})])

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def sent(self):
        return json.dumps([r["body"] for r in self.requests], ensure_ascii=False)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
