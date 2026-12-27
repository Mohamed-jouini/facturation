"""Ce que dit le texte d'une facture de fournisseur : numéro, dates, fournisseur, montants.

Le texte vient d'un PDF ou de la lecture d'une image (lecture.py) : une ligne de texte par ligne de la feuille,
les colonnes séparées par plusieurs espaces. Rien de ce qui en sort n'est sûr : chaque valeur est une PROPOSITION,
que l'utilisateur vérifie à côté du scan avant d'enregistrer. D'où la règle suivie partout ici : mieux vaut ne rien
proposer qu'une valeur douteuse. Les montants, en particulier, ne sont proposés que si le compte est bon —
bases + TVA (+ timbre) = un total écrit sur la facture, et chaque TVA = sa base × son taux.
"""
import re
import unicodedata
from datetime import date, timedelta

SEPARATEUR = '\f'                       # entre deux lectures de la même image, dans le texte gardé d'un scan
TAUX_COURANTS = (19, 13, 7)             # taux de TVA essayés quand la facture n'en nomme aucun
ECART_TVA = 5                           # millimes tolérés entre une TVA écrite et base × taux (arrondis ligne à ligne)
ECART_SOMME = 2                         # millimes tolérés entre le total écrit et la somme de ses parties
TIMBRE_MAXI = 5000                      # un timbre fiscal ne dépasse pas quelques dinars (en millimes)
TIMBRES_CONNUS = (1000, 600)            # montants du timbre fiscal des factures, en millimes (aujourd'hui, et avant 2022)
LIGNES_ENTETE = 45                      # le numéro et le nom du fournisseur se trouvent dans le haut de la feuille
MOIS = {'janvier': 1, 'janv': 1, 'jan': 1, 'fevrier': 2, 'fevr': 2, 'fev': 2, 'mars': 3, 'avril': 4, 'avr': 4, 'mai': 5,
        'juin': 6, 'juillet': 7, 'juil': 7, 'aout': 8, 'septembre': 9, 'sept': 9, 'sep': 9, 'octobre': 10, 'oct': 10,
        'novembre': 11, 'nov': 11, 'decembre': 12, 'dec': 12}
# Mots qui ne distinguent pas une société d'une autre (formes juridiques, articles)
MOTS_VIDES = {'ste', 'societe', 'sarl', 'suarl', 'sa', 'sas', 'ets', 'etablissement', 'etablissements', 'les', 'des',
              'du', 'de', 'la', 'le', 'et', 'cie', 'compagnie', 'groupe', 'group', 'tunisie', 'tunisienne', 'tunisien'}
FORMES = re.compile(r'\b(sarl|suarl|s\.a\.r\.l|s\.a|sa|ste|societe|ets|etablissements?|entreprise|comptoir)\b')


# ─── TEXTE ────────────────────────────────────────────────────────────────────
def sans_accent(texte):
    return ''.join(c for c in unicodedata.normalize('NFD', texte) if unicodedata.category(c) != 'Mn')


def simple(texte):
    """Texte ramené à sa forme la plus simple pour chercher un mot : minuscules, sans accent, sigles sans points
    (« T.V.A. » → « tva », « H.T » → « ht »), apostrophes et espaces unifiés."""
    t = sans_accent(texte).lower().replace('’', "'").replace('`', "'")
    t = re.sub(r'\b((?:[a-z]\.){1,3}[a-z])\b\.?', lambda m: m.group(1).replace('.', ''), t)
    return re.sub(r'[ \t\xa0]+', ' ', t).strip()


def cellules(ligne):
    """Les cases d'une ligne : ce que séparent plusieurs espaces (ou une tabulation)."""
    return [c for c in re.split(r'\s{2,}|\t', ligne.strip()) if c]


# ─── MONTANTS ─────────────────────────────────────────────────────────────────
RE_SUITE_CHIFFRES = re.compile(r'(?<![\w/.,-])\d[\d .,\xa0]*\d(?![\w/]|[.,-]\d)|(?<![\w/.,-])\d(?![\w/]|[.,-]\d)')
RE_GROUPE = re.compile(r'(\d{1,3})((?:[ \xa0]\d{3})*)([.,]\d{1,3})?$')


