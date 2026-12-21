"""Conversion de montants en lettres (dinars et millimes)."""

UNITS = ['', 'un', 'deux', 'trois', 'quatre', 'cinq', 'six', 'sept', 'huit', 'neuf',
         'dix', 'onze', 'douze', 'treize', 'quatorze', 'quinze', 'seize',
         'dix-sept', 'dix-huit', 'dix-neuf']
TENS = ['', '', 'vingt', 'trente', 'quarante', 'cinquante', 'soixante']


def _below_100(n):
    if n < 20:
        return UNITS[n]
    t, u = divmod(n, 10)
    if t in (7, 9):                       # soixante-dix…, quatre-vingt-dix…
        base = 'soixante' if t == 7 else 'quatre-vingt'
        if t == 7 and u == 1:
            return 'soixante-et-onze'
        return base + '-' + UNITS[10 + u]
    if t == 8:
        return 'quatre-vingts' if u == 0 else 'quatre-vingt-' + UNITS[u]
    if u == 0:
        return TENS[t]
    if u == 1:
        return TENS[t] + '-et-un'
    return TENS[t] + '-' + UNITS[u]


def _below_1000(n):
    c, r = divmod(n, 100)
    if c == 0:
        return _below_100(r)
    head = 'cent' if c == 1 else UNITS[c] + ' cent'
    if r == 0:
        return head + ('s' if c > 1 else '')
    return head + ' ' + _below_100(r)


def _invariable(txt):
    """'cents' et 'quatre-vingts' perdent leur s devant 'mille'."""
    if txt.endswith('cents') or txt.endswith('vingts'):
        return txt[:-1]
    return txt


def _int_to_fr(n):
    if n == 0:
        return 'zéro'
    parts = []
    m, n = divmod(n, 1_000_000)
    if m:
        parts.append(_int_to_fr(m) + ' million' + ('s' if m > 1 else ''))
    k, n = divmod(n, 1000)
    if k:
        parts.append('mille' if k == 1 else _invariable(_below_1000(k)) + ' mille')
    if n:
        parts.append(_below_1000(n))
    return ' '.join(parts)


def _split(montant):
    total = int(round(abs(float(montant)) * 1000))
    return divmod(total, 1000)


def montant_en_lettres(montant):
    """1234.560 → 'Mille deux cent trente-quatre dinars et cinq cent soixante millimes'."""
    try:
        dinars, millimes = _split(montant)
        txt = _int_to_fr(dinars)
        # « un million de dinars »
        de = ' de' if dinars >= 1_000_000 and dinars % 1_000_000 == 0 else ''
        result = txt[0].upper() + txt[1:] + de + (' dinar' if dinars <= 1 else ' dinars')
        if millimes:
            result += ' et ' + _int_to_fr(millimes) + (' millime' if millimes <= 1 else ' millimes')
        return result
    except Exception:
        return ''
