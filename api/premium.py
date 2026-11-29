import logging
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from api.auth.auth import Auth
from classes.access import apply_premium_dates

router = APIRouter(prefix="/premium")

logger = logging.getLogger(__name__)

class ServerUpdate(BaseModel) :
	serverId: int
	premium: datetime


@router.put("/update")
async def update_premium(request: Request, data: list[ServerUpdate]) :
	"""
	The dashboard pushes every premium server here after a purchase, a cancellation and its hourly
	Stripe sync. A lapsed or refunded server arrives with a past date, which ends premium here too.
	"""
	if not await Auth(request).verify() :
		# the error is usually raised in the verify function, but this is just a final catch.
		raise HTTPException(status_code=403)
	changed = await apply_premium_dates({server.serverId : server.premium for server in data})
	logger.info(f"Received {len(data)} premium dates, {len(changed)} changed.")
	return {"message" : "ok", "changed" : len(changed)}