def _valeur(nombre):
    """Lit un nombre écrit sans espace : (millimes, décimales écrites) ou None.

    Un dinar s'écrit avec trois décimales : un seul séparateur suivi de trois chiffres est donc une virgule
    (« 1.250 » = 1 dinar 250). Avec deux séparateurs, le dernier est la virgule (« 1.250,000 », « 1,250.000 »)."""
    if not re.fullmatch(r'\d+(?:[.,]\d+)*', nombre):
        return None
    seps, parties = re.findall(r'[.,]', nombre), re.split(r'[.,]', nombre)
    if not seps:
        return int(nombre) * 1000, 0
    milliers, dec = parties[:-1], parties[-1]
    if len(dec) > 3:
        return None
    # Avant la virgule : des groupes de trois chiffres, tous séparés par le même signe
    if len(milliers) > 1 and (len(set(seps[:-1])) != 1 or len(milliers[0]) > 3 or any(len(g) != 3 for g in milliers[1:])):
        return None
    return int(''.join(milliers)) * 1000 + int(dec.ljust(3, '0')), len(dec)


def montants(case):
    """Les nombres d'une case de texte : [(millimes, décimales écrites, début, fin)].

    « 1 250,000 » est un seul nombre (espace des milliers) ; « 2 385,000 » aussi, à défaut de savoir que ce sont
    une quantité et un prix : c'est le compte des totaux, plus loin, qui tranche entre les lectures possibles."""
    trouves = []
    for m in RE_SUITE_CHIFFRES.finditer(case):
        suite, debut = m.group(0), m.start()
        # Découpe aux espaces qui ne sont pas des séparateurs de milliers (suivis d'autre chose que trois chiffres)
        morceaux, depart = [], 0
        for esp in re.finditer(r'[ \xa0]+', suite):
            avant, apres = suite[depart:esp.start()], suite[esp.end():]
            if not (re.fullmatch(r'\d{1,3}(?:[ \xa0]\d{3})*', avant) and re.match(r'\d{3}(?!\d)', apres)) or len(esp.group(0)) > 1:
                morceaux.append((depart, esp.start()))
                depart = esp.end()
        morceaux.append((depart, len(suite)))
        for a, b in morceaux:
            brut = suite[a:b].strip(' .,\xa0')
            v = _valeur(re.sub(r'[ \xa0]', '', brut)) if brut else None
            if v:
                trouves.append((v[0], v[1], debut + a, debut + b))
    return trouves


def _autres_lectures(case):
    """Lectures de rechange d'une case où un espace peut séparer deux nombres plutôt que des milliers :
    « 2 385,000 » → 385,000 (et 2). Renvoie des millimes à trois décimales."""
    rechange = []
    for m in re.finditer(r'(?<![\d.,])\d{1,3}((?:[ \xa0]\d{3})+)[.,]\d{3}(?![\d.,])', case):
        groupes = re.split(r'[ \xa0]', m.group(0))
        for i in range(1, len(groupes)):
            v = _valeur(''.join(groupes[i:]))
            if v:
                rechange.append(v[0])
    return rechange


# ─── DATES ────────────────────────────────────────────────────────────────────
RE_DATE = re.compile(r'(?<![\d/.-])(\d{1,2})\s?([/.-])\s?(\d{1,2})\s?\2\s?(\d{4}|\d{2})(?![\d/-])')
RE_DATE_ISO = re.compile(r'(?<![\d/.-])(20\d{2})-(\d{2})-(\d{2})(?![\d/-])')
RE_DATE_MOIS = re.compile(r'(?<!\d)(\d{1,2})(?:er)?\s+([a-z]{3,9})\.?\s+(20\d{2})(?!\d)')


def _jour(a, m, j):
    try:
        return date(a, m, j) if 2000 <= a <= 2099 else None
    except ValueError:
        return None


def dates(texte):
    """Les dates écrites dans un texte : [(date, début, fin)], dans l'ordre. Jour avant le mois, comme en Tunisie."""
    t, trouvees = simple(texte), []
    for m in RE_DATE.finditer(t):
        a = int(m.group(4))
        trouvees.append((_jour(a + 2000 if a < 100 else a, int(m.group(3)), int(m.group(1))), m.start(), m.end()))
    for m in RE_DATE_ISO.finditer(t):
        trouvees.append((_jour(int(m.group(1)), int(m.group(2)), int(m.group(3))), m.start(), m.end()))
    for m in RE_DATE_MOIS.finditer(t):
        if m.group(2) in MOIS:
            trouvees.append((_jour(int(m.group(3)), MOIS[m.group(2)], int(m.group(1))), m.start(), m.end()))
    return sorted((d for d in trouvees if d[0]), key=lambda d: d[1])


RE_ECHEANCE = re.compile(r"echeance|payable|a payer avant|a regler avant|avant le|date limite|limite de paiement")
# Dates qui ne sont pas celle de la facture : bon de livraison, commande, période facturée, impression…
RE_AUTRE_DATE = re.compile(r"livraison|\bbl\b|\bbon\b|commande|\bbc\b|devis|valable|validite|imprime|edite le|\bpage\b|periode|\bau\b")


