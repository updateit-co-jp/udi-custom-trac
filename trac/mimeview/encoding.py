# Copyright (c) 2026 update it, Inc.
# All rights reserved.
#
# This software is licensed as described in the file COPYING, which
# you should have received as part of this distribution.

"""Encoding selection for the HTML text preview and changeset views."""

import codecs
import re
from typing import NamedTuple


# Only these codecs can be selected from an HTTP request.
ENCODINGS = {
    'utf-8': 'UTF-8',
    'cp932': 'Windows-31J (CP932)',
    'shift_jis': 'Shift_JIS',
    'euc_jp': 'EUC-JP',
    'iso2022_jp': 'ISO-2022-JP',
    'utf-16-le': 'UTF-16 LE',
    'utf-16-be': 'UTF-16 BE',
    'gb18030': 'GB18030',
    'euc_kr': 'EUC-KR',
    'big5': 'Big5',
    'cp1252': 'Windows-1252',
    'iso8859-1': 'ISO-8859-1',
}
_japanese = re.compile(r'[\u3041-\u30fa\u3400-\u9fff]')
_text_controls = re.compile(r'[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f\ufffe\uffff]')
_iso2022 = re.compile(rb'\x1b\$(?:[@B]|\([CD])')
_charset_param = re.compile(r';\s*charset\s*=\s*(?:"([^"]*)"|([^;\s]+))',
                            re.IGNORECASE)


class DecodedText(NamedTuple):
    text: str
    encoding: str
    source: str

    @property
    def label(self):
        return ENCODINGS.get(self.encoding, self.encoding)


def encoding_choice(value):
    """Normalize the supported viewer choices; ignore unknown values."""
    return value if value in ENCODINGS or value == 'system' else 'auto'


def with_charset(mimetype, encoding):
    """Replace only the charset parameter, keeping the renderer's MIME type."""
    return _charset_param.sub('', mimetype or 'text/plain') + \
           '; charset=' + encoding


def decode_bomless_utf16(data, mimetype, default, choice):
    """Recover probable UTF-16 text that the usual NUL check rejects.

    This is only for a known text MIME type. Require a one-sided NUL pattern
    in the first 1000 bytes (ASCII within UTF-16), then a strict decode with
    no binary control characters throughout. Do not guess for other files.
    """
    sample = data[:1000]
    even_nuls = sample[::2].count(0)
    odd_nuls = sample[1::2].count(0)
    if (even_nuls and odd_nuls or max(even_nuls, odd_nuls) < 2 or
            max(even_nuls, odd_nuls) * 8 < len(sample)):
        return None

    encoding = 'utf-16-be' if even_nuls else 'utf-16-le'
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        return None
    if _text_controls.search(text):
        return None

    if choice == 'auto':
        return DecodedText(text, encoding, 'detected')
    decoded = decode_viewer_text(data, mimetype, default, None, choice)
    # A wrong manual choice can decode without an error but contain NULs.
    # Keep the selector usable and do not put those controls in the HTML.
    text, count = _text_controls.subn('\ufffd', decoded.text)
    return DecodedText(text, decoded.encoding,
                       'replacement' if count else decoded.source)


def decode_viewer_text(data, mimetype, default, bom, choice='auto'):
    """Decode text for display without changing any repository or file bytes.

    A strictly decodable MIME charset or system default is kept unless a
    Unicode BOM or an ISO-2022-JP escape sequence identifies the encoding.
    Otherwise try UTF-8 and unambiguous legacy Japanese text. There is no
    general way to distinguish legacy encodings from their bytes alone.
    """
    match = _charset_param.search(mimetype or '')
    declared = match and (match[1] or match[2])

    def try_decode(encoding, source, errors='strict'):
        if not encoding:
            return None
        try:
            encoding = codecs.lookup(encoding).name
            text = data.decode(encoding, errors)
        except (LookupError, UnicodeError):
            return None
        return DecodedText(text.removeprefix('\ufeff'), encoding, source)

    choice = encoding_choice(choice)
    if choice != 'auto':
        preferred = default if choice == 'system' else choice
        return (try_decode(preferred, 'manual') or
                try_decode(preferred, 'replacement', 'replace') or
                try_decode('utf-8', 'replacement', 'replace'))

    # A BOM is a better signal than a MIME parameter or configured default.
    result = try_decode(bom, 'detected')
    if result is not None:
        return result
    if b'\x1b$' in data and _iso2022.search(data):
        result = try_decode('iso2022_jp', 'detected')
        if result is not None:
            return result
    result = (try_decode(declared, 'declared') or
              try_decode(default, 'system') or try_decode('utf-8', 'detected'))
    if result is not None:
        return result

    def looks_japanese(text):
        # A single plausible character may instead be a Western accented
        # byte paired with the next ASCII byte (e.g. cafés as Windows-1252).
        first = _japanese.search(text)
        return first and _japanese.search(text, first.end())

    candidates = [result for encoding in ('cp932', 'euc_jp')
                  if (result := try_decode(encoding, 'detected'))
                  and looks_japanese(result.text)]
    if len(candidates) == 1 or (len(candidates) == 2 and
                                candidates[0].text == candidates[1].text):
        return candidates[0]

    # Retain Trac's byte-preserving fallback, reporting what was really used.
    return try_decode('iso8859-1', 'fallback')
