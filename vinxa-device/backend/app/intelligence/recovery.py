"""Bounded recovery; never trust invalid evidence or log transcript text."""
import asyncio
import json
import logging
import httpx
from pydantic import ValidationError

log = logging.getLogger(__name__)


class OutputTruncated(ValueError):
    pass


class InvalidCitation(ValueError):
    pass


def validation_details(exc):
    if isinstance(exc, OutputTruncated):
        return [{'field': 'response', 'type': 'output_truncated'}]
    if isinstance(exc, InvalidCitation):
        return [{'field': 'evidence', 'type': 'invalid_transcript_citation'}]
    if isinstance(exc, ValidationError):
        return [{'field': '.'.join(str(x) for x in e['loc']), 'type': e['type']} for e in exc.errors(include_input=False, include_context=False, include_url=False)]
    if isinstance(exc, json.JSONDecodeError):
        return [{'field': 'response', 'type': 'invalid_json'}]
    return [{'field': 'evidence_or_response', 'type': 'invalid_value'}]


async def validated_request(engine, client, system, schema, data, validate):
    """One fresh regeneration with validation feedback, no weakening of schema."""
    for attempt in range(2):
        try:
            raw = await engine._request(client, system, schema, data)
            return validate(raw)
        except (ValueError, ValidationError) as exc:
            details = validation_details(exc)
            log.warning('AI output validation failed: %s', details)
            if attempt or isinstance(exc, OutputTruncated): raise
            system += '\nPrevious response failed validation. Generate a fresh complete response from original sources; fix these errors: ' + json.dumps(details) + '. Do not fabricate evidence or omit required fields.'


def retry_delay(response, attempt):
    delay = .5 * (2 ** attempt)
    if response is not None:
        try: delay = max(delay, float(response.headers.get('retry-after', '0')))
        except ValueError: pass
    # If provider asks for a long wait, fail promptly instead of retrying prematurely.
    return delay if delay <= 8 else None


async def post_with_retry(client, url, **kwargs):
    for attempt in range(3):
        response = None
        try:
            response = await client.post(url, **kwargs)
            response.raise_for_status()
            return response
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (429, 500, 502, 503, 504): raise
            if attempt == 2: raise
            delay = retry_delay(response, attempt)
            if delay is None: raise
            log.warning('Transient Groq HTTP %d; retry %d', response.status_code, attempt+1)
        except (httpx.TimeoutException, httpx.NetworkError):
            if attempt == 2: raise
            delay = retry_delay(None, attempt)
            log.warning('Transient Groq connection failure; retry %d', attempt+1)
        await asyncio.sleep(delay)
