
from pydantic import BaseModel, Field


class AuthRateLimits(BaseModel):
    """Rate-limit knobs for authentication endpoints.

    - ``totp_verify_per_minute`` / ``totp_verify_per_hour``: dual-window
      limits applied to the TOTP verify endpoint. Both must be satisfied;
      the per-minute bucket stops rapid brute-force bursts, the per-hour
      bucket caps sustained hammering.
    - ``trust_proxy_headers``: when True AND the direct peer is this computer
      or a listed ``mcp.trusted_proxy_hosts`` proxy, the rate-limit key is the
      right-most ``X-Forwarded-For`` hop that is not itself a listed proxy;
      otherwise the direct peer ``request.client.host`` is used. Flip to True
      only when terminating TLS behind a reverse proxy (Cloudflare tunnel,
      nginx, ALB).
    """
    totp_verify_per_minute: int = Field(default=5, ge=1)
    totp_verify_per_hour: int = Field(default=20, ge=1)
    trust_proxy_headers: bool = False
