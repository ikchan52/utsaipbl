from fastapi import APIRouter, Request

from app.config import CFTUNNEL_BASE_URL, SERVER_PORT
from app.services.network import detect_network_info

router = APIRouter()


@router.get("/api/network")
async def get_network_info(request: Request):
    return detect_network_info(
        port=SERVER_PORT,
        browser_host=request.url.hostname,
        cftunnel_base_url=CFTUNNEL_BASE_URL,
    )
