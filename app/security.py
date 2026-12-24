import secrets

from fastapi import HTTPException, Request

from app.config import RVM_API_KEY

_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}

PUBLIC_TUNNEL_ENDPOINTS = {
    ("POST", "/upload"),
    ("GET", "/api/esp/command"),
}


def is_proxied_request(request: Request) -> bool:
    return bool(
        request.headers.get("cf-connecting-ip")
        or request.headers.get("cf-ray")
        or request.headers.get("x-forwarded-for")
    )


def _is_direct_local_manual(request: Request) -> bool:
    scan_source = (request.headers.get("x-scan-source") or "").strip().lower()
    if scan_source != "manual":
        return False
    if is_proxied_request(request):
        return False
    client_host = request.client.host if request.client and request.client.host else ""
    return client_host in _LOOPBACK_HOSTS


def enforce_api_key() -> None:
    if not RVM_API_KEY:
        raise RuntimeError(
            "RVM_API_KEY wajib diisi di .env! Generate dengan: "
            "python -c \"import secrets; print('rvm_' + secrets.token_urlsafe(32))\""
        )


def verify_api_key(request: Request, *, allow_local_manual: bool = False) -> None:
    if allow_local_manual and _is_direct_local_manual(request):
        return
    if not RVM_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="RVM_API_KEY belum dikonfigurasi di server.",
        )

    provided = (request.headers.get("x-api-key") or "").strip()
    if not provided or not secrets.compare_digest(provided, RVM_API_KEY):
        raise HTTPException(
            status_code=401,
            detail="API key tidak valid atau belum dikirim (header X-API-Key).",
        )