def _dates_du_texte(lignes, aujourd_hui):
    """(date de la facture, date d'échéance) : chacune peut manquer."""
    facture, echeance, libres = None, None, []
    for n, ligne in enumerate(lignes):
        cases = cellules(ligne)
        for i, case in enumerate(cases):
            s, precedente = simple(case), 0
            for jour, debut, fin in dates(case):
                # Ce qui précède la date dans sa case (depuis la date d'avant, s'il y en a une) ; si la date ouvre
                # sa case, son libellé est dans la case voisine
                avant = s[precedente:debut]
                if not avant.strip(' :.-') and not precedente and i:
                    avant = simple(cases[i - 1])
                precedente = fin
                if RE_ECHEANCE.search(avant):
                    echeance = echeance or jour
                elif RE_AUTRE_DATE.search(avant):
                    continue
                elif jour <= aujourd_hui + timedelta(days=3):       # une facture n'est pas datée de l'avenir
                    if re.search(r'\bdate\b|\ble\b|\bdu\b|factur|emission|emise', avant):
                        facture = facture or jour
                    else:
                        libres.append(jour)
        # Tableau : « Numéro | Date | Échéance » sur une ligne, les valeurs sur la suivante
        if n + 1 < len(lignes) and len(cases) > 1 and not dates(ligne):
            dessous = cellules(lignes[n + 1])
            if len(dessous) == len(cases):
                for titre, valeur in zip(cases, dessous):
                    trouvee = dates(valeur)
                    if trouvee and len(valeur) < 24:
                        t = simple(titre)
                        if RE_ECHEANCE.search(t):
                            echeance = echeance or trouvee[0][0]
                        elif re.fullmatch(r'date( (de )?(la )?factur\w*)?|date d.emission|du', t) and trouvee[0][0] <= aujourd_hui + timedelta(days=3):
                            facture = facture or trouvee[0][0]
    facture = facture or (libres[0] if libres else None)
    if echeance and facture and echeance < facture:
        echeance = None
    return facture, echeance


# ─── NUMÉRO DE LA FACTURE ─────────────────────────────────────────────────────
# « N° », tel qu'il s'écrit et tel que la reconnaissance des caractères le rend (N*, N', No, Nr…), « Numéro », « # »
MARQUE_N = r"(?:n\s?[°º˚*'?]+|n[o0]\b\.?|nr\b\.?|num(?:ero)?\b\.?|#)"
MARQUE_NUMERO = r"(?:" + MARQUE_N + r"|ref(?:erence)?\b\.?)"
RE_JETON = re.compile(r"[A-Za-z0-9][A-Za-z0-9/_.\-]*")
RE_APRES_FACTURE = re.compile(r"^\s*(?:(?:pro ?forma|d'avoir|de vente|commerciale|client)\s*)*(?:" + MARQUE_NUMERO + r")?\s*[:.\-–—]*\s*", re.I)
RE_DEBUT_NUMERO = re.compile(r"^\s*(?:" + MARQUE_NUMERO + r")\s*(?:de\s+)?(?:la\s+)?(?:factur\w*)?\s*[:.\-–—]*\s*", re.I)
RE_DEBUT_N = re.compile(r"^\s*(?:" + MARQUE_N + r")\s*[:.\-–—]*\s*", re.I)
# Devant le mot « facture », ces mots disent qu'il ne s'agit pas de son numéro (« Total facture », « Arrêtée la présente facture… »)
RE_PAS_UN_NUMERO = re.compile(r"arret|present|somme|total|montant|\bdate\b|adresse|solde|\bbon\b|commande|livraison")
# Titre de la colonne du numéro, dans un tableau « Numéro | Date | … » (jamais « Réf. » seul : c'est la colonne des articles)
RE_TITRE_NUMERO = re.compile(r"(?:n\s?[°º˚*'?]+|numero|num\.?|no\.?|piece|reference)(?: (?:de )?(?:la )?(?:factur\w*|piece))?|factur\w*(?: n\s?[°º˚*'?]*)?")


def _jeton(texte):
    """Premier mot du texte s'il a l'allure d'un numéro de facture (au moins un chiffre, pas une date)."""
    m = RE_JETON.match(sans_accent(texte))
    if not m:
        return ''
    jeton = m.group(0).strip('.-_/')
    if not re.search(r'\d', jeton) or len(jeton) > 40 or dates(jeton) or re.fullmatch(r'\d{1,2}[.,]\d{3}', jeton):
        return ''
    return jeton


