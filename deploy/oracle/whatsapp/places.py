"""Space-insensitive place-name matching. Pure functions, no network, no AI."""
import re

_SEP = re.compile(r"[-_/]+")


def compact(s):
    """'Santa Cruz-West' -> 'santacruzwest'. Used to compare names whatever the spacing or hyphens."""
    return re.sub(r"[^a-z0-9]", "", s.lower())


def words(s):
    return _SEP.sub(" ", s.lower()).split()


def find_names(text, names, min_len=4, max_words=5):
    """Find known place names in free text, ignoring spaces and hyphens ("santa cruz west" == "Santacruz West").
    Longest phrase first, never splitting a multi-word name into single words.
    -> (matched canonical names in order, text with the matched words removed)."""
    table = {}
    for n in names:
        c = compact(n)
        if len(c) >= min_len: table.setdefault(c, n)
    ws, out, hit, i = words(text), [], [], 0
    while i < len(ws):
        for k in range(min(max_words, len(ws) - i), 0, -1):
            c = compact("".join(ws[i:i + k]))
            if c in table:
                if table[c] not in hit: hit.append(table[c])
                i += k
                break
        else:
            out.append(ws[i]); i += 1
    return hit, " ".join(out)


def plausible(query, display, ratio=0.66):
    """Does a geocoder hit really look like what was asked for? Most query words must appear in its name.
    Photon is fuzzy: 'snackible ragi chips' must not turn into some village called Ragi."""
    q = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if len(w) >= 3]
    if not q: return False
    have = compact(display)
    return sum(1 for w in q if w in have) >= max(1, -(-len(q) * ratio // 1))
