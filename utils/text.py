import re
import sys
import unicodedata


#https://stackoverflow.com/questions/1707890/fast-way-to-filter-illegal-xml-unicode-chars-in-python
_illegal_unichrs = [(0x00, 0x08), (0x0B, 0x0C), (0x0E, 0x1F),
                        (0x7F, 0x84), (0x86, 0x9F),
                        (0xFDD0, 0xFDDF), (0xFFFE, 0xFFFF)]
if sys.maxunicode >= 0x10000:  # not narrow build
        _illegal_unichrs.extend([(0x1FFFE, 0x1FFFF), (0x2FFFE, 0x2FFFF),
                                 (0x3FFFE, 0x3FFFF), (0x4FFFE, 0x4FFFF),
                                 (0x5FFFE, 0x5FFFF), (0x6FFFE, 0x6FFFF),
                                 (0x7FFFE, 0x7FFFF), (0x8FFFE, 0x8FFFF),
                                 (0x9FFFE, 0x9FFFF), (0xAFFFE, 0xAFFFF),
                                 (0xBFFFE, 0xBFFFF), (0xCFFFE, 0xCFFFF),
                                 (0xDFFFE, 0xDFFFF), (0xEFFFE, 0xEFFFF),
                                 (0xFFFFE, 0xFFFFF), (0x10FFFE, 0x10FFFF)])

_illegal_ranges = ["%s-%s" % (chr(low), chr(high))
                   for (low, high) in _illegal_unichrs]
_illegal_xml_chars_RE = re.compile('[%s]' % ''.join(_illegal_ranges))

_ends_in_num = re.compile(r'\W*\d+$')

# The database's text columns are utf8mb3, which cannot hold characters above
# U+FFFF (emoji and decorative letters, mostly). MySQL refuses to compare them
# with one, so a search containing one was a 500. Nothing stored can match
# them: drop them before searching. (#1288)
_four_byte_chars_RE = re.compile('[\U00010000-\U0010FFFF]')

def strip_four_byte_chars(s):
    return _four_byte_chars_RE.sub('', s)

def remove_badxml(s):
    return _illegal_xml_chars_RE.sub('', s)

_ws_runs_RE = re.compile(r'([\r\n\t]| \$b)+')

def sanitize_ws(s):
    return _ws_runs_RE.sub(u' ', s)


def sanitize_line(s):
    return unicodedata.normalize('NFC', remove_badxml(sanitize_ws(s)).strip())

def remove_author_junk(authname):
    if 'ORCID:' in authname:
        authname = authname.split('ORCID:')[0].strip()
    return _ends_in_num.sub('', authname)

