"""Client accounts and the intentionally limited client media portal."""
from __future__ import annotations
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import Supervisor, audit, decode_token, hash_password, verify_password, _make_token
from app.config import settings
from app.db import get_db
from app.models import Client, Device
from app.schemas import ClientCreate, ClientFeedOut, ClientLogin, ClientOut, ClientRegisterOut, ClientToken, RecordingOut

router=APIRouter(tags=["clients"])
DB=Annotated[AsyncSession,Depends(get_db)]
client_scheme=OAuth2PasswordBearer(tokenUrl="/api/v1/client-auth/login")
RECORDINGS=Path("/recordings")

def password() -> str:
    return secrets.token_urlsafe(12)

async def current_client(token: Annotated[str, Depends(client_scheme)], db: DB) -> Client:
    claims=decode_token(token)
    if claims.get("role") != "client": raise HTTPException(status_code=403, detail="client token required")
    client=await db.get(Client, claims["sub"])
    if client is None or client.status != "active": raise HTTPException(status_code=401, detail="client inactive")
    return client

ClientCurrent=Annotated[Client,Depends(current_client)]

def recording_files() -> list[Path]:
    if not RECORDINGS.exists():
        return []
    return sorted(RECORDINGS.rglob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)

def recording_target(recording: str) -> Path:
    target = (RECORDINGS / recording).resolve()
    if not str(target).startswith(str(RECORDINGS.resolve())) or not target.is_file():
        raise HTTPException(status_code=404, detail="recording not found")
    return target

def recording_list(prefix: str) -> list[RecordingOut]:
    return [
        RecordingOut(id=str(p.relative_to(RECORDINGS)), camera_id=p.parent.name, name=p.name,
                     created_at=datetime.fromtimestamp(p.stat().st_mtime, timezone.utc),
                     url=f"/api/v1/{prefix}/{p.relative_to(RECORDINGS).as_posix()}", size_bytes=p.stat().st_size)
        for p in recording_files()[:100]
    ]

@router.get("/clients",response_model=list[ClientOut])
async def list_clients(_: Supervisor, db: DB): return list(await db.scalars(select(Client).order_by(desc(Client.created_at))))

@router.post("/clients",response_model=ClientRegisterOut,status_code=status.HTTP_201_CREATED)
async def register_client(body:ClientCreate,user:Supervisor,request:Request,db:DB):
    initial=password()
    client=Client(organization=body.organization.strip(),contact_name=body.contact_name.strip(),email=str(body.email).lower(),phone=body.phone.strip() if body.phone else None,password_hash=hash_password(initial))
    db.add(client)
    try: await db.flush()
    except IntegrityError as exc:
        await db.rollback(); raise HTTPException(status_code=409,detail="a client with this email already exists") from exc
    await audit(db,user,"client.register",object_type="client",object_id=str(client.id),request=request)
    return ClientRegisterOut(id=client.id,organization=client.organization,contact_name=client.contact_name,email=client.email,phone=client.phone,status=client.status,last_login_at=client.last_login_at,created_at=client.created_at,initial_password=initial)

@router.post("/client-auth/login",response_model=ClientToken)
async def client_login(body:ClientLogin,db:DB):
    client=await db.scalar(select(Client).where(Client.email==str(body.email).lower()))
    if client is None or client.status != "active" or not verify_password(body.password,client.password_hash): raise HTTPException(status_code=401,detail="incorrect client email or password")
    client.last_login_at=datetime.now(timezone.utc)
    return ClientToken(access_token=_make_token(str(client.id),"client",timedelta(minutes=settings.access_token_ttl_minutes),"access"),expires_in=settings.access_token_ttl_minutes*60)

@router.get("/client/feeds",response_model=list[ClientFeedOut])
async def client_feeds(_:ClientCurrent,db:DB):
    cameras=list(await db.scalars(select(Device).where(Device.kind=="camera").order_by(Device.id)))
    return [ClientFeedOut(id=c.id,name=c.name,zone_id=c.zone_id,state=c.state,mjpeg=(c.config or {}).get("mjpeg"),snapshot=(c.config or {}).get("snapshot")) for c in cameras]

@router.get("/client/recordings",response_model=list[RecordingOut])
async def recordings(_:ClientCurrent):
    return recording_list("client/recordings")

@router.get("/client/recordings/{recording:path}")
async def recording(recording:str,_:ClientCurrent):
    target=recording_target(recording)
    return FileResponse(target,media_type="video/mp4",filename=target.name)

@router.get("/recordings",response_model=list[RecordingOut])
async def operator_recordings(_: Supervisor):
    """Alarm clips stored on this site's local NETRA Review volume."""
    return recording_list("recordings")

@router.get("/recordings/{recording:path}")
async def operator_recording(recording: str, _: Supervisor):
    return FileResponse(recording_target(recording), media_type="video/mp4")