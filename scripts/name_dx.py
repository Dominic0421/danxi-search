"""Full-name and pinyin-initial matching for Windows. No network or word lists."""
import ctypes as ct
import re
import unicodedata


def pinyin_initials(name):
    """Use Windows ICU, one character at a time. Explicit initials take precedence."""
    if not re.fullmatch(r"[\u3400-\u9fff]{2,12}", name):
        return None
    for dll in ("icu.dll", "icuin.dll"):
        try:
            icu = ct.CDLL(dll, winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
            create, apply, close = icu.utrans_openU, icu.utrans_transUChars, icu.utrans_close
            break
        except (AttributeError, OSError):
            continue
    else:
        return None
    ptr, i, wide = ct.c_void_p, ct.c_int32, ct.c_wchar_p
    ref = ct.POINTER(i)
    create.argtypes = [wide, i, i, wide, i, ptr, ref]
    create.restype = ptr
    apply.argtypes = [ptr, ct.POINTER(ct.c_wchar), ref, i, i, ref, ref]
    apply.restype = None
    close.argtypes = [ptr]
    close.restype = None
    status = i(0)
    handle = create("Han-Latin", -1, 0, None, 0, None, ct.byref(status))
    if not handle:
        return None
    try:
        letters = []
        for ch in name:
            buf = ct.create_unicode_buffer(ch, 64)
            length, end, status = i(1), i(1), i(0)
            apply(handle, buf, ct.byref(length), len(buf), 0, ct.byref(end), ct.byref(status))
            if status.value > 0 or not 0 < length.value < len(buf):
                return None
            first = unicodedata.normalize("NFD", buf[0]).lower()
            if not re.match("[a-z]", first):
                return None
            letters.append(first[0])
        # Common surnames whose isolated-character reading differs.
        letters[0] = {"单": "s", "仇": "q", "曾": "z", "解": "x", "查": "z",
                      "区": "o", "朴": "p", "翟": "z"}.get(name[0], letters[0])
        return "".join(letters)
    finally:
        close(handle)


class Person:
    def __init__(self, name, initials):
        self.name = name
        self.forms = list(dict.fromkeys(initials))
        self.warning = None
        if name and not self.forms:
            guessed = pinyin_initials(name)
            if guessed:
                self.forms.append(guessed)
            else:
                self.warning = "未能自动生成缩写，仅检索全名。可用 --initials 手动指定。"
        self.seeds = ([name] if name else []) + self.forms
        self.patterns = [
            re.compile(r"(?<![a-z])" + r"[.· \-]*".join(form) + r"(?![a-z])")
            for form in self.forms
        ]

    def match(self, text):
        normalized = unicodedata.normalize("NFKC", text).casefold()
        if self.name and unicodedata.normalize("NFKC", self.name).casefold() in normalized:
            return "full_name"
        if any(p.search(normalized) for p in self.patterns):
            return "initials"
        return None
