"""A synthetic two-turn conversation goes only to the test server on loopback."""

import json
import sys
import tempfile
import threading
import time
import unittest
from collections import Counter
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "skills/chatgpt-to-codex/scripts")
)
from codex import Client, encode, local_path, rollout, uid
from export import Assets, convert
from test_restore import sample


class Loopback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.recorded.append(payload["input"])
        response = dict(
            id="resp_local",
            object="response",
            created_at=int(time.time()),
            status="in_progress",
            model=payload["model"],
            output=[],
        )
        item = dict(
            type="message",
            role="assistant",
            id="msg_local_reply",
            content=[],
            status="in_progress",
        )
        packets = []

        def emit(typ, **kwargs):
            packets.append(
                "event: "
                + typ
                + "\ndata: "
                + json.dumps(dict(type=typ, sequence_number=len(packets), **kwargs))
                + "\n\n"
            )

        emit("response.created", response=response)
        emit("response.output_item.added", output_index=0, item=item)
        emit(
            "response.output_text.delta",
            item_id=item["id"],
            output_index=0,
            content_index=0,
            delta="LOCAL_REPLY",
        )
        item.update(
            content=[dict(type="output_text", text="LOCAL_REPLY", annotations=[])],
            status="completed",
        )
        emit("response.output_item.done", output_index=0, item=item)
        response.update(
            output=[item],
            status="completed",
            usage=dict(input_tokens=15, output_tokens=1, total_tokens=16),
        )
        emit("response.completed", response=response)
        body = "".join(packets).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Continuation(unittest.TestCase):
    def test_request_and_restart(self):
        with (
            tempfile.TemporaryDirectory() as td,
            ThreadingHTTPServer(("127.0.0.1", 0), Loopback) as api,
            ExitStack() as cleanup,
        ):
            api.recorded = []
            worker = threading.Thread(target=api.serve_forever, daemon=True)
            worker.start()
            # Stop serving before closing the socket (WinError 10038).
            cleanup.callback(worker.join)
            cleanup.callback(api.shutdown)
            home = Path(td).resolve()
            (home / "config.toml").write_text(
                f'model_provider="local"\n[model_providers.local]\nname="local"\nbase_url="http://127.0.0.1:{api.server_port}/v1"\nwire_api="responses"\n'
            )
            rec = convert(
                sample(),
                "demo",
                Assets(type("Blank", (), {"read": lambda s, n, d: d})(), Counter()),
                False,
                Counter(),
            )
            i = uid(rec["start"])
            path = home / local_path(i, rec["start"])
            path.parent.mkdir(parents=True)
            path.write_bytes(
                encode(rollout(rec, i, home, {"model_provider": "local"}, "test"))
            )
            with Client(home) as client:
                r = client.call("thread/resume", threadId=i, modelProvider="local")
                self.assertEqual(r["modelProvider"], "local")
                self.assertEqual(len(r["thread"]["turns"]), 2)
                # Only this test sends a synthetic turn, never the production RPC allowlist.
                client._write(
                    {
                        "id": 1234,
                        "method": "turn/start",
                        "params": {
                            "threadId": i,
                            "input": [
                                {
                                    "type": "text",
                                    "text": "PROBE_NEXT",
                                    "text_elements": [],
                                }
                            ],
                        },
                    }
                )
                self.assertIn("result", client.queue.get(timeout=10))

                for _ in range(150):
                    if '"type":"task_complete"' in path.read_text(
                        encoding="utf-8"
                    ).splitlines()[-1] and "LOCAL_REPLY" in path.read_text(
                        encoding="utf-8"
                    ):
                        break
                    if (
                        sum(
                            json.loads(l)["payload"].get("type") == "task_complete"
                            for l in path.read_text(encoding="utf-8").splitlines()
                        )
                        == 3
                    ):
                        break
                    time.sleep(0.05)
            self.assertEqual(len(api.recorded), 1)
            historical = [
                m
                for m in api.recorded[0]
                if any(q in json.dumps(m) for q in ["Q_ONE", "A_ONE", "Q_TWO", "A_TWO"])
            ]
            self.assertEqual([m["role"] for m in historical], ["user", "assistant"] * 2)
            self.assertFalse(any("id" in m for m in historical))
            self.assertNotIn("do-not-use", json.dumps(api.recorded))
            with Client(home) as client:
                turns = client.call("thread/read", threadId=i, includeTurns=True)[
                    "thread"
                ]["turns"]
                items = [
                    m
                    for turn in turns
                    for m in turn["items"]
                    if m["type"] in ("agentMessage", "userMessage")
                ]
                texts = [
                    m["text"]
                    if m["type"] == "agentMessage"
                    else m["content"][0]["text"]
                    for m in items
                ]
                self.assertEqual(
                    texts,
                    ["Q_ONE", "A_ONE", "Q_TWO", "A_TWO", "PROBE_NEXT", "LOCAL_REPLY"],
                )
                self.assertEqual(len(turns), 3)
