import re

from app.models.ai_capacity import FreeAllowance, ManualOnlyAllowance

MANUAL_ONLY_ENDPOINTS = {
    "aionlabs": "https://api.aionlabs.ai/v1/",
    "kilo": "https://ai-gateway.kilo.ai/api/v1/",
    "typhoon": "https://api.opentyphoon.ai/v1/",
    "cohere": "https://api.cohere.ai/compatibility/v1/",
    "aihubmix": "https://aihubmix.com/v1/",
    "sambanova": "https://api.sambanova.ai/v1/",
}


def compatible_endpoint(grant: FreeAllowance) -> str:
    endpoints = {
        "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "groq": "https://api.groq.com/openai/v1/",
        "openrouter": "https://openrouter.ai/api/v1/",
    }
    if isinstance(grant, ManualOnlyAllowance):
        return MANUAL_ONLY_ENDPOINTS[grant.integration]
    if grant.integration == "cloudflare":
        if not re.fullmatch(r"[a-fA-F0-9]{32}", grant.account_id):
            raise ValueError("Cloudflare requires the verified account identifier")
        return f"https://api.cloudflare.com/client/v4/accounts/{grant.account_id}/ai/v1/"
    if grant.integration not in endpoints:
        raise ValueError("integration does not support chat completions")
    return endpoints[grant.integration]
