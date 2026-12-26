"""Bounded incremental redaction; retain three trailing whitespace-delimited words.
Tool arguments are separately buffered until completion to preserve JSON.
"""

import re

# The spoken-digit patterns intentionally require an explicit Hindi identifier label.
DIGIT_WORD = r"(?:शून्य|जीरो|ज़ीरो|एक|दो|तीन|चार|पाँच|पांच|छह|छः|सात|आठ|नौ)"
PHONE_LABEL = r"(?:मोबाइल|फ़ोन|फोन|दूरभाष)(?:[ \t]+(?:नंबर|नम्बर))?"
AADHAAR_LABEL = r"आधार(?:[ \t]+(?:नंबर|नम्बर))?"
WORD_SEPARATOR = r"[ \t]+"
LABEL_SEPARATOR = r"[ \t]*[:：]?[ \t]+"
PATTERNS = [
    (PHONE_LABEL + LABEL_SEPARATOR + r"(?:छह|छः|सात|आठ|नौ)" + (WORD_SEPARATOR + DIGIT_WORD) * 9 + r"(?![\w\u0900-\u097f])", "PHONE"),
    (AADHAAR_LABEL + LABEL_SEPARATOR + DIGIT_WORD + (WORD_SEPARATOR + DIGIT_WORD) * 11 + r"(?![\w\u0900-\u097f])", "AADHAAR"),
    (r"\b[A-Z]{5}\d{4}[A-Z]\b", "PAN"),
    (r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b", "AADHAAR"),
    (r"(?<!\d)(?:\+(?:91|९१)[ -]?)?[6-9६-९](?:\d{4}[ -]?\d{5}|\d{2}[ -]\d{3}[ -]\d{4}|\d{3}[ -]\d{3}[ -]\d{3})(?!\d)", "PHONE"),
    (r"[\w\u0900-\u097f.+-]+@[\w\u0900-\u097f.-]+\.[A-Za-z\u0900-\u097f]{2,}", "EMAIL"),
]


def redact(s):
    for pattern, tag in PATTERNS:
        s = re.sub(pattern, "[" + tag + "]", s, flags=re.I)
    return s


class Guard:
    def __init__(self):
        self.pending = ""

    def feed(self, text):
        self.pending += text
        if len(self.pending) > 65536:
            raise RuntimeError("Stream field exceeds safety limit")
        words = list(re.finditer(r"\S+", self.pending))
        cut = words[-3].start() if len(words) > 3 else 0
        if len(words) > 3 and words[-4].group() in ("+91", "+९१"):
            cut = words[-4].start()
        # A Hindi spoken identifier can contain twelve separate words. Retain
        # its label until enough words arrive to recognize the complete span.
        for match in re.finditer(PHONE_LABEL + "|" + AADHAAR_LABEL, self.pending):
            if len(re.findall(r"\S+", self.pending[match.start():])) <= 16:
                cut = min(cut, match.start())
        # Do not split an already identifiable PII span across emissions.
        for pattern, _ in PATTERNS:
            for match in re.finditer(pattern, self.pending, flags=re.I):
                if match.start() < cut < match.end():
                    cut = match.start()
        out = redact(self.pending[:cut])
        self.pending = self.pending[cut:]
        if len(self.pending) > 65536:
            raise RuntimeError("Unterminated stream field exceeds safety limit")
        return out

    def flush(self):
        out = redact(self.pending)
        self.pending = ""
        return out
