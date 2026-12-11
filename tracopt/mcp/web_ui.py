# Copyright (c) 2006-2026 update it, Inc.
# All rights reserved.
# This software is licensed as described in the file COPYING.

"""Stateless Streamable HTTP for the 2025 MCP protocol, within Trac's WSGI."""

from ipaddress import ip_address
import json
from threading import BoundedSemaphore
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from trac import __version__
from trac.config import BoolOption, IntOption
from trac.core import Component, implements
from trac.util import lazy
from trac.web.api import IRequestHandler, RequestDone

from tracopt.mcp.service import TOOLS, ToolError, ToolService, json_bytes, tool_result


_PROTOCOLS = ('2025-11-25', '2025-06-18', '2025-03-26')


def _ip_loopback(host):
    try:
        return ip_address(host).is_loopback
    except (ValueError, TypeError):
        return False


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError


def _rpc_error(code, message, req_id=None):
    return dict(jsonrpc='2.0', id=req_id, error=dict(code=code, message=message))


def _valid_id(value):
    return (type(value) is int and -(2 ** 53) < value < 2 ** 53 or
            type(value) is str and len(value) <= 64 and
            all(ch.isprintable() for ch in value))


class TracMCPModule(Component):
    """Optional /mcp endpoint; deliberately cannot be the default handler."""

    implements(IRequestHandler)

    is_valid_default_handler = False

    enabled = BoolOption('trac-mcp', 'enabled', False,
                         'Enable the authenticated read-only MCP endpoint.')
    max_page_size = IntOption('trac-mcp', 'max_page_size', 50,
                              'Maximum number of MCP items per page (1–100).')
    max_request_bytes = IntOption('trac-mcp', 'max_request_bytes', 32768,
                                  'Maximum UTF-8 JSON request size in bytes.')
    max_response_bytes = IntOption('trac-mcp', 'max_response_bytes', 262144,
                                   'Maximum JSON response size in bytes.')
    request_timeout = IntOption('trac-mcp', 'request_timeout', 20,
                                'Cooperative timeout in seconds for MCP tools.')
    max_concurrent_requests = IntOption('trac-mcp', 'max_concurrent_requests', 4,
                                        'Concurrent MCP requests per process and environment.')
    audit_log = BoolOption('trac-mcp', 'audit_log', True,
                           'Log MCP request IDs, principals, results and counts.')

    @lazy
    def _slots(self):
        return BoundedSemaphore(max(1, min(self.max_concurrent_requests, 64)))

    def match_request(self, req):
        return self.enabled and req.path_info == '/mcp'

    def _send(self, req, value, status=200):
        req.send(json_bytes(value), 'application/json', status)

    def _accept(self, req):
        req.send_response(202)
        req.send_header('Content-Length', '0')
        req.end_headers()
        raise RequestDone

    @staticmethod
    def _origins(base):
        # Browsers omit a scheme's default port from Origin, so accept
        # base_url written with or without it.
        default = {'http': 80, 'https': 443}.get(base.scheme)
        host = base.netloc.rpartition('@')[2]
        if base.port is not None and base.port == default:
            host = host.rpartition(':')[0]
        elif base.port is None and default:
            host = None
        origins = {base.scheme + '://' + base.netloc}
        if host:
            origins.add(base.scheme + '://' + host)
        return origins

    def _check_transport(self, req):
        try:
            base = urlsplit(self.env.base_url)
            valid_base = (base.hostname and base.username is None and
                          base.password is None and not base.query and not base.fragment)
        except ValueError:
            valid_base = False
        if not valid_base:
            self._send(req, _rpc_error(-32000, 'MCP public URL is not configured.'), 503)
        origin = req.get_header('Origin')
        if origin is not None and origin not in self._origins(base):
            self._send(req, _rpc_error(-32000, 'Origin not allowed.'), 403)

        # For HTTP-based deployments, the WSGI server must set wsgi.url_scheme
        # from its trusted TLS terminator, not from arbitrary client headers.
        local_http = (base.scheme == 'http' and
                      (base.hostname == 'localhost' or _ip_loopback(base.hostname))
                      and _ip_loopback(req.remote_addr))
        if not ((base.scheme == req.scheme == 'https') or
                (req.scheme == 'http' and local_http)):
            self._send(req, _rpc_error(-32000, 'HTTPS required.'), 403)

        # Only the server-authenticated WSGI identity is eligible. No request
        # arguments, custom client headers or Trac cookies can assert it.
        remote = req.remote_user
        if remote and self.config.getbool('trac', 'ignore_auth_case'):
            remote = remote.lower()
        if not remote or remote == 'anonymous' or remote != req.authname:
            self._send(req, _rpc_error(-32000,
                                      'Web server authentication required.'), 401)
        if self.config.getbool('trac', 'debug_sql'):
            # Trac SQL debug logging can expose bound search terms.
            self._send(req, _rpc_error(-32000, 'MCP is unavailable with SQL debug logging.'), 503)

    def _read_message(self, req):
        if req.query_string:
            self._send(req, _rpc_error(-32600, 'Query parameters are not supported.'), 400)
        ctype = (req.get_header('Content-Type') or '').split(';', 1)[0]
        if ctype.strip().lower() != 'application/json':
            self._send(req, _rpc_error(-32600, 'JSON content type required.'), 415)
        accept = req.get_header('Accept')
        if accept and not {'application/json', 'application/*', '*/*'}.intersection(
                m.split(';', 1)[0].strip().lower() for m in accept.split(',')):
            self._send(req, _rpc_error(-32600, 'This endpoint returns JSON.'), 406)
        try:
            length = int(req.get_header('Content-Length') or '-1')
            if length < 0:
                raise ValueError
        except (ValueError, OverflowError):
            self._send(req, _rpc_error(-32600, 'Content-Length is required.'), 411)
        if length > min(max(self.max_request_bytes, 1), 1048576):
            self._send(req, _rpc_error(-32600, 'Request is too large.'), 413)
        try:
            body = req.read(length)
            if len(body) != length:
                raise ValueError
            return json.loads(body.decode('utf-8'), object_pairs_hook=_unique_pairs,
                              parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            self._send(req, _rpc_error(-32700, 'Invalid JSON.'), 400)

    def process_request(self, req):
        request_id = uuid4().hex
        req.send_header('Cache-Control', 'no-store')
        req.send_header('X-Content-Type-Options', 'nosniff')
        req.send_header('X-Request-ID', request_id)
        self._check_transport(req)
        if req.method != 'POST':
            # GET (server events) and DELETE (sessions) are optional. This
            # stateless server intentionally does not use either.
            req.send_header('Allow', 'POST')
            self._send(req, _rpc_error(-32600, 'Only POST is supported.'), 405)
        message = self._read_message(req)
        if (type(message) is not dict or message.get('jsonrpc') != '2.0' or
                type(message.get('method')) is not str or
                set(message) - {'jsonrpc', 'method', 'id', 'params'} or
                ('id' in message and not _valid_id(message['id']))):
            self._send(req, _rpc_error(-32600, 'Invalid request.'), 400)
        req_id = message.get('id')
        method = message['method']
        version = req.get_header('MCP-Protocol-Version') or _PROTOCOLS[-1]
        if method != 'initialize' and version not in _PROTOCOLS:
            self._send(req, _rpc_error(-32600, 'Unsupported protocol version.', req_id), 400)
        if 'id' not in message:
            self._accept(req)  # no state to update for notifications
        params = message.get('params', {})
        if type(params) is not dict:
            self._send(req, _rpc_error(-32602, 'Invalid parameters.', req_id))
        if not self._slots.acquire(blocking=False):
            req.send_header('Retry-After', '2')
            self._send(req, _rpc_error(-32000, 'Try again later.', req_id), 429)

        max_bytes = min(max(self.max_response_bytes, 16384), 1048576)
        service = None
        start = monotonic()
        audit_tool = 'none'
        outcome = 'ok'
        try:
            if method == 'initialize':
                proposed = params.get('protocolVersion')
                if type(proposed) is not str or type(params.get('capabilities')) is not dict \
                        or type(params.get('clientInfo')) is not dict:
                    outcome = 'invalid_request'
                    self._send(req, _rpc_error(-32602, 'Invalid initialize parameters.', req_id))
                result = dict(protocolVersion=proposed if proposed in _PROTOCOLS
                              else _PROTOCOLS[0], capabilities={'tools': {}},
                              serverInfo=dict(name='trac-mcp', version=__version__))
            elif method == 'ping':
                result = {}
            elif method == 'tools/list':
                if params.get('cursor') is not None:
                    outcome = 'invalid_request'
                    self._send(req, _rpc_error(-32602, 'No further tool page.', req_id))
                result = {'tools': TOOLS}
            elif method == 'tools/call':
                name = params.get('name')
                if type(name) is not str or name not in {tool['name'] for tool in TOOLS} \
                        or set(params) - {'name', 'arguments', '_meta'}:
                    outcome = 'invalid_request'
                    self._send(req, _rpc_error(-32602, 'Unknown tool or parameters.', req_id))
                audit_tool = name
                service = ToolService(self.env, req,
                                      min(max(self.max_page_size, 1), 100),
                                      max_bytes, min(max(self.request_timeout, 1), 120))
                result = tool_result(service.call(name, params.get('arguments', {})))
            else:
                outcome = 'invalid_request'
                self._send(req, _rpc_error(-32601, 'Method not found.', req_id))

            response = dict(jsonrpc='2.0', id=req_id, result=result)
            if len(json_bytes(response)) > max_bytes:
                raise ToolError('Response exceeds the size limit.')
            self._send(req, response)
        except ToolError as exc:
            outcome = 'tool_error'
            self._send(req, dict(jsonrpc='2.0', id=req_id,
                                result=dict(isError=True,
                                            content=[dict(type='text', text=str(exc))])))
        except RequestDone:
            raise
        except Exception as exc:
            # Do not log raw database exception text, arguments, or payloads.
            outcome = 'internal_error'
            self.log.error("MCP internal failure (%s)", type(exc).__name__)
            self._send(req, _rpc_error(-32603, 'Internal error.', req_id))
        finally:
            self._slots.release()
            if self.audit_log:
                self.log.info("MCP request=%s env=%r user=%r tool=%s outcome=%s items=%d ms=%d",
                              request_id, self.env.project_name, req.authname,
                              audit_tool, outcome, service.result_count if service else 0,
                              int((monotonic() - start) * 1000))
