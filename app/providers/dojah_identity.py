"""Dojah EasyOnboard API adapter; never logs or stores identity payloads."""
from urllib.parse import quote
import httpx
class DojahProviderError(RuntimeError): pass
class DojahIdentityProvider:
    HOSTS={"https://sandbox.dojah.io","https://api.dojah.io"}
    def __init__(self,*,app_id,secret_key,base_url="https://sandbox.dojah.io",client=None,timeout_seconds=25):
        if not app_id or not secret_key: raise ValueError("Dojah App ID and secret are required.")
        if base_url.rstrip("/") not in self.HOSTS: raise ValueError("Unsupported Dojah API host.")
        self.app_id,self.secret_key,self.base_url=app_id,secret_key,base_url.rstrip("/")
        self.client,self.timeout_seconds=client,timeout_seconds
    def initiate_verification(self,*,widget_id,identity_type,first_name,last_name,customer_reference):
        kind=identity_type.lower()
        if kind not in {"bvn","nin"} or not widget_id or len(customer_reference)<10: raise ValueError("Invalid Dojah KYC session configuration.")
        try:
            request=self.client.request if self.client else httpx.request
            response=request("POST",self.base_url+"/api/v1/kyc/verification/initiate",headers={"Authorization":self.secret_key,"AppId":self.app_id,"Content-Type":"application/json"},json={"widget_id":widget_id,"type":kind+"_with_selfie","first_name":first_name,"last_name":last_name,"metadata":{"customer_id":customer_reference}},timeout=self.timeout_seconds)
            response.raise_for_status(); body=response.json()
        except (httpx.HTTPError,ValueError) as exc: raise DojahProviderError("Dojah KYC is temporarily unavailable.") from exc
        entity=body.get("entity") if isinstance(body,dict) else None
        if not isinstance(entity,dict) or not entity.get("ucode") or not entity.get("reference_id") or entity.get("existing_verification") is True: raise DojahProviderError("Dojah returned an invalid or existing session.")
        ucode=quote(str(entity["ucode"]),safe="")
        return {"reference_id":str(entity["reference_id"])[:255],"url":"https://identity.dojah.io/verify/"+ucode,"sandbox":self.base_url=="https://sandbox.dojah.io"}
