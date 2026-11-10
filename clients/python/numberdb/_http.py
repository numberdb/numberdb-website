"""Talking to numberdb.org.

Configuration lives on a ``Client`` rather than in module globals: globals are
not thread-safe, cannot be varied between two servers in one process, and make
tests order-dependent. The module-level functions in ``__init__`` keep the
one-liner case easy by delegating to a default client.

The opener is injectable for the same reason -- it lets the package be tested
without a network or a server, which is why these tests run anywhere.
"""

import http.client
import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional

from ._errors import (ConflictError, NumberDBError, RateLimitError, TooBigError,
                      TransportError, UnauthorizedError)

__all__ = ['Client', 'DEFAULT_BASE_URL', 'DEFAULT_TIMEOUT']

DEFAULT_BASE_URL = 'https://numberdb.org/'
DEFAULT_TIMEOUT = 30

#: Sent so the server can tell versions apart in its logs, and so a future
#: change of wire format can be negotiated rather than guessed at.
API_VERSION = '1'


class Client:
    """A configured connection to a NumberDB server.

    ``api_key`` raises the rate limit. Left unset it is looked for in
    ``$NUMBERDB_API_KEY``, then a ``.env`` beside the script, then
    ``~/.config/numberdb/env`` -- see `numberdb._key`. So
    a key need not be written into a worksheet -- a shared notebook should not
    carry its author's credentials.

    ``base_url`` defaults to ``$NUMBERDB_URL`` and then to numberdb.org, which
    is what lets the package be pointed at a development server.
    """

    def __init__(self, api_key: Optional[str] = None,
                 base_url: Optional[str] = None,
                 timeout: Optional[float] = None,
                 opener: Optional[Callable] = None,
                 as_sage: bool = False) -> None:
        self._api_key = api_key
        self._base_url = base_url
        self._timeout = timeout
        self._opener = opener
        #One connection, reused. Setting up TLS costs about 0.28s from Europe
        #to the server, against 0.16s for an answered request, so a script
        #doing a hundred lookups spent most of its time shaking hands. Held
        #here because the Client is the unit of configuration and therefore the
        #natural thing to own a socket.
        self._connection = None  # type: Optional[http.client.HTTPConnection]
        self._lock = threading.Lock()
        #Which flavour of value results carry. Configuration, so it lives here
        #rather than as a parameter on every search function -- numberdb.sage
        #sets it once and the eleven signatures stay about numbers.
        self.as_sage = as_sage

    def for_sage(self) -> 'Client':
        """The same connection, returning Sage objects."""
        if self.as_sage:
            return self
        twin = Client(self._api_key, self._base_url, self._timeout,
                      self._opener, as_sage=True)
        #Its own connection: two clients sharing one socket would interleave.
        return twin

    @property
    def base_url(self) -> str:
        """Always ending in a slash, which is not cosmetic.

        urljoin treats a final segment without a trailing slash as a file to be
        replaced, so a base of 'https://example.org/numberdb' would send
        requests to 'https://example.org/api/search' -- the path prefix
        silently dropped, and quite possibly a different application answering.
        Anyone hosting NumberDB under a sub-path behind a proxy would hit this,
        and would see a 404 rather than anything pointing at the cause.
        """
        configured = self._base_url or os.environ.get('NUMBERDB_URL',
                                                      DEFAULT_BASE_URL)
        return configured if configured.endswith('/') else configured + '/'

    @property
    def api_key(self) -> Optional[str]:
        #Looked up at each use rather than at construction, so a key set after
        #a client was made is still found -- which is what happens in a
        #notebook, where the client is built by the first search.
        from ._key import api_key as find_key

        return find_key(self._api_key) or None

    @property
    def timeout(self) -> float:
        return self._timeout if self._timeout is not None else DEFAULT_TIMEOUT

    def __repr__(self):
        return 'Client(base_url=%r, api_key=%s)' % (
            self.base_url, 'set' if self.api_key else None)

    def close(self) -> None:
        """Release the connection. Reopened on the next request."""
        with self._lock:
            if self._connection is not None:
                try:
                    self._connection.close()
                finally:
                    self._connection = None

    def __enter__(self) -> 'Client':
        return self

    def __exit__(self, *exception: Any) -> None:
        self.close()

    def _send(self, url: str, headers: Dict[str, str]) -> bytes:
        """Fetch ``url``, reusing the connection when there is one.

        Retried once on a dropped connection. A server or a proxy may close an
        idle keep-alive connection at any time, and the client finds out by
        trying to use it -- so a stale socket must cost a reconnection, not an
        error the caller has to understand.
        """
        parts = urllib.parse.urlsplit(url)
        for attempt in (1, 2):
            with self._lock:
                connection = self._connection
                if connection is None:
                    opener = (http.client.HTTPSConnection
                              if parts.scheme == 'https'
                              else http.client.HTTPConnection)
                    connection = opener(parts.netloc, timeout=self.timeout)
                    self._connection = connection
                try:
                    target = parts.path or '/'
                    if parts.query:
                        target = '%s?%s' % (target, parts.query)
                    connection.request('GET', target, headers=headers)
                    response = connection.getresponse()
                    body = response.read()
                except (http.client.HTTPException, OSError) as error:
                    self._connection = None
                    try:
                        connection.close()
                    except Exception:
                        pass
                    if attempt == 2:
                        raise TransportError('could not reach %s: %s'
                                             % (url, error))
                    continue
            if response.status >= 400:
                raise self._from_status(urllib.error.HTTPError(
                    url, response.status, response.reason,
                    response.headers, None))
            return body
        raise TransportError('could not reach %s' % (url,))

    def request(self, path: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        """GET ``path`` with ``parameters``, returning parsed JSON."""
        url = urllib.parse.urljoin(self.base_url, path)
        query = urllib.parse.urlencode(
            {k: v for k, v in parameters.items() if v is not None})
        headers = {'Accept': 'application/json',
                   'User-Agent': _user_agent(),
                   'X-NumberDB-API-Version': API_VERSION}
        key = self.api_key
        if key:
            headers['Authorization'] = 'Bearer %s' % (key,)

        if self._opener is not None:
            #An injected opener is the test seam, and connectionless.
            http_request = urllib.request.Request('%s?%s' % (url, query),
                                                  headers=headers)
            try:
                with self._opener(http_request,
                                  timeout=self.timeout) as response:
                    body = response.read()
            except urllib.error.HTTPError as error:
                raise self._from_status(error)
            except urllib.error.URLError as error:
                raise TransportError('could not reach %s: %s'
                                     % (url, error.reason))
        else:
            body = self._send('%s?%s' % (url, query), headers)

        try:
            payload = json.loads(body.decode('utf8'))
        except (UnicodeDecodeError, ValueError):
            raise TransportError('%s did not return JSON' % (url,))
        if not isinstance(payload, dict):
            raise TransportError('%s returned %s, expected an object'
                                 % (url, type(payload).__name__))
        #Both API endpoints report failure this way rather than by status.
        if 'error' in payload:
            raise NumberDBError(str(payload['error']))
        return payload

    def submit(self, path: str, document: str,
               headers: Optional[Dict[str, str]] = None,
               method: str = 'POST') -> Dict[str, Any]:
        """Send ``document`` to ``path``, returning parsed JSON.

        Writing needs a key, so this refuses before reaching the network when
        there is none: a script that has forgotten its key should be told that,
        not handed a 401 it has to interpret.

        Content POSTs and PUTs require explicit ``X-Engine`` and ``X-Model``
        declarations, supplied by ``NUMBERDB_ENGINE`` / ``NUMBERDB_MODEL``
        or by ``headers``. Both must be ``none`` for a non-AI upload. Caller
        headers override environment headers case-insensitively; missing or
        conflicting declarations fail before a request is sent.

        Errors here arrive as HTTP status rather than as an ``error`` field, so
        the body is read on failure too -- the server explains what was wrong
        with the document, and losing that in favour of "HTTP 413" would make
        every refusal a guessing game.
        """
        key = self.api_key
        if not key:
            raise UnauthorizedError(
                'writing needs an API key; set NUMBERDB_API_KEY or pass '
                'api_key= to Client')

        url = urllib.parse.urljoin(self.base_url, path)
        body = document.encode('utf8')
        sending = {'Accept': 'application/json',
                   'Content-Type': 'application/yaml; charset=utf-8',
                   'User-Agent': _user_agent(),
                   'X-NumberDB-API-Version': API_VERSION,
                   'Authorization': 'Bearer %s' % (key,)}
        method = method.upper()
        content_write = _is_content_write(url, method)
        if content_write:
            from ._generate import _assisted_by
            from ._write import provenance_headers

            producer = 'numberdb-python'
            assistance = _assisted_by()
            if assistance:
                producer += ', assisted by %s' % (assistance,)
            sending.update({'X-Produced-By': producer[:100],
                            'X-NumberDB-Client': _user_agent()})
            sending.update(provenance_headers())
        sending = {name.lower(): value for name, value in sending.items()}
        sending.update({name.lower(): value
                        for name, value in (headers or {}).items()})
        if content_write:
            _validate_provenance(sending)

        request = urllib.request.Request(url, data=body, headers=sending,
                                         method=method)
        opener = self._opener or urllib.request.urlopen
        try:
            with opener(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            raw = b''
            try:
                raw = error.read()
            except Exception:
                pass
            raise self._refusal(error, raw)
        except urllib.error.URLError as error:
            raise TransportError('could not reach %s: %s' % (url, error.reason))

        try:
            payload = json.loads(raw.decode('utf8'))
        except (UnicodeDecodeError, ValueError):
            raise TransportError('%s did not return JSON' % (url,))
        if isinstance(payload, dict) and 'error' in payload:
            raise NumberDBError(str(payload['error']))
        return payload

    def _refusal(self, error, raw):
        """Turn a failed write into an exception that says what to fix."""
        detail = ''
        try:
            payload = json.loads(raw.decode('utf8'))
            if isinstance(payload, dict):
                detail = str(payload.get('error') or '')
                extra = payload.get('detail')
                if isinstance(extra, list):
                    detail = '%s %s' % (detail, '; '.join(str(x) for x in extra))
                elif extra:
                    detail = '%s %s' % (detail, extra)
        except Exception:
            pass
        detail = detail.strip()

        if error.code in (401, 403):
            return UnauthorizedError(detail or 'the server refused the API key')
        if error.code == 409:
            return ConflictError(detail or 'the table changed while you were writing')
        if error.code == 413:
            return TooBigError(detail or 'the table is over a size limit')
        if error.code == 429:
            return self._from_status(error)
        return NumberDBError(detail or ('HTTP %d from %s'
                                        % (error.code, error.url)))

    def _from_status(self, error):
        if error.code == 429:
            retry_after = error.headers.get('Retry-After')
            try:
                retry_after = int(retry_after)
            except (TypeError, ValueError):
                retry_after = None
            detail = ('too many requests'
                      if retry_after is None
                      else 'too many requests; retry in %ds' % (retry_after,))
            if not self.api_key:
                detail += ('. Anonymous use is limited -- an API key raises '
                           'the limit: https://numberdb.org/help#section-api')
            return RateLimitError(detail, retry_after)
        if error.code in (401, 403):
            return UnauthorizedError('the server rejected the API key (HTTP %d)'
                                % (error.code,))
        return TransportError('HTTP %d from %s' % (error.code, error.url))


def _is_content_write(url: str, method: str) -> bool:
    path = urllib.parse.unquote(urllib.parse.urlsplit(url).path).rstrip('/')
    return method in ('POST', 'PUT') and re.search(
        r'(?:^|/)api/(?:tables|table/[Tt]?[0-9]+(?:/entries|/file/.+)?)$',
        path) is not None


_PROVENANCE_HELP = (
    'Set both NUMBERDB_ENGINE and NUMBERDB_MODEL to the actual AI engine and '
    'model, or pass X-Engine and X-Model in Client.submit(headers=...). '
    'For an explicitly non-AI upload, set both to "none". '
    'Absence and placeholders are not a non-AI declaration.')

_PROVENANCE_PLACEHOLDERS = frozenset({
    '', 'unknown', 'unknown engine', 'unknown model', 'not known',
    'not recorded', 'unrecorded', 'not specified', 'unspecified',
    'not provided', 'not supplied', 'not available', 'not applicable',
    'not set', 'unset', 'undefined', 'null', 'nil', 'na', 'n a',
    'tbd', 'todo', 'placeholder', 'engine', 'model', 'your engine',
    'your model', 'your engine name', 'your model name', 'your model id',
    'human', 'manual', 'no ai', 'non ai',
})


def _validate_provenance(headers: Dict[str, str]) -> None:
    """Validate the final, case-normalised headers, without inferring identity."""
    from ._generate import _assisted_by

    for name in ('X-Engine', 'X-Model'):
        value = headers.get(name.lower())
        if not isinstance(value, str):
            raise NumberDBError('%s is missing or invalid. %s'
                                % (name, _PROVENANCE_HELP))
        value = value.strip()
        normalised = re.sub(r'[\W_]+', ' ', value.casefold()).strip()
        if (len(value) > 80 or not value.isprintable()
                or normalised in _PROVENANCE_PLACEHOLDERS
                or (value.startswith('<') and value.endswith('>'))
                or (normalised == 'none' and value.casefold() != 'none')
                or any(ord(character) < 32 or ord(character) == 127
                       for character in value)):
            raise NumberDBError('%s is empty, invalid or a placeholder. %s'
                                % (name, _PROVENANCE_HELP))
        headers[name.lower()] = ('none' if value.casefold() == 'none'
                                 else value)

    no_engine = headers['x-engine'] == 'none'
    no_model = headers['x-model'] == 'none'
    if no_engine != no_model:
        raise NumberDBError(
            'X-Engine and X-Model must both be "none" for a non-AI upload. '
            + _PROVENANCE_HELP)
    producers = (headers.get('x-produced-by', ''),
                 headers.get('x-producedby', ''))
    if no_engine and (_assisted_by() or any(
            re.search(r'\bassisted[\s_-]+by\b', producer, re.IGNORECASE)
            for producer in producers)):
        raise NumberDBError(
            'The non-AI declaration conflicts with NUMBERDB_ASSISTED_BY or '
            'assisted-by producer text. Declare the actual X-Engine and '
            'X-Model, or remove the assistance claim only if this upload '
            'really is non-AI. ' + _PROVENANCE_HELP)


def _user_agent():
    from . import __version__
    return 'numberdb-python/%s' % (__version__,)
