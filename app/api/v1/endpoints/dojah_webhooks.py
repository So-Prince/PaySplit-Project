import hashlib,hmac,json
from datetime import datetime,timezone
from fastapi import APIRouter,Depends,Header,HTTPException,Request
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.database import get_db
from app.models.verification import LivenessStatus,VerificationRecord,VerificationStatus
router=APIRouter(prefix="/webhooks/dojah",tags=["Dojah KYC Webhooks"])
def verify_dojah_signature(raw,received,secret):
    if not received or not secret:return False
    return hmac.compare_digest(hmac.new(secret.encode(),raw,hashlib.sha256).hexdigest(),received)
def step_ok(data,name):
    item=data.get(name);return isinstance(item,dict) and item.get("status") is True
@router.post("",status_code=200)
async def receive_dojah_webhook(request:Request,x_dojah_signature:str|None=Header(default=None,alias="x-dojah-signature"),db:Session=Depends(get_db)):
    raw=await request.body();secret=settings.dojah_webhook_secret.get_secret_value() if settings.dojah_webhook_secret else ""
    if not verify_dojah_signature(raw,x_dojah_signature,secret):raise HTTPException(401,"Invalid Dojah webhook signature.")
    try:event=json.loads(raw)
    except (UnicodeDecodeError,json.JSONDecodeError):raise HTTPException(400,"Invalid webhook payload.")
    if not isinstance(event,dict):raise HTTPException(400,"Invalid webhook payload.")
    ref=event.get("reference_id");state=event.get("verification_status")
    if not isinstance(ref,str) or not ref or not isinstance(state,str):raise HTTPException(400,"Incomplete Dojah event.")
    rec=db.scalar(select(VerificationRecord).where(VerificationRecord.provider_name=="dojah",VerificationRecord.provider_reference==ref).with_for_update())
    if rec is None:raise HTTPException(404,"KYC session not found.")
    meta=event.get("metadata");widget=settings.dojah_bvn_widget_id if rec.identity_type.value=="bvn" else settings.dojah_nin_widget_id
    if not isinstance(meta,dict) or meta.get("customer_id")!=rec.provider_customer_reference:raise HTTPException(409,"KYC correlation mismatch.")
    if event.get("widget_id")!=widget or str(event.get("id_type") or "").lower()!=rec.identity_type.value:raise HTTPException(409,"KYC widget or identity type mismatch.")
    digest=hashlib.sha256(raw).hexdigest()
    if rec.provider_event_id==digest:return {"accepted":True,"duplicate":True}
    if rec.status in {VerificationStatus.APPROVED,VerificationStatus.REJECTED}:return {"accepted":True,"already_final":True}
    data=event.get("data") if isinstance(event.get("data"),dict) else {}
    rec.provider_event_id=digest;rec.provider_status=state[:100];rec.decision_at=datetime.now(timezone.utc)
    if state=="Ongoing":rec.status=VerificationStatus.IN_PROGRESS;rec.liveness_status=LivenessStatus.IN_PROGRESS
    elif state=="Pending":rec.status=VerificationStatus.PENDING_REVIEW;rec.liveness_status=LivenessStatus.PENDING_REVIEW
    elif state=="Abandoned":rec.status=VerificationStatus.ACTION_REQUIRED;rec.liveness_status=LivenessStatus.ACTION_REQUIRED;rec.failure_reason_code="verification_abandoned"
    elif state=="Failed":rec.status=VerificationStatus.REJECTED;rec.liveness_status=LivenessStatus.REJECTED;rec.failure_reason_code="provider_verification_failed"
    elif state=="Completed":
        gov=data.get("government_data");govdata=gov.get("data") if isinstance(gov,dict) else None
        identity=govdata.get(rec.identity_type.value) if isinstance(govdata,dict) else None
        gov_ok=step_ok(data,"government_data") and isinstance(identity,dict) and isinstance(identity.get("entity"),dict)
        selfie_ok=step_ok(data,"selfie")
        if event.get("status") is True and gov_ok and selfie_ok:rec.status=VerificationStatus.APPROVED;rec.liveness_status=LivenessStatus.APPROVED;rec.failure_reason_code=None
        elif not selfie_ok and data.get("selfie") is not None:rec.status=VerificationStatus.REJECTED;rec.liveness_status=LivenessStatus.REJECTED;rec.failure_reason_code="liveness_failed"
        else:rec.status=VerificationStatus.PENDING_REVIEW;rec.liveness_status=LivenessStatus.PENDING_REVIEW;rec.failure_reason_code="incomplete_provider_evidence"
    else:rec.status=VerificationStatus.PENDING_REVIEW;rec.liveness_status=LivenessStatus.PENDING_REVIEW;rec.failure_reason_code="unmapped_provider_status"
    db.commit();return {"accepted":True,"duplicate":False}
