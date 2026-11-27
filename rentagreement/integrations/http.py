"""Provider HTTP client with money-safe retries: non-idempotent calls retry only if never sent."""

from __future__ import annotations

import logging
from typing import Any

import httpx
from tenacity import (
    RetryError,
    Retrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

from rentagreement.errors import ProviderError

log = logging.getLogger(__name__)

_NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


class _RetryableStatus(Exception):
    def __init__(self, response: httpx.Response) -> None:
        self.response = response


class ProviderHttp:
    """HTTP client with a retry policy that is safe for money-moving calls.

    idempotent=True  (GET/status/download): retry transport errors, 429 and 5xx.
    idempotent=False (create stamp/sign request): retry only when the request provably never
    left this machine; anything else surfaces so the supervisor can reconcile instead of
    risking a double charge.
    """

    def __init__(
        self,
        provider: str,
        base_url: str,
        *,
        headers: dict[str, str] | None = None,
        auth: httpx.Auth | tuple[str, str] | None = None,
        timeout_s: float = 30.0,
        attempts: int = 4,
    ) -> None:
        self.provider = provider
        self.attempts = attempts
        self._client = httpx.Client(
            base_url=base_url, headers=headers, auth=auth, timeout=timeout_s, follow_redirects=True
        )

    def request(self, method: str, url: str, *, idempotent: bool, **kwargs: Any) -> httpx.Response:
        def should_retry(exc: BaseException) -> bool:
            if isinstance(exc, _NEVER_SENT):
                return True
            if not idempotent:
                return False
            return isinstance(exc, (httpx.TransportError, _RetryableStatus))

        retrying = Retrying(
            stop=stop_after_attempt(self.attempts),
            wait=wait_exponential_jitter(initial=0.5, max=8),
            retry=retry_if_exception(should_retry),
            reraise=False,
        )
        try:
            for attempt in retrying:
                with attempt:
                    resp = self._client.request(method, url, **kwargs)
                    if resp.status_code == 429 or resp.status_code >= 500:
                        raise _RetryableStatus(resp)
        except RetryError as exc:
            return self._fail(exc.last_attempt.exception(), idempotent)
        except (httpx.HTTPError, _RetryableStatus) as exc:
            return self._fail(exc, idempotent)

        if resp.status_code >= 400:
            raise ProviderError(
                self.provider,
                f"{method} {url} -> HTTP {resp.status_code}: {resp.text[:300]}",
                status_code=resp.status_code,
                retryable=False,
            )
        return resp

    def _fail(self, exc: BaseException | None, idempotent: bool) -> httpx.Response:
        if isinstance(exc, _RetryableStatus):
            status = exc.response.status_code
            raise ProviderError(
                self.provider,
                f"HTTP {status}: {exc.response.text[:300]}",
                status_code=status,
                # A 5xx on a create call may still have been processed; only 429 is provably safe.
                retryable=idempotent or status == 429,
            )
        sent = not isinstance(exc, _NEVER_SENT)
        raise ProviderError(
            self.provider,
            f"transport failure ({'request may have been received' if sent else 'not sent'}): {exc}",
            retryable=not sent,
        )
