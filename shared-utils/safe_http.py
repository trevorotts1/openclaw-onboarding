#!/usr/bin/env python3
"""A key never follows a redirect: the one opener for every request that carries one.

urllib.request.urlopen() repeats all headers of a request, the key among them, at whatever address a
redirect names. These two take what urlopen() takes and give back what it gives back:

  open_keyed(request, timeout=30)     every redirect is refused: urllib.error.HTTPError with its 3xx code
  open_download(request, timeout=30)  a GET whose file lies behind a redirect: your headers go to the first
                                      address only. The next one gets User-Agent, Accept and Range, nothing
                                      else, and must be https and outside this computer and its network.

A key inside the address itself: always open_keyed(), because a redirect may repeat the whole address.
How a skill loads this file, and the same rule for requests, curl and fetch: README.md beside it.
"""
import ipaddress
import socket
import urllib.error
import urllib.parse
import urllib.request

REFUSED = "the service tried to send this call on to another address, so I stopped; the key went nowhere else"
REFUSED_DOWNLOAD = "the service sent this download on to an address that is not https or not public, so I stopped"
KEPT = ("User-agent", "Accept", "Range")


def _public_https(url):
    """https, and every address behind the name is public. A name that changes its address after this
    look gets nothing either: a machine inside has no https certificate for that name."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return False
    try:
        found = socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as why:
        raise urllib.error.URLError(why)
    return all(ipaddress.ip_address(row[4][0].partition("%")[0]).is_global for row in found)


class _Refuse(urllib.request.HTTPRedirectHandler):
    http_error_308 = urllib.request.HTTPRedirectHandler.http_error_302  # missing before Python 3.11

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, REFUSED, headers, fp)


class _FollowWithoutKey(_Refuse):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.get_method() not in ("GET", "HEAD"):
            return super().redirect_request(req, fp, code, msg, headers, newurl)
        if not _public_https(newurl):
            raise urllib.error.HTTPError(req.full_url, code, REFUSED_DOWNLOAD, headers, fp)
        kept = {name: value for name, value in req.header_items() if name in KEPT}
        return urllib.request.Request(newurl, headers=kept, method=req.get_method())


def _open(rule, context, request, *args, **kwargs):
    https = urllib.request.HTTPSHandler(context=context)
    return urllib.request.build_opener(rule, https).open(request, *args, **kwargs)


def open_keyed(request, *args, context=None, **kwargs):
    return _open(_Refuse, context, request, *args, **kwargs)


def open_download(request, *args, context=None, **kwargs):
    return _open(_FollowWithoutKey, context, request, *args, **kwargs)
