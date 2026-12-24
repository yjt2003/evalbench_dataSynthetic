"""Use the existing ADK tool loop with the official DeepSeek Flash endpoint."""
import os
from contextlib import asynccontextmanager

from .planning import StopPlanning


@asynccontextmanager
async def flash_planner(limits):
    if os.environ.get("RETRIEVAL_OFFLINE") == "1":
        raise StopPlanning("OFFLINE")
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        raise StopPlanning("AUTH")

    import openai
    from google.adk.integrations.openai import OpenAILlm

    # The SDK switched HTTP libraries in v3. Do not reuse another provider's
    # base URL, retries or redirect settings with this credential.
    if openai.__version__.startswith("2."):
        import httpx
    else:
        import httpx2 as httpx

    class FlashClient(openai.AsyncOpenAI):
        async def post(self, path, *, body=None, **kwargs):
            if path != "/chat/completions":
                raise StopPlanning("PROVIDER")
            # ADK replays tool calls without private reasoning fields.
            payload = {**body, "thinking": {"type": "disabled"}}
            return await super().post(path, body=payload, **kwargs)

    async with httpx.AsyncClient(follow_redirects=False, trust_env=False) as transport:
        async with FlashClient(api_key=key, base_url="https://api.deepseek.com",
                               http_client=transport, max_retries=0,
                               timeout=limits.timeout_seconds) as client:
            yield OpenAILlm(model=limits.model, client=client, max_tokens=limits.max_output_tokens)
