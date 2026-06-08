"""
main.py – FastAPI entry point (fixed imports)
"""
from __future__ import annotations
import os, sys, uuid

# Ensure project root is on path so `backend.*` imports work
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from dotenv import load_dotenv

load_dotenv()

from backend.agent import start_session, chat_turn, get_session_stage

app = FastAPI(title="ShopBot", version="2.0.0")

app.mount("/static", StaticFiles(directory="frontend/static"), name="static")
templates = Jinja2Templates(directory="templates")


class StartRequest(BaseModel):
    email: str

class ChatRequest(BaseModel):
    session_id: str
    message: str


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})


@app.post("/api/start")
async def api_start(body: StartRequest):
    email = body.email.strip().lower()
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Invalid email address.")
    session_id = str(uuid.uuid4())
    try:
        bot_reply = await start_session(session_id, email)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    return JSONResponse({"session_id": session_id, "message": bot_reply, "stage": get_session_stage(session_id)})


@app.post("/api/chat")
async def api_chat(body: ChatRequest):
    if not body.session_id or not body.message.strip():
        raise HTTPException(status_code=400, detail="session_id and message are required.")
    try:
        bot_reply = await chat_turn(body.session_id, body.message.strip())
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    return JSONResponse({"message": bot_reply, "stage": get_session_stage(body.session_id)})


@app.get("/health")
async def health():
    """Quick config check endpoint."""
    from backend.shopify_service import check_config
    shopify_ok = check_config()
    groq_key   = os.getenv("GROQ_API_KEY","")
    return {
        "status": "ok",
        "shopify": "configured" if not shopify_ok else f"ERROR: {shopify_ok}",
        "groq":    "configured" if groq_key and "xxxx" not in groq_key else "ERROR: GROQ_API_KEY not set",
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host=os.getenv("APP_HOST", "0.0.0.0"),
        port=int(os.getenv("APP_PORT", 8000)),
        reload=os.getenv("DEBUG", "true").lower() == "true",
    )