def _numero(lignes):
    haut = lignes[:LIGNES_ENTETE]
    # 1. « Facture n° FA-123 », « N° facture : 123 », « FACTURE FA123 » : dans la même case, ou la case voisine
    for ligne in haut:
        cases = cellules(ligne)
        for i, case in enumerate(cases):
            s = sans_accent(case)
            for m in re.finditer(r'\bfacture\b', s, re.I):
                if RE_PAS_UN_NUMERO.search(simple(s[:m.start()])):
                    continue
                reste = s[m.end():]
                reste = reste[RE_APRES_FACTURE.match(reste).end():]
                if reste:
                    jeton = _jeton(reste)
                elif i + 1 < len(cases) and (m.end() < len(s.rstrip()) or RE_DEBUT_NUMERO.match(s)):
                    jeton = _jeton(cases[i + 1])       # la case s'arrête à « Facture n° : » ou « N° facture » : le numéro est dans la suivante
                else:
                    jeton = ''
                if jeton:
                    return jeton
    # 2. Le titre « FACTURE » seul, puis « N° FA-123 » dans les lignes qui suivent
    for n, ligne in enumerate(haut):
        if any(re.fullmatch(r'facture( de vente)?', simple(c).strip(' :.-')) for c in cellules(ligne)):
            for suivante in haut[n:n + 5]:
                for case in cellules(suivante):
                    m = RE_DEBUT_NUMERO.match(sans_accent(case))
                    if m and _jeton(sans_accent(case)[m.end():]):
                        return _jeton(sans_accent(case)[m.end():])
    # 3. Tableau : « Numéro | Date | … » sur une ligne, les valeurs sur la suivante
    for n, ligne in enumerate(haut[:-1]):
        cases, dessous = cellules(ligne), cellules(haut[n + 1])
        titres = [simple(c).strip(' :.') for c in cases]
        if len(cases) > 1 and len(cases) == len(dessous) and any(t.startswith('date') for t in titres):
            for titre, valeur in zip(titres, dessous):
                if RE_TITRE_NUMERO.fullmatch(titre) and _jeton(valeur) and _jeton(valeur) == sans_accent(valeur).strip():
                    return _jeton(valeur)
    # 4. « N° FA-123 » en tête d'une case du haut de la feuille, quand le mot « facture » n'a pas été lu
    for ligne in haut[:15]:
        for case in cellules(ligne):
            m = RE_DEBUT_N.match(sans_accent(case))
            if m and _jeton(sans_accent(case)[m.end():]):
                return _jeton(sans_accent(case)[m.end():])
    return ''


# ─── FOURNISSEUR ──────────────────────────────────────────────────────────────
RE_MATRICULE = re.compile(r'(?<![\dA-Z])(\d{7})\s?[/. -]?\s?([A-Z])\s?[/. -]?\s?([ABDNP])\s?[/. -]?\s?([CEMNP])\s?[/. -]?\s?(\d{3})(?!\d)')
RE_MATRICULE_COURT = re.compile(r'(?<![\dA-Z])(\d{7})\s?[/ -]?\s?([A-Z])(?![A-Za-z0-9])')


def cle_matricule(matricule):
    """Les chiffres d'un matricule fiscal, tel que l'utilisateur ou la facture l'écrit : ce qui sert à comparer
    (« 1234567A/A/M/000 », « 1234567/A », « 1234567 A A M 000 » → 1234567). None s'il n'en a pas l'allure."""
    m = re.match(r'\s*(\d{6,8})', re.sub(r'[\s./-]', '', matricule or ''))
    return int(m.group(1)) if m else None


def matricules(texte):
    """Matricules fiscaux écrits dans le texte : [(chiffres, écriture normalisée)], sans doublon, dans l'ordre."""
    t, vus, sortie = sans_accent(texte).upper(), set(), []
    for m in RE_MATRICULE.finditer(t):
        if int(m.group(1)) not in vus:
            vus.add(int(m.group(1)))
            sortie.append((int(m.group(1)), f'{m.group(1)}{m.group(2)}/{m.group(3)}/{m.group(4)}/{m.group(5)}'))
    for ligne in t.splitlines():
        if re.search(r'\bM\.?F\b|MATRICULE|IDENTIFIANT|FISCAL', ligne):
            for m in RE_MATRICULE_COURT.finditer(ligne):
                if int(m.group(1)) not in vus:
                    vus.add(int(m.group(1)))
                    sortie.append((int(m.group(1)), f'{m.group(1)}{m.group(2)}'))
    return sortie


def _mots_du_nom(nom):
    mots = [m for m in re.findall(r'[a-z0-9]+', simple(nom)) if len(m) > 1]
    utiles = [m for m in mots if m not in MOTS_VIDES and len(m) > 2]
    return utiles or mots


