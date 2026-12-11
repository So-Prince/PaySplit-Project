from datetime import datetime,timezone
from fastapi import APIRouter,Depends,HTTPException,status
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.user import User
from app.models.verification import IdentityType,LivenessStatus,VerificationRecord,VerificationStatus
from app.providers.dojah_identity import DojahIdentityProvider,DojahProviderError
from app.schemas.verification import HostedVerificationLinkResponse,NigerianIdentityType,VerificationRecordResponse
from app.services.rate_limiting import consume_rate_limit,rate_limit
router=APIRouter(prefix="/verification",tags=["Identity Verification"])
@router.post("/hosted-link",response_model=HostedVerificationLinkResponse,status_code=status.HTTP_201_CREATED)
def create_dojah_link(identity_type:NigerianIdentityType,current_user:User=Depends(get_current_user),db:Session=Depends(get_db),_ip:None=Depends(rate_limit("dojah_kyc_ip",limit=10,window_seconds=3600))):
    if not current_user.is_active or not current_user.is_email_verified: raise HTTPException(403,"An active, email-verified account is required.")
    if current_user.profile_completed_at is None or not all((current_user.first_name,current_user.last_name,current_user.country_code,current_user.phone_number)): raise HTTPException(403,"Complete your profile before KYC.")
    if current_user.country_code.upper()!="NG": raise HTTPException(400,"Nigerian KYC is available only for Nigerian profiles.")
    ok,retry=consume_rate_limit(db,policy="dojah_kyc_user",client_host=f"user:{current_user.id}",limit=3,window_seconds=3600)
    if not ok: raise HTTPException(429,"Too many KYC attempts.",headers={"Retry-After":str(retry)})
    appid=settings.dojah_app_id or "";secret=settings.dojah_secret_key.get_secret_value() if settings.dojah_secret_key else ""
    widget=settings.dojah_bvn_widget_id if identity_type==NigerianIdentityType.BVN else settings.dojah_nin_widget_id
    if not all((appid,secret,widget)): raise HTTPException(503,"Dojah KYC journey is not configured.")
    user=db.scalar(select(User).where(User.id==current_user.id).with_for_update())
    latest=db.scalar(select(VerificationRecord).where(VerificationRecord.user_id==user.id).order_by(VerificationRecord.created_at.desc(),VerificationRecord.id.desc()).limit(1))
    if latest and latest.status==VerificationStatus.APPROVED and latest.liveness_status==LivenessStatus.APPROVED: raise HTTPException(409,"KYC is already approved.")
    if latest and latest.status in {VerificationStatus.IN_PROGRESS,VerificationStatus.PENDING_REVIEW,VerificationStatus.NOT_STARTED}: raise HTTPException(409,"A KYC workflow is already active.")
    if latest and latest.status in {VerificationStatus.ACTION_REQUIRED,VerificationStatus.REJECTED}: latest.status=VerificationStatus.REVERIFICATION_REQUIRED
    record=VerificationRecord(user_id=user.id,country_code="NG",identity_type=IdentityType(identity_type.value),status=VerificationStatus.IN_PROGRESS,provider_name="dojah",provider_status="session_requested",liveness_required=True,liveness_status=LivenessStatus.IN_PROGRESS,submitted_at=datetime.now(timezone.utc))
    db.add(record);db.commit();db.refresh(record)
    correlation=f"paysplit-{user.id}-{record.id}"
    provider=DojahIdentityProvider(app_id=appid,secret_key=secret,base_url=settings.dojah_base_url)
    try: session=provider.initiate_verification(widget_id=widget,identity_type=identity_type.value,first_name=user.first_name or "",last_name=user.last_name or "",customer_reference=correlation)
    except DojahProviderError:
        record.status=VerificationStatus.PENDING_REVIEW;record.provider_status="initiation_unknown";record.failure_reason_code="provider_unavailable";db.commit()
        raise HTTPException(503,"Dojah could not confirm session creation. Contact support before retrying.")
    record.provider_reference=session["reference_id"];record.provider_customer_reference=correlation;record.provider_status="hosted_link_created";db.commit();db.refresh(record)
    return HostedVerificationLinkResponse(verification=VerificationRecordResponse.model_validate(record),verification_url=session["url"],expires_at=None,sandbox=session["sandbox"],message="Continue BVN/NIN verification and selfie/liveness on Dojah.")
