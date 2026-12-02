"""
Run the app locally with a fake Claude, so the widget can be tried without an API key.

    python scripts/dev_fake.py        # then open http://localhost:8080/widget/demo

Every reply is the canned text below, streamed word by word. Nothing leaves
your computer. For development only.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("ANTHROPIC_API_KEY", "fake-key-not-used")
os.environ.setdefault("APP_ENV", "development")

import uvicorn

from app.services import llm_service
from tests.fakes import FakeClient

REPLY = (
    "Hi! I'm a fake AI assistant, so this answer is canned. "
    "If you can read this, the widget, the chat endpoint and streaming all work."
)
WORDS = [w + " " for w in REPLY.split()]

llm_service.get_client = lambda tenant=None, candidate=0: FakeClient(REPLY, chunks=WORDS)

from app.main import app  # noqa: E402  (imported after the patch on purpose)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8080")))