def _nom_ecrit(mots, cases):
    """Les mots d'un nom sont-ils écrits dans l'ordre et au même endroit : dans une case, ou à cheval sur une case et
    une case de la ligne suivante (nom coupé en fin de ligne) ? Deux autres mots au plus s'intercalent (« des », « du »).
    Des mots dispersés sur la feuille — une ville dans une adresse, un mot du nom du client — ne font pas un nom."""
    motif = re.compile(r'(?<![a-z0-9])' + r'(?:[^a-z0-9]+[a-z0-9]+){0,2}?[^a-z0-9]+'.join(re.escape(m) for m in mots) + r'(?![a-z0-9])')
    for n, ligne in enumerate(cases):
        suite = cases[n + 1] if n + 1 < len(cases) else []
        for case in ligne:
            if motif.search(case) or any(motif.search(case + ' ' + s) for s in suite):
                return True
    return False


def _fournisseur(lignes, texte, fournisseurs, matricule_societe):
    """(identifiant du fournisseur reconnu ou None, comment : 'matricule' ou 'nom', matricule lu d'un inconnu)."""
    le_notre = cle_matricule(matricule_societe)
    lus = [(cle, ecrit) for cle, ecrit in matricules(texte) if cle != le_notre]
    par_cle = {}
    for f in fournisseurs:
        cle = cle_matricule(f.get('matricule_fiscal'))
        if cle is not None and cle != le_notre:
            par_cle.setdefault(cle, []).append(f['id'])
    reconnus = [par_cle[cle][0] for cle, _ in lus if len(par_cle.get(cle, ())) == 1]
    if len(set(reconnus)) == 1:
        return reconnus[0], 'matricule', ''
    # Par le nom : ses mots distinctifs, écrits dans l'ordre au même endroit de la feuille ; le nom le plus long l'emporte
    cases = [[simple(c) for c in cellules(l)] for l in lignes]
    candidats = []
    for f in fournisseurs:
        mots = _mots_du_nom(f.get('raison_sociale') or '')
        if mots and sum(len(m) for m in mots) >= 4 and _nom_ecrit(mots, cases):
            candidats.append((sum(len(m) for m in mots), f['id']))
    candidats.sort(reverse=True)
    if candidats and (len(candidats) == 1 or candidats[0][0] > candidats[1][0]):
        return candidats[0][1], 'nom', ''
    # Personne de connu : un matricule fiscal écrit sur la facture, qui n'est ni le nôtre ni celui d'un fournisseur
    # de la liste, est celui d'un fournisseur à créer — sauf s'il ne diffère du nôtre que d'un ou deux chiffres : c'est
    # alors le nôtre, mal lu sur une photo, et non celui d'un inconnu
    return None, '', next((ecrit for cle, ecrit in lus if cle not in par_cle and not _meme_a_peu_pres(cle, le_notre)), '')


def _meme_a_peu_pres(a, b):
    """Deux numéros de matricule (sept chiffres) qui ne diffèrent que d'un ou deux chiffres."""
    if a is None or b is None:
        return False
    x, y = f'{a:07d}', f'{b:07d}'
    return len(x) == len(y) and sum(c != d for c, d in zip(x, y)) <= 2


# Ce qui n'est jamais le nom d'un fournisseur : un titre, des coordonnées, une adresse…
RE_PAS_UN_NOM = re.compile(r"factur|devis|\bdate\b|\btel\b|telephone|\bfax\b|\bgsm\b|client|matricule|\bmf\b|\brc\b|\brib\b|"
                           r"adresse|email|e-mail|courriel|www\.|@|\bcode\b|\bpage\b|\bdoit\b|echeance|\bn\s?[°º]|registre|capital|"
                           r"\brue\b|\bavenue\b|\bav\b|\broute\b|\bboulevard\b|\bbd\b|\bimmeuble\b|\bzone\b|\bcite\b|\bbp\b|\bkm\b")
# … et ce qui ne l'est pas non plus, sauf accompagné d'une forme juridique (« Comptoir des Articles de Bureau SARL ») : un libellé
RE_LIBELLE = re.compile(r"total|\btva\b|\bht\b|\bttc\b|timbre|fodec|a payer|montant|designation|libelle|quantite|\bqte\b|prix|"
                        r"article|\bref\b|reference|remise|\bbon de\b|livraison|commande|reglement|paiement|signature|cachet|arret")


