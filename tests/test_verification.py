from app.api.v1.endpoints.dojah_webhooks import verify_dojah_signature
from app.models.user import User
from app.models.verification import VerificationRecord,VerificationStatus
from app.core.security import create_access_token,hash_password
from tests.conftest import TestingSessionLocal
import hashlib,hmac,httpx,json,pytest
from app.providers.dojah_identity import DojahIdentityProvider

def test_dojah_hmac_raw_body():
    raw=b'{"reference_id":"DJ-1"}';secret="hook";sig=hmac.new(secret.encode(),raw,hashlib.sha256).hexdigest()
    assert verify_dojah_signature(raw,sig,secret)
    assert not verify_dojah_signature(raw+b" ",sig,secret)

def test_dojah_bvn_sandbox_request_uses_raw_authorization():
    seen={}
    def handler(req):
        seen["auth"]=req.headers["Authorization"];seen["app"]=req.headers["AppId"];seen["payload"]=json.loads(req.content)
        return httpx.Response(200,json={"entity":{"ucode":"DJ123","reference_id":"DJ-REF-123456"}})
    p=DojahIdentityProvider(app_id="app",secret_key="secret",client=httpx.Client(transport=httpx.MockTransport(handler)))
    result=p.initiate_verification(widget_id="bvn-widget",identity_type="bvn",first_name="Ada",last_name="Okafor",customer_reference="paysplit-1-2")
    assert seen["auth"]=="secret" and seen["app"]=="app"
    assert seen["payload"]["type"]=="bvn_with_selfie" and result["sandbox"]

def test_dojah_nin_live_host():
    def handler(req):
        assert req.url.host=="api.dojah.io";return httpx.Response(200,json={"entity":{"ucode":"LIVE","reference_id":"DJ-LIVE-123456"}})
    p=DojahIdentityProvider(app_id="app",secret_key="secret",base_url="https://api.dojah.io",client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert not p.initiate_verification(widget_id="nin-widget",identity_type="nin",first_name="A",last_name="B",customer_reference="paysplit-1-3")["sandbox"]

def test_verification_status_user_scope(client):
    db=TestingSessionLocal()
    try:
        user=User(first_name="Ada",last_name="Okafor",email="dojah-status@example.com",password_hash=hash_password("StrongPassword123!"),is_email_verified=True,is_active=True)
        db.add(user);db.commit();db.refresh(user)
        db.add(VerificationRecord(user_id=user.id,country_code="NG",identity_type="bvn",status=VerificationStatus.IN_PROGRESS,provider_name="dojah",provider_status="hosted_link_created",liveness_required=True))
        db.commit();token=create_access_token(user.id)
    finally:db.close()
    r=client.get("/api/v1/verification/me",headers={"Authorization":f"Bearer {token}"})
    assert r.status_code==200 and r.json()["verification"]["provider_name"]=="dojah"