def _nom_inconnu(lignes, nom_societe):
    """Nom probable d'un fournisseur inconnu : une des premières lignes, de préférence avec une forme juridique."""
    les_notres = set(_mots_du_nom(nom_societe or ''))
    meilleur = (0, '')
    for rang, ligne in enumerate(lignes[:14]):
        for case in cellules(ligne):
            s = simple(case)
            mots = re.findall(r'[a-z]{2,}', s)
            if len(case) < 4 or len(case) > 90 or not mots or RE_PAS_UN_NOM.search(s) or dates(case) or (RE_LIBELLE.search(s) and not FORMES.search(s)):
                continue
            if les_notres and len(les_notres & set(mots)) >= max(1, len(les_notres) // 2):
                continue                                     # c'est notre propre nom (le client de la facture)
            if sum(c.isdigit() for c in case) > len(case) / 4:
                continue
            note = 10 - rang * 0.5 + (4 if FORMES.search(s) else 0) + (2 if case.upper() == case else 0) + min(len(mots), 4) * 0.5
            if note > meilleur[0]:
                meilleur = (note, case)
    return re.sub(r'\s+', ' ', meilleur[1]).strip(' -–—:.,')[:120]


# ─── TOTAUX ───────────────────────────────────────────────────────────────────
LIBELLES = (
    ('timbre', re.compile(r'timbre')),
    ('fodec', re.compile(r'fodec')),
    ('retenue', re.compile(r'retenue|\brs\b')),
    ('acompte', re.compile(r'acompte|avance')),
    ('remise', re.compile(r'remise|rabais|escompte')),
    ('ttc', re.compile(r'\bttc\b|net a payer|a payer|total general|toutes taxes|montant total|total facture')),
    ('tva', re.compile(r'\btva\b|taxe sur la valeur')),
    ('ht', re.compile(r'\bht\b|hors taxes?|hors tva')),
)
RE_TAUX = re.compile(r'(?<![\d.,])(\d{1,2})(?:[.,]0{1,2})?\s?%')
RE_EXONERE = re.compile(r'exoner|non assujetti|hors champ|regime forfaitaire|tva non applicable|franchise de tva')


def _libelles(case_simple):
    return [nom for nom, motif in LIBELLES if motif.search(case_simple)]


def _releve(lignes):
    """Parcourt le texte : (montants à trois décimales [(millimes, ligne, libellés de la ligne)], taux nommés par la
    facture, montants de rechange — voir _autres_lectures)."""
    releve, rechange, taux = [], set(), []
    for n, ligne in enumerate(lignes):
        s = simple(ligne)
        noms = _libelles(s)
        for t in RE_TAUX.findall(s):
            if 0 < int(t) <= 30 and int(t) not in taux:
                taux.append(int(t))
        cases = cellules(ligne)
        for case in cases:
            for valeur, decimales, _a, _b in montants(case):
                if decimales == 3 and valeur > 0:
                    releve.append((valeur, n, noms))
            rechange.update(_autres_lectures(case))
        # Tableau en largeur : les libellés sur une ligne, les montants sur la suivante, case pour case
        if len(cases) > 1 and n + 1 < len(lignes) and not any(d == 3 for c in cases for _, d, _, _ in montants(c)):
            dessous = cellules(lignes[n + 1])
            if len(dessous) == len(cases):
                for titre, valeur in zip(cases, dessous):
                    noms_titre = _libelles(simple(titre))
                    for v, decimales, _a, _b in montants(valeur):
                        if decimales == 3 and v > 0 and noms_titre:
                            releve.append((v, n + 1, noms_titre))
    return releve, taux, rechange


def _paires(valeurs, taux):
    """Couples (base, TVA, taux) dont la TVA écrite vaut bien base × taux, à quelques millimes près."""
    ensemble, paires = set(valeurs), []
    for base in sorted(ensemble, reverse=True):
        for t in taux:
            attendu = (base * t + 50) // 100
            for ecart in sorted(range(-ECART_TVA, ECART_TVA + 1), key=abs):
                if attendu + ecart in ensemble and attendu + ecart > 0:
                    paires.append((base, attendu + ecart, t))
                    break
    return paires


def _combinaisons(paires, somme):
    """Jeux d'un à trois couples de taux différents dont le total (bases + TVA) vaut la somme, au plus simple d'abord."""
    proches = lambda x: abs(x - somme) <= ECART_SOMME     # noqa: E731
    for p in paires:
        if proches(p[0] + p[1]):
            return [p]
    for i, p in enumerate(paires):
        for q in paires[i + 1:]:
            if p[2] != q[2] and proches(p[0] + p[1] + q[0] + q[1]):
                return [p, q]
    for i, p in enumerate(paires):
        for j, q in enumerate(paires[i + 1:], i + 1):
            for r in paires[j + 1:]:
                if len({p[2], q[2], r[2]}) == 3 and proches(p[0] + p[1] + q[0] + q[1] + r[0] + r[1]):
                    return [p, q, r]
    return None


def _totaux(lignes, taux_societe, timbre_societe=1.0):
    """Montants de la facture si le compte est bon : {'bases': [(taux, base)], 'timbre', 'net', 'ht', 'tva'} en millimes,
    'fodec' (montant compris dans les bases) ; sinon {'net': total lu ou None} seulement."""
    releve, taux_nommes, rechange = _releve(lignes)
    if not releve:
        return {'net': None}
    taux = [t for t in taux_nommes] + [t for t in list(taux_societe) + list(TAUX_COURANTS) if t and t not in taux_nommes]
    taux = [t for i, t in enumerate(taux) if 0 < t <= 30 and t not in taux[:i]]
    valeurs = [v for v, _, _ in releve]
    avec = lambda nom: [v for v, _, noms in releve if nom in noms]     # noqa: E731
    timbres = sorted({v for v, _, noms in releve if 'timbre' in noms and v <= TIMBRE_MAXI}, reverse=True)
    # Le mot « timbre » n'a pas été lu (case de tableau perdue) : un montant égal au timbre fiscal peut en être un
    connus = {round((timbre_societe or 0) * 1000), *TIMBRES_CONNUS} - {0}
    probables = [] if timbres else sorted({v for v in valeurs if v in connus}, reverse=True)
    # FODEC écrit à part : la base de la TVA (hors taxes + FODEC) n'est pas toujours écrite, on la reconstitue
    fodecs = [f for f in avec('fodec')]
    derivees = {b + f: (b, f) for f in fodecs for b in valeurs if abs((b + 50) // 100 - f) <= 1 and b + f not in valeurs}
    paires = _paires(valeurs + list(derivees) + [v for v in rechange if v not in valeurs], taux)
    # Totaux possibles : ceux que la facture nomme (TTC, net à payer), du plus grand au plus petit — jamais un montant
    # très inférieur au plus grand d'entre eux : ce serait le total d'une ligne d'article. Si aucun total n'est nommé
    # (libellés non lus), seuls les deux plus grands montants de la feuille peuvent en tenir lieu.
    retenues = set(avec('retenue')) | set(avec('acompte'))
    etiquetes = {v for v in avec('ttc') if v not in retenues}
    nommes = sorted((v for v in etiquetes if v * 2 >= max(etiquetes)), reverse=True)
    grands = [] if nommes else sorted(set(valeurs), reverse=True)[:2]
    for total in nommes + grands:
        for timbre in [t for t in timbres + probables if t < total] + [0]:
            jeu = _combinaisons(paires, total - timbre)
            if jeu and timbre == 0 and timbres:
                # Total écrit avant le timbre (« Total TTC », puis « Timbre », puis « Net à payer ») : le timbre s'ajoute
                timbre_ajoute = timbres[0]
                return _resultat(jeu, timbre_ajoute, total + timbre_ajoute, derivees)
            if jeu:
                return _resultat(jeu, timbre, total, derivees)
    # Facture sans TVA (exonérée, régime forfaitaire) : hors taxes + timbre = net, quand la facture le dit
    if RE_EXONERE.search(simple('\n'.join(lignes))) and nommes:
        total = nommes[0]
        timbre = next((t for t in timbres if t < total), 0)
        if total - timbre in valeurs or not timbre:
            return {'bases': [(0, total - timbre)], 'timbre': timbre, 'net': total, 'ht': total - timbre, 'tva': 0, 'fodec': 0}
    return {'net': nommes[0] if nommes else None}


def _resultat(jeu, timbre, net, derivees):
    bases, fodec = [], 0
    for base, _tva, t in sorted(jeu, key=lambda p: -p[2]):
        if base in derivees:                        # base reconstituée : hors taxes + FODEC
            fodec += derivees[base][1]
        bases.append((t, base))
    return {'bases': bases, 'timbre': timbre, 'net': net, 'ht': sum(b for b, _, _ in jeu), 'tva': sum(v for _, v, _ in jeu),
            'fodec': fodec, 'detail_fodec': {base: derivees[base] for base, _, _ in jeu if base in derivees}}


# ─── PROPOSITION ──────────────────────────────────────────────────────────────
CHAMPS = (('tiers_id', 'le fournisseur'), ('numero', 'le numéro'), ('date', 'la date'), ('lignes', 'les montants'))


def analyser(texte, fournisseurs=(), matricule_societe='', nom_societe='', taux=TAUX_COURANTS, timbre=1.0, aujourd_hui=None):
    """Proposition de saisie tirée du texte d'une facture de fournisseur.

    texte : le texte du scan. Une image difficile est lue de plusieurs façons (lecture.py) : le texte contient alors
    ces lectures l'une après l'autre, séparées par SEPARATEUR, et chaque valeur est prise à celle qui l'a trouvée —
    à plusieurs, la valeur que le plus de lectures donnent.
    fournisseurs : [{'id', 'raison_sociale', 'matricule_fiscal'}] ; taux : les taux de TVA de la société ; timbre : son
    timbre fiscal, en dinars.
    Renvoie un dictionnaire dont chaque valeur peut manquer :
      numero, date, echeance (dates), tiers_id, tiers_par ('matricule' ou 'nom'), nouveau {'nom', 'matricule'} pour
      un fournisseur inconnu, lignes [{'description', 'quantite', 'prix_unitaire', 'tva', 'remise'}], timbre (bool),
      net, ht, tva (dinars), compte_bon (les montants se recoupent), trouves et manques (libellés pour l'écran).
    """
    aujourd_hui = aujourd_hui or date.today()
    lectures = [t for t in (texte or '').split(SEPARATEUR) if t.strip()] or ['']
    propositions = [_proposer(t, fournisseurs, matricule_societe, nom_societe, taux, timbre, aujourd_hui) for t in lectures]
    p = propositions[0]
    if len(propositions) > 1:
        for cle in ('numero', 'date', 'echeance'):
            valeurs = [x[cle] for x in propositions if x[cle]]
            if valeurs:
                p[cle] = max(valeurs, key=lambda v: (valeurs.count(v), -valeurs.index(v)))
        # Fournisseur : reconnu par son matricule fiscal de préférence, sinon par son nom
        reconnus = sorted((x for x in propositions if x['tiers_id']), key=lambda x: x['tiers_par'] != 'matricule')
        if reconnus:
            p.update(tiers_id=reconnus[0]['tiers_id'], tiers_par=reconnus[0]['tiers_par'], nouveau=None)
        elif not p['nouveau'] or not p['nouveau'].get('matricule'):
            p['nouveau'] = next((x['nouveau'] for x in propositions if x['nouveau'] and x['nouveau'].get('matricule')), p['nouveau'])
        # Montants : ceux d'une lecture où le compte est bon ; si plusieurs totaux, celui qui revient le plus
        bons = [x for x in propositions if x['compte_bon']]
        nets = [x['net'] for x in bons]
        choisi = max(bons, key=lambda x: (nets.count(x['net']), -bons.index(x))) if bons else \
            next((x for x in propositions if x['net']), None)
        if choisi:
            p.update({cle: choisi[cle] for cle in ('lignes', 'timbre', 'net', 'ht', 'tva', 'compte_bon')})
    p['trouves'] = [nom for cle, nom in CHAMPS if p[cle]]
    p['manques'] = [nom for cle, nom in CHAMPS if not p[cle]]
    return p


def _proposer(texte, fournisseurs, matricule_societe, nom_societe, taux, timbre, aujourd_hui):
    """Proposition tirée d'une seule lecture du scan (voir analyser)."""
    lignes = [l.rstrip() for l in (texte or '').replace('\r', '').split('\n') if l.strip()]
    p = {'numero': '', 'date': None, 'echeance': None, 'tiers_id': None, 'tiers_par': '', 'nouveau': None,
         'lignes': [], 'timbre': False, 'net': None, 'ht': None, 'tva': None, 'compte_bon': False,
         'trouves': [], 'manques': []}
    if not lignes:
        return p
    p['numero'] = _numero(lignes)[:40]
    p['date'], p['echeance'] = _dates_du_texte(lignes, aujourd_hui)
    p['tiers_id'], p['tiers_par'], matricule_inconnu = _fournisseur(lignes, texte, fournisseurs, matricule_societe)
    if not p['tiers_id']:
        nom = _nom_inconnu(lignes, nom_societe)
        if nom or matricule_inconnu:
            p['nouveau'] = {'nom': nom, 'matricule': matricule_inconnu}
    t = _totaux(lignes, [x for x in taux if x], timbre)
    if t.get('bases'):
        for tva, base in t['bases']:
            detail = t.get('detail_fodec', {}).get(base)
            if detail:                                  # hors taxes et FODEC écrits à part : deux lignes, même taux
                p['lignes'].append(_ligne(f'Achats — TVA {tva} %', detail[0], tva))
                p['lignes'].append(_ligne('FODEC', detail[1], tva))
            else:
                p['lignes'].append(_ligne(f'Achats — TVA {tva} %' if tva else 'Achats — sans TVA', base, tva))
        p.update(timbre=t['timbre'] > 0, net=t['net'] / 1000, ht=t['ht'] / 1000, tva=t['tva'] / 1000, compte_bon=True)
    elif t.get('net'):
        p['net'] = t['net'] / 1000
    return p


def _ligne(description, millimes, tva):
    return {'description': description, 'quantite': 1, 'prix_unitaire': millimes / 1000, 'tva': tva, 'remise': 0}
